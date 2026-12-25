#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配置解析、目录拓扑、日志初始化、密码写入。

目录拓扑（数据归数据、日志归日志、脚本归脚本，三段分离）：
  <base_dir>/                   部署根目录（默认 /etc/iKuaiMonitor）
    src/ikmon/                  脚本（Python 包，只读）
    config.ini                  配置
    data/                       运行时数据
      samples.csv               速率采样（CSV）
      state.json                累计量/计数/调度状态
      charts/                   生成的折线图 PNG
    logs/                       所有日志（独立于 data，便于独立清理/挂载）
      runtime/                  程序运行日志
      events/                   结构化事件日志（每行一个 JSON）
      messages/                 按消息类型分目录
        alert/                  带宽告警消息
        chart/                  折线图消息
        report/                 每日报告消息
"""

import configparser
import json
import logging
import logging.handlers
import os
import re
import sys
import time
from datetime import datetime

from .constants import tz_of

DEFAULT_CONFIG = "/etc/iKuaiMonitor/config.ini"

# 数据目录内的子目录（相对 data/）
CHART_SUBDIR = "charts"

# 日志子目录（相对 logs/ 根）
LOG_SUBDIRS = ("runtime", "events", "messages/alert", "messages/chart", "messages/report")

_DATA_DIR_OK = set()
_STATE_LAST_WRITE = [0.0]
_STATE_DIRTY = [False]

log = logging.getLogger("iKuaiMonitor")


def _parse_report_times(raw):
    """解析 [report] times 配置，返回 [(hour, minute), ...]。

    支持 "08:00,20:00" / "08:00 20:00" / "8:00" 等写法。
    非法项直接报错退出，避免拼错后静默不发送。
    """
    times = []
    if not raw:
        return [(8, 0), (20, 0)]
    for chunk in raw.replace(";", ",").replace(" ", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = re.match(r"^(\d{1,2})[:：](\d{1,2})$", chunk)
        if not m:
            raise SystemExit(
                "配置错误: [report] times 格式应为 HH:MM（如 08:00,20:00），"
                "实际读到 %r" % chunk)
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise SystemExit(
                "配置错误: [report] times 中的 %r 超出有效范围（00:00-23:59）" % chunk)
        times.append((hh, mm))
    if not times:
        raise SystemExit("配置错误: [report] times 未解析到任何有效时刻")
    # 去重并按时间排序
    return sorted(set(times))


def _is_placeholder(value, hint=""):
    """判断配置值是否仍是占位符。

    覆盖三类：空值、显式占位词（CHANGE_ME/TOKEN/CHAT_ID 等）、
    以及示例文件里的 YOUR_xxx 形式。
    """
    if not value:
        return True
    v = value.strip().upper()
    if not v:
        return True
    if v in ("CHANGE_ME", "TOKEN", "CHAT_ID", "YOUR_TOKEN", "YOUR_CHAT_ID",
             "YOUR_BOT_TOKEN", "XXX", "X", "NONE", "NULL"):
        return True
    if v.startswith("YOUR_"):
        return True
    if hint and v == hint:
        return True
    return False


def load_config(path, allow_missing_password=False):
    # interpolation=None：禁用 % 插值。密码/token 含 % 时默认插值会抛
    # InterpolationSyntaxError，导致用户写入密码后程序再也起不来。
    cfg = configparser.ConfigParser(interpolation=None)
    # 让 key 保持大小写敏感，避免 "TZ" 之类被小写化
    cfg.optionxform = str
    if not os.path.exists(path):
        raise SystemExit("配置文件不存在: %s" % path)
    cfg.read(path, encoding="utf-8")

    def g(section, key, default=None):
        try:
            v = cfg.get(section, key)
        except (configparser.NoSectionError, configparser.NoOptionError):
            return default
        if v is None:
            return default
        v = v.strip()
        return v if v != "" else default

    def num(section, key, default, cast):
        """取数值配置；非法值给出可读提示，而不是裸 ValueError traceback。"""
        raw = g(section, key, None)
        if raw is None:
            return cast(default)
        try:
            return cast(raw)
        except (TypeError, ValueError):
            raise SystemExit(
                "配置错误: [%s] %s 的值 %r 无法解析为 %s。"
                % (section, key, raw, cast.__name__))

    conf = {
        "_config_path": os.path.abspath(path),
        # 爱快
        "ik_host": g("ikuai", "host", "192.168.1.1"),
        "ik_port": g("ikuai", "port", "80"),
        "ik_https": g("ikuai", "https", "false").lower() in ("1", "true", "yes", "on"),
        "ik_user": g("ikuai", "username", "admin"),
        "ik_pass": g("ikuai", "password", ""),
        "ik_timeout": num("ikuai", "timeout", 8, float),
        "ik_verify_ssl": g("ikuai", "verify_ssl", "false").lower() in ("1", "true", "yes", "on"),
        "ik_legacy_pass": g("ikuai", "legacy_pass_field", "true").lower() in ("1", "true", "yes", "on"),
        # Telegram
        "tg_token": g("telegram", "token", ""),
        "tg_chat_id": g("telegram", "chat_id", ""),
        "tg_proxy": g("telegram", "proxy", ""),
        "tg_timeout": num("telegram", "timeout", 15, float),
        # ---- 多通道通知（备选，全部默认关闭，填入对应 key 才启用）----
        "push_key": g("notify", "push_key", ""),              # Server酱 SendKey
        "bark_push": g("notify", "bark_push", ""),            # Bark 设备码
        "bark_server": g("notify", "bark_server", ""),        # Bark 自建服务器(选填)
        "bark_icon": g("notify", "bark_icon", ""),
        "bark_sound": g("notify", "bark_sound", ""),
        "bark_group": g("notify", "bark_group", ""),
        "dd_bot_token": g("notify", "dd_bot_token", ""),      # 钉钉机器人
        "dd_bot_secret": g("notify", "dd_bot_secret", ""),
        "qywx_key": g("notify", "qywx_key", ""),              # 企业微信机器人 webhook key
        "qywx_am": g("notify", "qywx_am", ""),                # 企业微信应用 corpid,corpsecret,touser,agentid
        "igot_push_key": g("notify", "igot_push_key", ""),    # iGot 聚合
        "push_plus_token": g("notify", "push_plus_token", ""),# PushPlus
        "push_plus_topic": g("notify", "push_plus_topic", ""),
        "push_plus_template": g("notify", "push_plus_template", "html"),
        "push_plus_channel": g("notify", "push_plus_channel", "wechat"),
        "we_plus_bot_token": g("notify", "we_plus_bot_token", ""),  # 微加机器人
        "we_plus_bot_receiver": g("notify", "we_plus_bot_receiver", ""),
        "we_plus_bot_version": g("notify", "we_plus_bot_version", "pro"),
        "gobot_url": g("notify", "gobot_url", ""),            # go-cqhttp
        "gobot_token": g("notify", "gobot_token", ""),
        "gobot_qq": g("notify", "gobot_qq", ""),
        "gotify_url": g("notify", "gotify_url", ""),          # Gotify
        "gotify_token": g("notify", "gotify_token", ""),
        "gotify_priority": g("notify", "gotify_priority", "0"),
        "deer_key": g("notify", "deer_key", ""),              # PushDeer
        "chat_url": g("notify", "chat_url", ""),              # Synology Chat
        "chat_token": g("notify", "chat_token", ""),
        "aibotk_key": g("notify", "aibotk_key", ""),          # 智能微秘书
        "aibotk_type": g("notify", "aibotk_type", ""),
        "aibotk_name": g("notify", "aibotk_name", ""),
        "chronocat_url": g("notify", "chronocat_url", ""),    # CHRONOCAT
        "chronocat_token": g("notify", "chronocat_token", ""),
        "chronocat_qq": g("notify", "chronocat_qq", ""),
        "smtp_server": g("notify", "smtp_server", ""),        # SMTP 邮件
        "smtp_ssl": g("notify", "smtp_ssl", "false").lower() in ("1", "true", "yes", "on"),
        "smtp_email": g("notify", "smtp_email", ""),
        "smtp_password": g("notify", "smtp_password", ""),
        "smtp_name": g("notify", "smtp_name", ""),
        "pushme_key": g("notify", "pushme_key", ""),          # PushMe
        "pushme_url": g("notify", "pushme_url", ""),
        "fskey": g("notify", "fskey", ""),                    # 飞书机器人
        "qmsg_key": g("notify", "qmsg_key", ""),              # Qmsg酱
        "qmsg_type": g("notify", "qmsg_type", "send"),
        "ntfy_url": g("notify", "ntfy_url", "https://ntfy.sh"),  # Ntfy
        "ntfy_topic": g("notify", "ntfy_topic", ""),
        "ntfy_priority": g("notify", "ntfy_priority", "3"),
        "ntfy_token": g("notify", "ntfy_token", ""),
        "wxpusher_app_token": g("notify", "wxpusher_app_token", ""),  # wxPusher
        "wxpusher_topic_ids": g("notify", "wxpusher_topic_ids", ""),
        "wxpusher_uids": g("notify", "wxpusher_uids", ""),
        "webhook_url": g("notify", "webhook_url", ""),        # 自定义 Webhook
        "webhook_body": g("notify", "webhook_body", ""),
        "webhook_headers": g("notify", "webhook_headers", ""),
        "webhook_method": g("notify", "webhook_method", "POST"),
        "webhook_content_type": g("notify", "webhook_content_type", "application/json"),
        # 监控
        "poll_interval": num("monitor", "poll_interval", 5, float),
        "tz_offset": num("monitor", "tz_offset", 8, int),
        "targets": [],
        "names": {},
        "show_ip": g("display", "show_ip", "false").lower() in ("1", "true", "yes", "on"),
        "show_date": g("display", "show_date", "true").lower() in ("1", "true", "yes", "on"),
        "region": g("display", "region", "") or "",
        # 告警
        "alert_enabled": g("alert", "enabled", "true").lower() in ("1", "true", "yes", "on"),
        "alert_show_mbps": g("alert", "show_mbps", "true").lower() in ("1", "true", "yes", "on"),
        "alert_threshold_up": num("alert", "threshold_up", -1, float),
        "alert_threshold_down": num("alert", "threshold_down", -1, float),
        "alert_threshold_legacy": num("alert", "threshold", -1, float),
        "alert_unit": g("alert", "threshold_unit", "KB").upper(),
        "alert_mode": g("alert", "mode", "either").lower(),   # either | sum
        "alert_window": num("alert", "window", 60, float),
        "alert_count": num("alert", "count", 3, int),
        "alert_cooldown": num("alert", "cooldown", 600, float),
        # 报告
        "report_enabled": g("report", "enabled", "true").lower() in ("1", "true", "yes", "on"),
        "report_times": _parse_report_times(g("report", "times", "08:00,20:00")),
        # 图表
        "chart_enabled": g("chart", "enabled", "true").lower() in ("1", "true", "yes", "on"),
        "chart_interval": num("chart", "interval", 3600, float),
        "chart_window": num("chart", "window", 3600, float),
        "chart_align": g("chart", "align", "true").lower() in ("1", "true", "yes", "on"),
        "chart_only_on_alert": g("chart", "only_on_alert", "true").lower() in ("1", "true", "yes", "on"),
        "chart_width": num("chart", "width", 900, int),
        "chart_height": num("chart", "height", 520, int),
        # 存储
        "data_dir": g("storage", "dir", "/etc/iKuaiMonitor/data"),
        "retention_hours": num("storage", "retention_hours", 168, float),
        # 日志根目录（独立于 data_dir，实现「数据/日志分离」）。
        # 留空时回退到 <data_dir>/logs（向后兼容旧部署）。
        "logs_dir": g("storage", "logs_dir", ""),
        # 日志
        "log_retention_days": num("logging", "retention_days", 7, int),
        "log_max_total_mb": num("logging", "max_total_mb", 100, float),
        "log_level": g("logging", "level", "INFO").upper(),
        "log_console": g("logging", "console", "true").lower() in ("1", "true", "yes", "on"),
        "log_events": g("logging", "event_log", "true").lower() in ("1", "true", "yes", "on"),
    }

    # 监控目标： "1.2.3.4" 或 "1.2.3.4=别名"，逗号/空格分隔
    raw_targets = g("monitor", "targets", "") or ""
    for chunk in raw_targets.replace(";", ",").replace(" ", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" in chunk:
            ip, alias = chunk.split("=", 1)
            ip, alias = ip.strip(), alias.strip()
        else:
            ip, alias = chunk, ""
        if ip:
            conf["targets"].append(ip)
            if alias:
                conf["names"][ip] = alias

    # 名称映射表
    raw_names = g("monitor", "names", "") or ""
    for chunk in raw_names.replace(";", ",").split(","):
        chunk = chunk.strip()
        if "=" in chunk:
            ip, alias = chunk.split("=", 1)
            conf["names"][ip.strip()] = alias.strip()

    if not conf["targets"]:
        raise SystemExit("配置错误: [monitor] targets 为空")

    # 数值下界校验
    if conf["poll_interval"] <= 0:
        log.warning("[monitor] poll_interval=%g 非法，已钳制为 1 秒",
                    conf["poll_interval"])
        conf["poll_interval"] = 1.0
    if conf["alert_threshold_up"] < -1:
        raise SystemExit("配置错误: [alert] threshold_up 不能为负（0 表示不监控上行）")
    if conf["alert_threshold_down"] < -1:
        raise SystemExit("配置错误: [alert] threshold_down 不能为负（0 表示不监控下行）")
    if conf["alert_window"] <= 0:
        raise SystemExit("配置错误: [alert] window 必须大于 0")
    if conf["alert_count"] < 1:
        raise SystemExit("配置错误: [alert] count 必须至少为 1")
    if conf["alert_cooldown"] < 0:
        raise SystemExit("配置错误: [alert] cooldown 不能为负")
    if conf["chart_width"] < 200 or conf["chart_height"] < 100:
        raise SystemExit("配置错误: [chart] width/height 过小（至少 200x100）")
    if conf["chart_width"] > 4096 or conf["chart_height"] > 4096:
        raise SystemExit("配置错误: [chart] width/height 过大（单边上限 4096，避免内存溢出）")
    if conf["retention_hours"] <= 0:
        raise SystemExit("配置错误: [storage] retention_hours 必须大于 0")
    if conf["chart_interval"] <= 0:
        raise SystemExit("配置错误: [chart] interval 必须大于 0")
    if conf["chart_window"] <= 0:
        raise SystemExit("配置错误: [chart] window 必须大于 0")
    if conf["log_max_total_mb"] <= 0:
        raise SystemExit("配置错误: [logging] max_total_mb 必须大于 0")

    # 密码解析：环境变量优先（容器/系统级注入），其次明文配置
    env_pwd = os.environ.get("IKUAI_PASSWORD")
    if env_pwd:
        conf["ik_pass"] = env_pwd
        conf["ik_pass_source"] = "环境变量 IKUAI_PASSWORD"
    else:
        conf["ik_pass_source"] = "配置文件 password"
    if not conf["ik_pass"] and not allow_missing_password:
        raise SystemExit(
            "配置错误: 未配置爱快密码。\n"
            "  请在 %s 的 [ikuai] password 填写，或执行: "
            "python3 iKuaiMonitor.py --set-password --config %s" % (path, path))

    # 占位符检测
    if _is_placeholder(conf["tg_token"], "TOKEN"):
        raise SystemExit(
            "配置错误: [telegram] token 仍是占位符，请填入 BotFather 给的 token。")
    if _is_placeholder(conf["tg_chat_id"], "CHAT_ID"):
        raise SystemExit(
            "配置错误: [telegram] chat_id 未设置。可运行 chatid.py 自动获取。")

    # 显示名：不显示 IP 时，每个目标必须有别名
    if not conf["show_ip"]:
        missing = [ip for ip in conf["targets"] if not conf["names"].get(ip)]
        if missing:
            raise SystemExit(
                "配置错误: [display] show_ip = false 时，每个监控目标都必须有名称。\n"
                "  缺少名称的目标: %s\n"
                "  请写成 targets = 192.168.1.220=myserver" % ", ".join(missing))
    # 别名重复检查
    seen_alias = {}
    for ip in conf["targets"]:
        alias = conf["names"].get(ip)
        if alias:
            if alias in seen_alias:
                raise SystemExit(
                    "配置错误: 名称 '%s' 被 %s 和 %s 重复使用，无法区分。"
                    % (alias, seen_alias[alias], ip))
            seen_alias[alias] = ip

    # 阈值换算成字节/秒
    unit = conf["alert_unit"]
    mult = 1
    if unit == "KB":
        mult = 1024
    elif unit == "MB":
        mult = 1024 * 1024
    elif unit == "B":
        mult = 1
    elif unit in ("KBIT", "KBPS", "KBIT/S"):
        mult = 1000 / 8
    elif unit in ("MBIT", "MBPS", "MBIT/S"):
        mult = 1000 * 1000 / 8
    else:
        raise SystemExit("配置错误: threshold_unit 取值非法: %s" % unit)

    # 兼容旧配置：只填了 threshold 没填 threshold_up/down 时，两方向共用该值
    up_raw = conf["alert_threshold_up"]
    dn_raw = conf["alert_threshold_down"]
    if up_raw < 0 and dn_raw < 0 and conf["alert_threshold_legacy"] >= 0:
        up_raw = dn_raw = conf["alert_threshold_legacy"]
    if up_raw < 0:
        up_raw = 0
    if dn_raw < 0:
        dn_raw = 0

    conf["alert_threshold_up"] = up_raw
    conf["alert_threshold_down"] = dn_raw
    # 0 表示该方向不监控 -> 阈值字节数为 0
    conf["threshold_up_bytes"] = up_raw * mult if up_raw > 0 else 0
    conf["threshold_down_bytes"] = dn_raw * mult if dn_raw > 0 else 0
    # 兼容字段：取两者中较大者，供图表阈值线等旧逻辑使用
    conf["threshold_bytes"] = max(conf["threshold_up_bytes"],
                                  conf["threshold_down_bytes"])
    # 两个方向都不监控 -> 告警整体关闭
    conf["alert_any_enabled"] = bool(conf["threshold_up_bytes"] or
                                      conf["threshold_down_bytes"])
    if conf["alert_enabled"] and not conf["alert_any_enabled"]:
        log.warning("[alert] threshold_up 与 threshold_down 均为 0，"
                    "带宽告警已关闭（不监控任何方向）")
    return conf


# --------------------------------------------------------------------------
# 目录拓扑
# --------------------------------------------------------------------------

def logs_dir(conf):
    """日志根目录。

    优先用 [storage] logs_dir 配置（实现「日志/数据分离」），
    未配置时回退到 <data_dir>/logs（向后兼容旧部署）。
    """
    explicit = conf.get("logs_dir")
    if explicit:
        return explicit
    return os.path.join(conf["data_dir"], "logs")


def log_subdir(conf, kind):
    """按用途返回日志子目录。

    kind: runtime / events / alert / chart / report
    """
    sub = {
        "runtime": "runtime",
        "events": "events",
        "alert": "messages/alert",
        "chart": "messages/chart",
        "report": "messages/report",
    }.get(kind)
    if sub is None:
        raise ValueError("未知的日志类型: %s" % kind)
    return os.path.join(logs_dir(conf), *sub.split("/"))


def charts_dir(conf):
    """折线图 PNG 存放目录。"""
    return os.path.join(conf["data_dir"], CHART_SUBDIR)


def ensure_data_dir(conf):
    """确保数据目录及全部子目录存在。返回 True 表示目录可用。"""
    d = conf["data_dir"]
    if d in _DATA_DIR_OK:
        return True
    try:
        os.makedirs(d, exist_ok=True)
        for sub in LOG_SUBDIRS:
            os.makedirs(os.path.join(logs_dir(conf), *sub.split("/")), exist_ok=True)
        os.makedirs(charts_dir(conf), exist_ok=True)
        _DATA_DIR_OK.add(d)
        return True
    except OSError as exc:
        log.error("数据目录不可用 (%s): %s", d, exc)
        return False


def set_process_timezone(offset_hours):
    """把进程时区设为配置的偏移量。

    使用 POSIX TZ 字符串（UTC-8 表示 UTC+8），无需 tzdata 包即可生效。
    作用：让日志按本地时间在午夜轮转，与"当日/本小时"的统计口径一致。

    注意：Windows 没有 time.tzset()，此时仅设置 TZ 环境变量（对 POSIX 库生效），
    图表与报告的时间标签使用显式时区对象计算，不受此影响。
    """
    sign = "+" if offset_hours < 0 else "-"
    os.environ["TZ"] = "UTC%s%d" % (sign, abs(int(offset_hours)))
    if hasattr(time, "tzset"):
        time.tzset()
    else:
        log.debug("当前平台无 time.tzset()，仅设置 TZ 环境变量")


def setup_logging(conf, verbose=False):
    """初始化日志。

    两套日志：
      iKuaiMonitor.log 运行日志（启动、错误、采样异常等），按天轮转，保留 N 天
      events.log  监控事件日志（告警/图表/报告/离线），结构化 JSON，按天轮转
    """
    level = logging.DEBUG if verbose else getattr(logging, conf.get("log_level", "INFO"), logging.INFO)
    log.setLevel(level)
    log.handlers[:] = []
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")

    ensure_data_dir(conf)
    days = max(1, int(conf.get("log_retention_days", 7)))

    # --- 运行日志：logs/runtime/，按天轮转 ---
    try:
        fh = logging.handlers.TimedRotatingFileHandler(
            os.path.join(log_subdir(conf, "runtime"), "iKuaiMonitor.log"),
            when="midnight", interval=1, backupCount=days,
            encoding="utf-8", delay=False)
        fh.suffix = "%Y-%m-%d"
        fh.setFormatter(fmt)
        log.addHandler(fh)
    except OSError as exc:
        print("警告: 无法创建运行日志文件: %s" % exc)

    # --- 事件日志：logs/events/，结构化 JSON，按天轮转 ---
    ev = logging.getLogger("iKuaiMonitor.events")
    ev.setLevel(logging.INFO)
    ev.propagate = False
    ev.handlers[:] = []
    try:
        eh = logging.handlers.TimedRotatingFileHandler(
            os.path.join(log_subdir(conf, "events"), "events.log"),
            when="midnight", interval=1, backupCount=days,
            encoding="utf-8", delay=False)
        eh.suffix = "%Y-%m-%d"
        eh.setFormatter(logging.Formatter("%(message)s"))
        ev.addHandler(eh)
    except OSError as exc:
        print("警告: 无法创建事件日志文件: %s" % exc)

    # --- 消息日志：logs/messages/<类型>/，每类一个按天轮转的文件 ---
    for kind, fname in (("alert", "alert.log"), ("chart", "chart.log"),
                        ("report", "report.log")):
        lg = logging.getLogger("iKuaiMonitor.msg." + kind)
        lg.setLevel(logging.INFO)
        lg.propagate = False
        lg.handlers[:] = []
        try:
            mh = logging.handlers.TimedRotatingFileHandler(
                os.path.join(log_subdir(conf, kind), fname),
                when="midnight", interval=1, backupCount=days,
                encoding="utf-8", delay=False)
            mh.suffix = "%Y-%m-%d"
            mh.setFormatter(logging.Formatter("%(message)s"))
            lg.addHandler(mh)
        except OSError as exc:
            print("警告: 无法创建 %s 消息日志文件: %s" % (kind, exc))

    # --- 控制台 ---
    if conf.get("log_console", True):
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        log.addHandler(sh)

    prune_old_logs(conf)


def prune_old_logs(conf):
    """清理日志文件：按保留天数 + 总大小上限双重约束。

    遍历 logs/ 下的所有子目录（runtime / events / messages/*）：
      1) 超过 retention_days 天的归档文件删除
      2) 剩余归档文件总大小超过 max_total_mb 时，按修改时间从旧到新删除

    只删"归档"文件（带日期后缀，如 xxx.log.2026-12-23），
    绝不碰正在写入的活动文件（无日期后缀）。
    """
    days = max(1, int(conf.get("log_retention_days", 7)))
    max_mb = float(conf.get("log_max_total_mb", 100) or 100)
    root = logs_dir(conf)
    if not os.path.isdir(root):
        return
    cutoff = time.time() - days * 86400
    removed = 0
    archives = []

    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if not name.endswith(".log") and ".log." not in name:
                continue
            path = os.path.join(dirpath, name)
            try:
                if not os.path.isfile(path):
                    continue
                mtime = os.path.getmtime(path)
                size = os.path.getsize(path)
            except OSError:
                continue
            is_archive = ".log." in name
            if not is_archive:
                continue
            if mtime < cutoff:
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    pass
                continue
            archives.append((mtime, size, path))

    if archives:
        total = sum(a[1] for a in archives)
        limit = int(max_mb * 1024 * 1024)
        if total > limit:
            archives.sort(key=lambda a: a[0])
            for _mtime, size, path in archives:
                if total <= limit:
                    break
                try:
                    os.remove(path)
                    total -= size
                    removed += 1
                except OSError:
                    continue
            log.info("日志总量超 %.0f MB，已清理 %d 个归档文件，当前 %.1f MB",
                     max_mb, removed, total / 1024.0 / 1024.0)
    if removed:
        log.info("已清理 %d 个过期/超限的日志文件（保留 %d 天，上限 %.0f MB）",
                 removed, days, max_mb)


def log_event(conf, event, **fields):
    """写一条结构化监控事件到 events.log。"""
    if not conf.get("log_events", True):
        return
    ev = logging.getLogger("iKuaiMonitor.events")
    if not ev.handlers:
        return
    payload = {"ts": time.time(),
               "time": datetime.fromtimestamp(time.time(), tz_of(conf)).strftime("%Y-%m-%d %H:%M:%S"),
               "event": event}
    payload.update(fields)
    try:
        ev.info(json.dumps(payload, ensure_ascii=False))
    except (TypeError, ValueError):
        ev.info(json.dumps({"event": event, "note": "序列化失败"}, ensure_ascii=False))


def log_message(conf, kind, message):
    """写一条消息日志到对应类型的日志文件。

    kind: alert / chart / report
    """
    lg = logging.getLogger("iKuaiMonitor.msg." + kind)
    if not lg.handlers:
        return
    try:
        lg.info("%s | %s", datetime.now(tz_of(conf)).strftime("%Y-%m-%d %H:%M:%S"), message)
    except (TypeError, ValueError):
        lg.info("%s", message)


def write_password(conf, password):
    """把密码写入 config.ini 的 [ikuai] password，并收紧文件权限。"""
    cfg_path = conf.get("_config_path")
    if not cfg_path or not os.path.exists(cfg_path):
        raise ValueError("找不到配置文件路径")

    with open(cfg_path, "r", encoding="utf-8") as fh:
        raw = fh.readlines()

    def _is_password_key(stripped):
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            return False
        key = stripped.split("=", 1)[0].strip().lower()
        return key == "password"

    out = []
    in_ikuai = False
    replaced = False
    for line in raw:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_ikuai = (stripped.lower() == "[ikuai]")
            out.append(line)
            continue
        if in_ikuai and _is_password_key(stripped):
            if not replaced:
                out.append("password = %s\n" % password)
                replaced = True
            continue
        out.append(line)

    if not replaced:
        new = []
        in_ikuai = False
        done = False
        for line in out:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                in_ikuai = (stripped.lower() == "[ikuai]")
                new.append(line)
                if in_ikuai:
                    new.append("password = %s\n" % password)
                    done = True
                continue
            new.append(line)
        out = new
        if not done:
            out.append("\n[ikuai]\npassword = %s\n" % password)

    with open(cfg_path, "w", encoding="utf-8") as fh:
        fh.writelines(out)
    try:
        os.chmod(cfg_path, 0o600)
    except OSError:
        pass
    return cfg_path
