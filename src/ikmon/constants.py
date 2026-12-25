#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全局常量与纯工具函数（无内部依赖，供所有模块引用）。

格式化工具、数值解析、安全转换、消息分片、时区/显示名等纯函数集中在此，
避免各业务模块之间产生循环依赖。
"""

import html
import math
import re
import time
from datetime import datetime, timedelta, timezone

VERSION = "1.8.0"

# Telegram 单条消息字符上限（超出返回 400）
TG_MAX_TEXT = 4096
# 通知失败后的重试退避：base * 2^(n-1)，封顶 max
RETRY_BACKOFF_BASE = 60
RETRY_BACKOFF_MAX = 1800
# 状态文件最小写入间隔（秒），避免高频轮询造成 SD 卡写放大
STATE_WRITE_INTERVAL = 30
# alert_hours 保留的小时数。折线图按「图表覆盖区间」比对小时键，
# 保留少量即可，多留无意义且会让状态文件无限增长。
ALERT_HOURS_KEEP = 6

UA = ("Mozilla/5.0 (Windows NT 10.1; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


# --------------------------------------------------------------------------
# 格式化工具
# --------------------------------------------------------------------------

def fmt_bytes(n):
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        n = 0.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return "%.2f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0
    return "%.2f TB" % n


def fmt_rate(bytes_per_s):
    """速率：字节/秒 -> 人类可读（KB/s 与 Mbps 双写）。"""
    return fmt_rate_ik(bytes_per_s)


def fmt_bytes_ik(n):
    """字节数 -> 爱快面板同款格式：'2.59 GB' / '1.27 KB' / '512 B'。

    爱快面板用 1024 进制并保留两位小数，与本函数一致，
    这样监控显示的累计值能与爱快端逐字节对上。

    对非数值输入返回 "0 B"，不抛异常——这是最后一道防线，
    任何脏数据都不应让通知发送流程崩溃。
    """
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        n = 0.0
    neg = n < 0
    n = abs(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                txt = "%d B" % int(n)
            else:
                txt = "%.2f %s" % (n, unit)
            return ("-" + txt) if neg else txt
        n /= 1024.0
    return "%.2f TB" % n


def fmt_rate_kb_only(bytes_per_s):
    """速率只显示 KB/s（不带 Mbps），供 show_mbps=false 时使用。"""
    return "%.1f KB/s" % (float(bytes_per_s or 0) / 1024.0)


def fmt_rate_ik(bytes_per_s):
    """速率 -> 爱快面板同款格式：'0.0 KB/s (0.00 Mbps)'。"""
    v = float(bytes_per_s or 0)
    return "%.1f KB/s (%.2f Mbps)" % (v / 1024.0, v * 8 / 1000000.0)


def fmt_uptime(seconds):
    """在线时长 -> '13天3时48分'（爱快端同款格式）。"""
    s = int(seconds or 0)
    if s <= 0:
        return "-"
    d = s // 86400
    h = (s % 86400) // 3600
    m = (s % 3600) // 60
    if d > 0:
        return "%d天%d时%d分" % (d, h, m)
    if h > 0:
        return "%d时%d分" % (h, m)
    return "%d分" % m


def uptime_seconds(st, now=None):
    """由爱快的 uptime / timestamp 字段推算在线时长（秒）。

    实测两个字段一致：uptime='2026-12-17 09:03:27' 与 timestamp=1797469407
    推算出的在线时长完全相同。优先用 timestamp（无需解析日期），
    解析失败再退回 uptime 字符串。
    """
    if now is None:
        now = time.time()
    now = _safe_float(now, time.time())
    ts = _safe_int(st.get("timestamp"))
    if ts > 0:
        sec = now - ts
        return int(sec) if sec > 0 else 0
    up = (st.get("uptime") or "").strip()
    if up:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                t = datetime.strptime(up, fmt)
                sec = now - t.timestamp()
                return int(sec) if sec > 0 else 0
            except ValueError:
                continue
    return 0


def fmt_rate_short(bytes_per_s):
    """图表用短标签。统一用 KB，符合爱快面板口径。"""
    v = float(bytes_per_s or 0) / 1024.0
    if v >= 100:
        return "%dK" % v
    return "%.1fK" % v


def fmt_date_cn(dt):
    """2026-12-24 -> '2026年12月24日'"""
    return "%d年%d月%d日" % (dt.year, dt.month, dt.day)


def fmt_md_cn(dt):
    """2026-12-24 -> '12月24日'（图表区间标注用，更紧凑）"""
    return "%d月%d日" % (dt.month, dt.day)


def fmt_time_cn(dt, seconds=False):
    """09:05 -> '9点05分'（整点显示为 '9点'）；seconds=True -> '9点05分30秒'"""
    if seconds:
        return "%d点%02d分%02d秒" % (dt.hour, dt.minute, dt.second)
    if dt.minute == 0:
        return "%d点" % dt.hour
    return "%d点%02d分" % (dt.hour, dt.minute)


def fmt_datetime_cn(dt, seconds=False):
    """完整中文日期时间：'2026年12月24日 9点05分30秒'"""
    return "%s %s" % (fmt_date_cn(dt), fmt_time_cn(dt, seconds))


def fmt_stamp_cn(conf, dt, seconds=False):
    """通知用的时间戳，支持 region 前缀与 show_date 开关。

    show_date=false -> 只显示 '9点05分'
    region=北京     -> '北京:2026年12月24日 9点05分'
    """
    region = (conf.get("region") or "").strip()
    show_date = conf.get("show_date", True)
    if show_date:
        base = fmt_date_cn(dt)
    else:
        base = ""
    time_txt = fmt_time_cn(dt, seconds)
    if base:
        out = "%s %s" % (base, time_txt)
    else:
        out = time_txt
    if region:
        out = "%s:%s" % (region, out)
    return out


def fmt_threshold(threshold_bytes, unit="KB"):
    """阈值回显，如 '1500KB/s' / '1.5MB/s' / '1500kbit/s'"""
    unit = (unit or "KB").upper()
    if unit == "KB":
        return "%gKB/s" % (threshold_bytes / 1024.0)
    if unit == "MB":
        return "%gMB/s" % (threshold_bytes / 1024.0 / 1024.0)
    if unit == "B":
        return "%gB/s" % threshold_bytes
    if unit in ("KBIT", "KBPS"):
        return "%gkbit/s" % (threshold_bytes * 8 / 1000.0)
    if unit in ("MBIT", "MBPS"):
        return "%gMbit/s" % (threshold_bytes * 8 / 1000000.0)
    return "%gKB/s" % (threshold_bytes / 1024.0)


# --------------------------------------------------------------------------
# 数值解析
# --------------------------------------------------------------------------

def parse_rate_value(value, default=0.0):
    """爱快速率字段：可能是数字(字节/秒)，也可能是 "486 B/s" / "5.94 KB/s"。"""
    if value is None:
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        pass
    # 手工扫描数字：支持小数点与千分位逗号（"1,234.5 KB/s"）。
    # 原实现遇到逗号就截断成 "1"，读数偏差 1000 倍。
    num = ""
    i = 0
    n = len(text)
    if i < n and text[i] in "-+":
        num += text[i]
        i += 1
    seen_dot = False
    while i < n:
        ch = text[i]
        if ch.isdigit():
            num += ch
            i += 1
            continue
        if ch == "." and not seen_dot:
            # 小数点：后面必须跟数字才认，否则是句点
            if i + 1 < n and text[i + 1].isdigit():
                num += "."
                seen_dot = True
                i += 1
                continue
            break
        if ch == "," and num and not seen_dot:
            # 千分位：后面必须是数字才跳过
            if i + 1 < n and text[i + 1].isdigit():
                i += 1
                continue
            break
        break
    if not num:
        return default
    try:
        val = float(num)
    except ValueError:
        return default
    low = text.lower()
    if "mb/s" in low or "mbps" in low:
        return val * 1024 * 1024 if "mb/s" in low else val * 1000000 / 8
    if "kb/s" in low:
        return val * 1024
    if "kbps" in low:
        return val * 1000 / 8
    if "b/s" in low:
        return val
    return val


def parse_size_value(value, default=0.0):
    """累计流量字段：可能是整数字节，也可能是 "238.05 MB"。

    负值一律归零：爱快计数器异常时可能返回负数，
    直接参与差分/比较会导致统计错乱或抛异常。
    """
    if value is None:
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if value > 0 else 0.0
    text = str(value).strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        pass
    num = ""
    i = 0
    n = len(text)
    if i < n and text[i] in "-+":
        num += text[i]
        i += 1
    seen_dot = False
    while i < n:
        ch = text[i]
        if ch.isdigit():
            num += ch
            i += 1
            continue
        if ch == "." and not seen_dot:
            if i + 1 < n and text[i + 1].isdigit():
                num += "."
                seen_dot = True
                i += 1
                continue
            break
        if ch == "," and num and not seen_dot:
            if i + 1 < n and text[i + 1].isdigit():
                i += 1
                continue
            break
        break
    if not num:
        return default
    try:
        val = float(num)
    except ValueError:
        return default
    if val < 0:
        return 0.0
    low = text.lower()
    for suffix, mult in (("tb", 1024 ** 4), ("gb", 1024 ** 3), ("mb", 1024 ** 2),
                         ("kb", 1024), ("b", 1)):
        if suffix in low:
            return val * mult
    return val


# --------------------------------------------------------------------------
# 安全转换 / 辅助
# --------------------------------------------------------------------------

def _safe_int(value, default=0):
    """安全转 int，用于 %d 格式化。"""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value, default=0.0):
    """尽最大努力转成 float；转换不了就用默认值。

    用于兜底上游（爱快接口）的异常类型，避免 TypeError 打断采集循环。
    """
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return f


def pick(row, keys):
    """按顺序取第一个存在且非 None 的键（不能用 or，0 是有效值）。"""
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return None


def _fmt_window(sec):
    """把告警窗口秒数格式化成整数文本（60 -> "60"）。"""
    try:
        return "%d" % int(round(float(sec)))
    except (TypeError, ValueError):
        return "60"


def split_message(text, limit):
    """把过长文本按行切成不超过 limit 字符的多段。

    Telegram 单条消息上限 4096 字符。设备较多时报告会超限，直接发送会
    得到 400 错误。这里按行边界切分，尽量不破坏段落结构。
    """
    if limit <= 0 or len(text) <= limit:
        return [text]
    parts = []
    cur = []
    cur_len = 0
    for line in text.split("\n"):
        add = len(line) + 1
        if cur and cur_len + add > limit:
            parts.append("\n".join(cur))
            cur = []
            cur_len = 0
        # 单行本身就超限：硬切
        while len(line) > limit:
            room = limit - cur_len - 1
            if room <= 0:
                break
            cur.append(line[:room])
            cur_len += room + 1
            line = line[room:]
            parts.append("\n".join(cur))
            cur = []
            cur_len = 0
        cur.append(line)
        cur_len += add
    if cur:
        parts.append("\n".join(cur))
    return [p for p in parts if p]


def tz_of(conf):
    return timezone(timedelta(hours=conf["tz_offset"]))


def display_name(conf, ip):
    """生成对外展示的设备名。

    show_ip = false（默认）时只返回自定义名称，绝不暴露 IP 地址。
    show_ip = true 时返回 "名称 (IP)"。
    """
    alias = conf["names"].get(ip, "")
    if not alias:
        return ip
    if conf.get("show_ip"):
        return "%s (%s)" % (alias, ip)
    return alias
