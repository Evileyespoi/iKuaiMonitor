#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
iKuaiMonitor 回归测试：覆盖原 selftest 未触及的异常路径。

原自测只走正常流程。本次修复的缺陷全部位于异常路径：
配置损坏、密码特殊字符、通知发送失败、爱快计数器清零、
会话失效导致的封包回退、采样文件规模增长。

运行： python3 regress.py
"""
import json
import logging
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))
import iKuaiMonitor as M   # noqa: E402

CHECKS = []


def check(name, cond, extra=""):
    CHECKS.append((name, bool(cond), extra))
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))


def write_cfg(path, tmp, extra=""):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("""
[ikuai]
host = 127.0.0.1
port = 18099
username = admin
password = testpass
timeout = 8

[telegram]
token = 123:FAKE
chat_id = 999
proxy =

[display]
show_ip = false

[monitor]
poll_interval = 1
targets = 192.168.1.220=myserver
tz_offset = 8

[alert]
enabled = true
threshold = 1500
threshold_unit = KB
mode = either
window = 60
count = 3
cooldown = 600

[report]
enabled = true
interval = 3600
align = false

[chart]
enabled = true
interval = 1800
window = 1800
align = false
width = 900
height = 520

[storage]
dir = %s/data
retention_hours = 168

[logging]
retention_days = 7
level = INFO
console = false
event_log = true
%s
""" % (tmp, extra))


def main():
    tmp = tempfile.mkdtemp(prefix="ikmon_regress_")
    cfg_path = os.path.join(tmp, "config.ini")
    write_cfg(cfg_path, tmp)

    # ========== 1. 配置解析边界 ==========
    print("\n--- 配置解析 ---")
    conf = M.load_config(cfg_path)
    check("正常配置可加载", conf["targets"] == ["192.168.1.220"])

    # 1.1 密码含 % —— 曾导致 InterpolationSyntaxError，用户写入后无法启动
    p_pct = os.path.join(tmp, "pct.ini")
    write_cfg(p_pct, tmp)
    with open(p_pct, "a", encoding="utf-8") as fh:
        fh.write("")
    txt = open(p_pct, encoding="utf-8").read().replace(
        "password = testpass", "password = pa%ssword")
    open(p_pct, "w", encoding="utf-8").write(txt)
    try:
        c = M.load_config(p_pct)
        check("密码含 % 可正常解析", c["ik_pass"] == "pa%ssword", repr(c["ik_pass"]))
    except Exception as e:
        check("密码含 % 可正常解析", False, "%s: %s" % (type(e).__name__, e))

    # 1.2 非法数值 —— 曾抛裸 ValueError traceback
    p_bad = os.path.join(tmp, "bad.ini")
    write_cfg(p_bad, tmp)
    txt = open(p_bad, encoding="utf-8").read().replace("timeout = 8", "timeout = abc")
    open(p_bad, "w", encoding="utf-8").write(txt)
    try:
        M.load_config(p_bad)
        check("非法数值给出可读提示", False, "未报错")
    except SystemExit as e:
        check("非法数值给出可读提示", "无法解析" in str(e), str(e)[:60])
    except Exception as e:
        check("非法数值给出可读提示", False, "抛了裸 %s" % type(e).__name__)

    # 1.3 poll_interval=0 曾导致每 0.1 秒打一次爱快
    p_zero = os.path.join(tmp, "zero.ini")
    write_cfg(p_zero, tmp)
    txt = open(p_zero, encoding="utf-8").read().replace(
        "poll_interval = 1", "poll_interval = 0")
    open(p_zero, "w", encoding="utf-8").write(txt)
    c = M.load_config(p_zero)
    check("poll_interval=0 被钳制为 1", c["poll_interval"] >= 1, str(c["poll_interval"]))

    # 1.4 占位符检测须覆盖 config.ini.example 里实际使用的 YOUR_* 形式
    p_ph = os.path.join(tmp, "ph.ini")
    write_cfg(p_ph, tmp)
    txt = open(p_ph, encoding="utf-8").read()
    txt = txt.replace("token = 123:FAKE", "token = YOUR_BOT_TOKEN")
    txt = txt.replace("chat_id = 999", "chat_id = YOUR_CHAT_ID")
    open(p_ph, "w", encoding="utf-8").write(txt)
    try:
        M.load_config(p_ph)
        check("YOUR_BOT_TOKEN 占位符被拦截", False, "竟然通过了")
    except SystemExit:
        check("YOUR_BOT_TOKEN 占位符被拦截", True)

    # ========== 2. write_password ==========
    print("\n--- 密码写入 ---")
    p_wp = os.path.join(tmp, "wp.ini")
    write_cfg(p_wp, tmp)
    txt = open(p_wp, encoding="utf-8").read().replace(
        "password = testpass", "password = oldpass\npassword_hint = keepme")
    open(p_wp, "w", encoding="utf-8").write(txt)
    c = M.load_config(p_wp)
    M.write_password(c, "newpass")
    content = open(p_wp, encoding="utf-8").read()
    check("write_password 只写一行 password",
          content.count("password = ") == 1,
          "count=%d" % content.count("password = "))
    check("write_password 不误伤 password_hint",
          "password_hint = keepme" in content)
    check("write_password 写入新密码", "password = newpass" in content)

    # 写入含 % 的密码后必须仍能读回
    p_wp2 = os.path.join(tmp, "wp2.ini")
    write_cfg(p_wp2, tmp)
    c2 = M.load_config(p_wp2)
    M.write_password(c2, "pa%ssword")
    try:
        c3 = M.load_config(p_wp2)
        check("写入含 % 的密码后可读回", c3["ik_pass"] == "pa%ssword",
              repr(c3["ik_pass"]))
    except Exception as e:
        check("写入含 % 的密码后可读回", False, "%s: %s" % (type(e).__name__, e))

    # ========== 3. 爱快客户端封包回退 ==========
    print("\n--- 爱快客户端 ---")
    ik = M.IkuaiClient(conf)
    check("初始封包字段为 func_name", ik._func_key == "func_name", ik._func_key)

    # 会话失效(10014)绝不能触发 funcname 回退
    check("10014 不视为函数不存在",
          not M.IkuaiClient._is_func_unknown("10014", "no login"))
    check("10008 不视为函数不存在",
          not M.IkuaiClient._is_func_unknown("10008", "login required"))
    check("明确无此函数才回退",
          M.IkuaiClient._is_func_unknown("10001", "no such function"))
    check("参数错误不回退",
          not M.IkuaiClient._is_func_unknown("30001", "invalid param"))
    check("泛化错误信息不回退",
          not M.IkuaiClient._is_func_unknown("99999", "something failed"))

    # 模拟：登录成功但调用一直返回 10014，验证 _func_key 不被污染
    class H:
        def __init__(self):
            self.jar = []
            self.sent = []

        def post_json(self, url, payload, timeout=None):
            self.sent.append((url.rsplit("/", 1)[-1], dict(payload)))
            if url.endswith("/login"):
                return {"Result": 10000, "ErrMsg": "Success"}
            return {"Result": 10014, "ErrMsg": "no login"}

    ik2 = M.IkuaiClient(conf)
    ik2.http = H()
    ik2._sess = "x"
    try:
        ik2.terminals()
    except Exception:
        pass
    check("会话失效不污染 _func_key", ik2._func_key == "func_name", ik2._func_key)

    # 登录失败不得改写共享 conf
    c4 = M.load_config(cfg_path)
    before = c4["ik_legacy_pass"]

    class HFail:
        def post_json(self, url, payload, timeout=None):
            return {"Result": 10001, "ErrMsg": "wrong pass"}
    ik3 = M.IkuaiClient(c4)
    ik3.http = HFail()
    try:
        ik3.login()
    except Exception:
        pass
    check("登录失败不改写共享 conf", c4["ik_legacy_pass"] == before,
          "%s -> %s" % (before, c4["ik_legacy_pass"]))

    # ========== 4. 通知失败语义 ==========
    print("\n--- 通知失败语义 ---")

    class FailTG:
        def __init__(self):
            self.calls = 0

        def send_message(self, *a, **k):
            self.calls += 1
            raise RuntimeError("network down")

        def send_photo(self, *a, **k):
            self.calls += 1
            raise RuntimeError("network down")

    mon = M.Monitor.__new__(M.Monitor)
    mon.conf = conf
    mon.state = M.load_state(conf)
    mon.tz = M.tz_of(conf)
    mon.tg = FailTG()
    mon.report_fail_count = 0
    mon.chart_fail_count = 0
    mon.samples = {}
    import collections
    mon.samples["192.168.1.220"] = collections.deque(
        [(time.time() - 60, 1e6, 2e6), (time.time(), 1.2e6, 2.2e6)])
    mon.exceed = {}

    mon.state["next_report_ts"] = 0
    for _ in range(60):
        mon.send_report()
    check("报告失败不会每轮重发", mon.tg.calls <= 2,
          "60 轮触发 %d 次 HTTP" % mon.tg.calls)
    check("报告失败后有退避", mon.state.get("next_report_ts", 0) > time.time(),
          "next_report_ts=%.0f" % mon.state.get("next_report_ts", 0))

    # 告警失败不得占用冷却窗口
    mon2 = M.Monitor.__new__(M.Monitor)
    mon2.conf = conf
    mon2.state = M.load_state(conf)
    mon2.tz = M.tz_of(conf)
    mon2.tg = FailTG()
    mon2.exceed = {"192.168.1.220": collections.deque()}
    st = M.ip_state(mon2.state, "192.168.1.220")
    ts = time.time()
    for k in range(3):
        mon2._check_alert("192.168.1.220", st, ts + k * 0.1, 10 * 1024 * 1024, 0)
    check("告警失败不占用冷却窗口",
          not st.get("last_alert_ts"),
          "last_alert_ts=%s" % st.get("last_alert_ts"))
    check("告警失败仍计入触发次数（口径=真实触发）",
          (st.get("alerts_hour") or 0) == 1,
          "alerts_hour=%s" % st.get("alerts_hour"))

    # ========== 4b. 数值解析边界 ==========
    print("\n--- 数值解析 ---")
    check("解析 '5.94 KB/s'",
          abs(M.parse_rate_value("5.94 KB/s") - 5.94 * 1024) < 0.01,
          str(M.parse_rate_value("5.94 KB/s")))
    check("解析 '238.05 MB'",
          abs(M.parse_size_value("238.05 MB") - 238.05 * 1024 ** 2) < 1,
          str(M.parse_size_value("238.05 MB")))
    # 千分位：原实现会在逗号处截断成 "1"，读数偏差 1000 倍
    check("解析 '1,234 KB/s' 不被千分位截断",
          abs(M.parse_rate_value("1,234 KB/s") - 1234 * 1024) < 1,
          str(M.parse_rate_value("1,234 KB/s")))
    check("解析 '1,234.56 MB/s'",
          abs(M.parse_rate_value("1,234.56 MB/s") - 1234.56 * 1024 ** 2) < 1,
          str(M.parse_rate_value("1,234.56 MB/s")))
    check("解析 '0.00 B/s' 为 0",
          M.parse_rate_value("0.00 B/s") == 0.0,
          str(M.parse_rate_value("0.00 B/s")))
    check("解析空值回退默认",
          M.parse_rate_value("", 7.0) == 7.0)

    # ========== 4c. region / show_date 配置生效 ==========
    print("\n--- region/show_date ---")
    from datetime import datetime as _dt
    c_reg = M.load_config(cfg_path)
    c_reg["region"] = "北京"
    c_reg["show_date"] = True
    txt_reg = M.fmt_stamp_cn(c_reg, _dt(2026, 12, 24, 9, 30, 5), seconds=True)
    check("region 显示在日期前", txt_reg.startswith("北京:"), txt_reg)
    c_reg["show_date"] = False
    txt_nodate = M.fmt_stamp_cn(c_reg, _dt(2026, 12, 24, 9, 30, 5), seconds=True)
    check("show_date=false 隐藏日期",
          "年" not in txt_nodate and "点" in txt_nodate, txt_nodate)

    # ========== 5. 报告分片 ==========
    print("\n--- 报告分片 ---")
    long_text = "\n".join("第 %d 行内容比较长用来测试分片逻辑" % i for i in range(400))
    parts = M.split_message(long_text, 4096)
    check("长报告被切成多条", len(parts) > 1, "%d 段" % len(parts))
    check("每段都不超限", all(len(p) <= 4096 for p in parts),
          "最长 %d" % max(len(p) for p in parts))
    check("分片后内容不丢失",
          sum(p.count("\n") + 1 for p in parts) == long_text.count("\n") + 1)
    check("短报告不分片", len(M.split_message("短文本", 4096)) == 1)

    # ========== 6. 日志清理 ==========
    print("\n--- 日志清理 ---")
    d = os.path.join(tmp, "data")
    os.makedirs(d, exist_ok=True)
    active = os.path.join(d, "logs", "runtime", "iKuaiMonitor.log")
    ev_active = os.path.join(d, "logs", "events", "events.log")
    archive = os.path.join(d, "logs", "runtime", "iKuaiMonitor.log.2020-01-01")
    for _sub in ("runtime", "events", "messages/alert", "messages/chart", "messages/report"):
        os.makedirs(os.path.join(d, "logs", *_sub.split("/")), exist_ok=True)
    for f in (active, ev_active, archive):
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("x\n")
    old = time.time() - 30 * 86400
    for f in (active, ev_active, archive):
        os.utime(f, (old, old))
    c5 = M.load_config(cfg_path)
    c5["data_dir"] = d
    c5["log_retention_days"] = 7
    M.prune_old_logs(c5)
    check("活动日志文件不被清理", os.path.exists(active))
    check("活动 events.log 不被清理", os.path.exists(ev_active))
    check("过期归档日志被清理", not os.path.exists(archive))

    # ========== 7. 采样存储 ==========
    print("\n--- 采样存储 ---")
    import csv as _csv
    sp = os.path.join(d, "samples.csv")
    now = time.time()
    with open(sp, "w", newline="", encoding="utf-8") as fh:
        w = _csv.writer(fh)
        w.writerow(["ts", "ip", "up", "down", "ik_total_up", "ik_total_down"])
        for i in range(30000):
            w.writerow([now - 30000 + i, "192.168.1.220", 100, 200, 1, 2])
    c6 = M.load_config(cfg_path)
    c6["data_dir"] = d
    c6["retention_hours"] = 1
    M.prune_samples(c6)
    lines = open(sp, encoding="utf-8").read().strip().split("\n")
    check("采样裁剪后行数正确", len(lines) < 30001, "剩 %d 行" % len(lines))
    check("裁剪后保留表头", lines[0].startswith("ts,"))

    # 尾部读取
    c7 = M.load_config(cfg_path)
    c7["data_dir"] = d
    out = M.load_recent_samples(c7, 3600)
    check("尾部读取能取到最近采样", len(out) > 0, "取到 %d 个 IP" % len(out))

    # ========== 8. 告警文案跟随配置 ==========
    print("\n--- 告警文案 ---")
    mon3 = M.Monitor.__new__(M.Monitor)
    c8 = M.load_config(cfg_path)
    c8["alert_window"] = 30
    mon3.conf = c8
    mon3.state = M.load_state(c8)
    mon3.tz = M.tz_of(c8)
    sent = []

    class CapTG:
        def __init__(self):
            self.photos = []

        def send_message(self, text, *a, **k):
            sent.append(text)

        def send_photo(self, path, caption, *a, **k):
            self.photos.append((path, caption))
    mon3.tg = CapTG()
    mon3.exceed = {"192.168.1.220": collections.deque()}
    st3 = M.ip_state(mon3.state, "192.168.1.220")
    ts3 = time.time()
    for k in range(3):
        mon3._check_alert("192.168.1.220", st3, ts3 + k * 0.1, 10 * 1024 * 1024, 0)
    check("告警文案跟随 alert_window 配置",
          bool(sent) and "30 秒内" in sent[0],
          sent[0].split("\n")[3] if sent else "未发送")

    # ========== 9. 计数器清零处理 ==========
    print("\n--- 爱快计数器清零 ---")
    mon4 = M.Monitor.__new__(M.Monitor)
    mon4.conf = conf
    mon4.state = M.load_state(conf)
    mon4.tz = M.tz_of(conf)
    mon4.tg = CapTG()
    mon4.exceed = {"192.168.1.220": collections.deque()}
    mon4.samples = {"192.168.1.220": collections.deque()}
    mon4.last_prune = 0
    mon4.consecutive_errors = 0
    mon4.report_fail_count = 0
    mon4.chart_fail_count = 0
    st4 = M.ip_state(mon4.state, "192.168.1.220")
    st4["prev_ik_up"] = 5000000000.0
    st4["prev_ik_down"] = 3000000000.0
    st4["hour_up"] = 1000.0
    st4["day_up"] = 1000.0
    st4["total_up"] = 1000.0
    # 模拟清零后计数器变小
    class ResetIK:
        def terminals(self):
            return [{"ip": "192.168.1.220", "up": 100.0, "down": 200.0,
                     "total_up": 100.0, "total_down": 200.0,
                     "mac": "aa:bb", "name": "myserver"}]
    mon4.ik = ResetIK()
    mon4.poll_once()
    st4b = M.ip_state(mon4.state, "192.168.1.220")
    # total_* 现在直接取爱快计数器原值（与爱快端一致），
    # 所以清零后 total_up 会跟随爱快变小；需要保证的是：
    #  1) 分段累计(day/hour)不出现负增量
    #  2) 基线重新起算，下一轮恢复正常差分
    # 清零不影响 day_up 的"非负"性质（跨日时 day_up 本就会被重置为 0）
    check("计数器清零时当日累计不出现负增量",
          st4b["day_up"] >= 0.0, "day_up=%.0f" % st4b["day_up"])
    check("设备累计跟随爱快原值(清零后变小)",
          st4b["total_up"] == 100.0, "total_up=%.0f" % st4b["total_up"])
    check("计数器清零后重新起算基线",
          st4b["prev_ik_up"] == 100.0, "prev_ik_up=%s" % st4b["prev_ik_up"])

    # ========== 10. 累计口径与爱快端一致 ==========
    print("\n--- 累计口径与爱快端一致 ---")
    mon5 = M.Monitor.__new__(M.Monitor)
    mon5.conf = conf
    mon5.state = M.load_state(conf)
    mon5.tz = M.tz_of(conf)
    mon5.tg = CapTG()
    mon5.exceed = {"192.168.1.220": collections.deque()}
    mon5.samples = {"192.168.1.220": collections.deque()}
    mon5.last_prune = 0
    mon5.consecutive_errors = 0
    mon5.report_fail_count = 0
    mon5.chart_fail_count = 0

    class FixedIK:
        def terminals(self):
            return [{"ip": "192.168.1.220", "up": 1000.0, "down": 2000.0,
                     "total_up": 6028382483.0, "total_down": 1098127310.0,
                     "mac": "aa:bb", "name": "myserver",
                     "connect_num": 8, "uptime": "2026-12-17 09:03:27",
                     "timestamp": 1797469407}]
    mon5.ik = FixedIK()
    mon5.poll_once()
    st5 = M.ip_state(mon5.state, "192.168.1.220")
    check("设备累计=爱快 total_up 原值",
          st5["total_up"] == 6028382483.0, "total_up=%.0f" % st5["total_up"])
    check("设备累计=爱快 total_down 原值",
          st5["total_down"] == 1098127310.0, "total_down=%.0f" % st5["total_down"])
    check("当日累计走差分(不等于设备累计)",
          st5["day_up"] != st5["total_up"],
          "day=%.0f total=%.0f" % (st5["day_up"], st5["total_up"]))
    check("采集到当前连接数", st5.get("connect_num") == 8,
          "connect_num=%s" % st5.get("connect_num"))
    check("采集到 uptime 字段", st5.get("uptime") == "2026-12-17 09:03:27",
          "uptime=%s" % st5.get("uptime"))
    check("采集到 timestamp 字段", st5.get("timestamp") == 1797469407,
          "timestamp=%s" % st5.get("timestamp"))

    # ========== 11. 爱快同款格式化 ==========
    print("\n--- 爱快同款格式化 ---")
    check("fmt_bytes_ik 与爱快一致(5.61 GB)",
          M.fmt_bytes_ik(6028382483) == "5.61 GB", M.fmt_bytes_ik(6028382483))
    check("fmt_bytes_ik 千分位(1.27 KB)",
          M.fmt_bytes_ik(1300) == "1.27 KB", M.fmt_bytes_ik(1300))
    check("fmt_bytes_ik 字节(512 B)",
          M.fmt_bytes_ik(512) == "512 B", M.fmt_bytes_ik(512))
    check("fmt_rate_ik 双单位",
          M.fmt_rate_ik(0) == "0.0 KB/s (0.00 Mbps)", M.fmt_rate_ik(0))
    check("fmt_uptime 天时分",
          M.fmt_uptime(13 * 86400 + 3 * 3600 + 48 * 60) == "13天3时48分",
          M.fmt_uptime(13 * 86400 + 3 * 3600 + 48 * 60))
    check("fmt_uptime 小时",
          M.fmt_uptime(3600 + 300) == "1时5分", M.fmt_uptime(3600 + 300))

    # ========== 12. 整点对齐 ==========
    print("\n--- 整点对齐 ---")
    from datetime import timezone as _tz, timedelta as _td
    tz8 = _tz(_td(hours=8))

    class _F:
        def __init__(self, tz):
            self.tz = tz
        def _next_aligned(self, now, interval, align):
            return M.Monitor._next_aligned(self, now, interval, align)
    f8 = _F(tz8)
    from datetime import datetime as _dt
    b = _dt(2026, 12, 24, 14, 4, 53, tzinfo=tz8)
    n = f8._next_aligned(b.timestamp(), 3600, True)
    d = _dt.fromtimestamp(n, tz8)
    check("报告对齐到本地整点",
          d.hour == 15 and d.minute == 0 and d.second == 0,
          d.strftime("%m-%d %H:%M:%S"))
    b2 = _dt(2026, 12, 24, 23, 30, 0, tzinfo=tz8)
    n2 = f8._next_aligned(b2.timestamp(), 3600, True)
    d2 = _dt.fromtimestamp(n2, tz8)
    check("跨日对齐到次日零点",
          d2.hour == 0 and d2.minute == 0 and d2.day == 25,
          d2.strftime("%m-%d %H:%M:%S"))

    # ========== 13. 折线图仅告警时发送 ==========
    print("\n--- 折线图仅告警时发送 ---")
    from datetime import datetime as _dt2
    mon6 = M.Monitor.__new__(M.Monitor)
    mon6.conf = conf
    mon6.state = M.load_state(conf)
    mon6.tz = M.tz_of(conf)
    mon6.samples = {}
    mon6.exceed = {}
    mon6.last_prune = 0
    mon6.consecutive_errors = 0
    mon6.report_fail_count = 0
    mon6.chart_fail_count = 0
    mon6.tg = CapTG()
    ip = conf["targets"][0]
    mon6.samples[ip] = collections.deque(
        [(time.time() - 120, 1000.0, 2000.0), (time.time(), 1500.0, 2500.0)])
    st6 = M.ip_state(mon6.state, ip)

    # 未告警 -> 不发送。
    # 注意不能用 force=True：force 是命令行手动触发模式（--chart-now），
    # 该模式按设计忽略"仅告警才发"限制。这里要测的是定时任务语义。
    # 同时要把 next_chart_ts 置 0，否则会因"未到发送时间"提前返回
    mon6.state["next_chart_ts"] = 0
    sent_none = mon6.send_chart()
    check("无告警时不发送折线图", sent_none == 0, "sent=%s" % sent_none)

    # 精确整点语义（与实机一致：align=true, window=3600）：
    # 9:37 告警写入 "2026-12-25 09"，10:00 整点发图覆盖 9:00~10:00，应命中并发送。
    _orig_align, _orig_win = conf["chart_align"], conf["chart_window"]
    conf["chart_align"], conf["chart_window"] = True, 3600
    ts_937 = _dt2(2026, 12, 25, 9, 37, 31, tzinfo=mon6.tz).timestamp()
    ts_1000 = _dt2(2026, 12, 25, 10, 0, 2, tzinfo=mon6.tz).timestamp()
    mon6.samples[ip] = collections.deque(
        [(ts_937 - 30, 1000.0, 2000.0), (ts_937, 4000000.0, 24000.0),
         (ts_1000 - 5, 0.0, 0.0)])
    mon6.state["next_chart_ts"] = 0
    st6["alert_hours"] = {"2026-12-25 09": 1}
    sent_some = mon6.send_chart(now=ts_1000)
    check("9点告警 -> 10点整点发送折线图", sent_some == 1, "sent=%s" % sent_some)

    # 10 点时段内的告警不能在 10:00 发图（应在 11:00 发）
    st6["alert_hours"] = {"2026-12-25 10": 1}
    mon6.state["next_chart_ts"] = 0
    sent_wrong = mon6.send_chart(now=ts_1000)
    check("当前小时告警不在本整点发图", sent_wrong == 0, "sent=%s" % sent_wrong)

    # 告警发生在其他小时 -> 当前小时不应发送
    st6["alert_hours"] = {"2000-01-01 00": 1}
    mon6.state["next_chart_ts"] = 0
    sent_old = mon6.send_chart()
    check("告警在其他小时时不发送", sent_old == 0, "sent=%s" % sent_old)

    # 手动触发(force)应无视"仅告警"限制，保证 --chart-now 一定能看到效果
    sent_force = mon6.send_chart(force=True)
    check("手动触发时无视仅告警限制", sent_force == 1, "sent=%s" % sent_force)
    conf["chart_align"], conf["chart_window"] = _orig_align, _orig_win

    # ========== 14. 日报时刻调度 ==========
    print("\n--- 日报时刻调度 ---")
    mon7 = M.Monitor.__new__(M.Monitor)
    c_times = M.load_config(cfg_path)
    c_times["report_times"] = [(8, 0), (20, 0)]
    mon7.conf = c_times
    mon7.tz = M.tz_of(c_times)
    tz8 = mon7.tz
    b = _dt2(2026, 12, 24, 9, 30, 0, tzinfo=tz8)
    nxt = mon7._next_report_time(b.timestamp())
    d = _dt2.fromtimestamp(nxt, tz8)
    check("09:30 排到当日 20:00",
          d.hour == 20 and d.minute == 0 and d.day == 24,
          d.strftime("%m-%d %H:%M:%S"))
    b2 = _dt2(2026, 12, 24, 20, 30, 0, tzinfo=tz8)
    nxt2 = mon7._next_report_time(b2.timestamp())
    d2 = _dt2.fromtimestamp(nxt2, tz8)
    check("20:30 排到次日 08:00",
          d2.hour == 8 and d2.minute == 0 and d2.day == 25,
          d2.strftime("%m-%d %H:%M:%S"))
    b3 = _dt2(2026, 12, 24, 7, 59, 0, tzinfo=tz8)
    nxt3 = mon7._next_report_time(b3.timestamp())
    d3 = _dt2.fromtimestamp(nxt3, tz8)
    check("07:59 排到当日 08:00",
          d3.hour == 8 and d3.minute == 0 and d3.day == 24,
          d3.strftime("%m-%d %H:%M:%S"))

    # ========== 15. 日志大小上限 ==========
    print("\n--- 日志大小上限 ---")
    d8 = os.path.join(tmp, "data8")
    os.makedirs(d8, exist_ok=True)
    c8 = M.load_config(cfg_path)
    c8["data_dir"] = d8
    c8["log_retention_days"] = 7
    c8["log_max_total_mb"] = 1   # 1MB 上限
    # 造 3 个各 600KB 的归档文件 -> 合计 1.8MB 超限
    os.makedirs(os.path.join(d8, "logs", "runtime"), exist_ok=True)
    for i in range(3):
        fp = os.path.join(d8, "logs", "runtime", "iKuaiMonitor.log.2026-01-0%d" % (i + 1))
        with open(fp, "wb") as fh:
            fh.write(b"x" * (600 * 1024))
    M.prune_old_logs(c8)
    total = sum(os.path.getsize(os.path.join(dp, f))
                for dp, _dn, fns in os.walk(os.path.join(d8, "logs"))
                for f in fns if ".log." in f)
    check("日志总量超上限时被清理", total <= 1024 * 1024,
          "剩余 %.2f MB" % (total / 1024.0 / 1024.0))

    # ========== 16. 图表真实发送路径（含 log_event 字段） ==========
    # 上一版 bug: 抽出 build_chart 后，send_chart 里的 log_event 仍引用
    # 只在 build_chart 内定义的 peak_up/peak_down -> NameError，
    # 只在真实发送路径触发（mock Telegram 不走这段），普通自测抓不到。
    print("\n--- 图表真实发送路径 ---")
    mon8 = M.Monitor.__new__(M.Monitor)
    mon8.conf = conf
    mon8.state = M.load_state(conf)
    mon8.tz = M.tz_of(conf)
    mon8.samples = {}
    mon8.exceed = {}
    mon8.last_prune = 0
    mon8.consecutive_errors = 0
    mon8.report_fail_count = 0
    mon8.chart_fail_count = 0
    photos = []

    class PhotoTG:
        def send_photo(self, path, caption, *a, **k):
            photos.append((path, caption))
        def send_message(self, text, *a, **k):
            pass
    mon8.tg = PhotoTG()
    ip8 = conf["targets"][0]
    mon8.samples[ip8] = collections.deque(
        [(time.time() - 120, 1000.0, 2000.0), (time.time(), 1500.0, 2500.0)])
    st8 = M.ip_state(mon8.state, ip8)
    st8["alert_hours"] = {
        _dt2.fromtimestamp(time.time(), mon8.tz).strftime("%Y-%m-%d %H"): 1}
    mon8.state["next_chart_ts"] = 0
    try:
        r = mon8.send_chart()
        check("图表真实发送路径无异常", r == 1, "sent=%s" % r)
        check("图表照片已投递", len(photos) == 1, "photos=%d" % len(photos))
    except Exception as e:
        check("图表真实发送路径无异常", False, "%s: %s" % (type(e).__name__, e))

    # ========== 17. 异常数据容错（故障注入） ==========
    print("\n--- 异常数据容错 ---")
    import json as _json

    # 17.1 旧版本 state.json 缺字段 -> 不能 KeyError
    _sp = M.state_path(conf)
    _json.dump({"ips": {"192.168.1.220": {"hour_key": "2026-12-24 10", "hour_up": 1.0}}},
               open(_sp, "w"))
    try:
        _m = M.Monitor.__new__(M.Monitor)
        _m.conf = conf; _m.tz = M.tz_of(conf); _m.state = M.load_state(conf)
        _m.samples = {ip: collections.deque() for ip in conf["targets"]}
        _m.exceed = {ip: collections.deque() for ip in conf["targets"]}
        _m.last_prune = 0; _m.consecutive_errors = 0
        _m.report_fail_count = 0; _m.chart_fail_count = 0
        _txt = _m.build_report()
        check("旧状态文件缺字段不崩溃", len(_txt) > 0)
        _st = M.ip_state(_m.state, conf["targets"][0])
        check("缺失字段被自动补齐",
              _st.get("hour_down") == 0.0 and _st.get("total_up") is not None,
              "hour_down=%s" % _st.get("hour_down"))
    except Exception as e:
        check("旧状态文件缺字段不崩溃", False, "%s: %s" % (type(e).__name__, e))

    # 17.2 ips 字段类型被写坏
    _json.dump({"ips": "corrupted"}, open(_sp, "w"))
    try:
        _s2 = M.load_state(conf)
        check("ips 类型异常可容错", isinstance(_s2.get("ips"), dict),
              type(_s2.get("ips")).__name__)
    except Exception as e:
        check("ips 类型异常可容错", False, "%s: %s" % (type(e).__name__, e))

    # 17.3 爱快返回异常类型字段
    _json.dump({}, open(_sp, "w"))
    _m2 = M.Monitor.__new__(M.Monitor)
    _m2.conf = conf; _m2.tz = M.tz_of(conf); _m2.state = M.load_state(conf)
    _m2.samples = {ip: collections.deque() for ip in conf["targets"]}
    _m2.exceed = {ip: collections.deque() for ip in conf["targets"]}
    _m2.last_prune = 0; _m2.consecutive_errors = 0
    _m2.report_fail_count = 0; _m2.chart_fail_count = 0

    class _BadIK:
        def terminals(self):
            return [{"ip": conf["targets"][0], "up": "abc", "down": None,
                     "total_up": "xyz", "total_down": -5, "mac": None, "name": "x",
                     "connect_num": "bad", "uptime": "", "timestamp": "bad"}]
    _m2.ik = _BadIK()
    try:
        _rows = _m2.poll_once()
        check("爱快返回异常类型不崩溃", len(_rows) > 0)
        _t2 = _m2.build_report()
        check("异常类型下报告仍可生成", len(_t2) > 0)
    except Exception as e:
        check("爱快返回异常类型不崩溃", False, "%s: %s" % (type(e).__name__, e))

    # 17.4 格式化函数对脏数据容错
    check("fmt_bytes_ik 容错", M.fmt_bytes_ik("xyz") == "0 B", M.fmt_bytes_ik("xyz"))
    check("fmt_bytes_ik 容错 None", M.fmt_bytes_ik(None) == "0 B")
    check("parse_size_value 负值归零", M.parse_size_value(-5) == 0.0)
    check("parse_size_value 负字符串归零", M.parse_size_value("-5 MB") == 0.0)
    check("_safe_float 容错", M._safe_float("abc") == 0.0)
    check("_safe_float 拒绝 inf", M._safe_float(float("inf")) == 0.0)
    check("_safe_int 容错", M._safe_int("bad") == 0)
    check("_safe_int 接受数字串", M._safe_int("42") == 42)

    # 17.5 alert_hours 不无限增长
    _st3 = M.ip_state(_m2.state, conf["targets"][0])
    _st3["alert_hours"] = {("2026-01-%02d %02d" % (i % 28 + 1, i)): 1 for i in range(50)}
    M._trim_alert_hours(_st3)
    check("alert_hours 被裁剪到上限",
          len(_st3["alert_hours"]) <= M.ALERT_HOURS_KEEP,
          "剩 %d 个" % len(_st3["alert_hours"]))

    # 17.6 内网请求不受环境代理影响
    # 说明：urllib.build_opener 收到显式 ProxyHandler 后会移除默认的
    # ProxyHandler 类，因此 handlers 里看不到它（由 UnknownHandler 顶替），
    # 这正是"不走代理"的正确表现。所以这里检查：
    #   a) handlers 里没有生效的 ProxyHandler
    #   b) 显式传 proxy 时才有 ProxyHandler
    _old_env = os.environ.get("http_proxy")
    os.environ["http_proxy"] = "http://10.9.9.9:3128"
    try:
        _hc = M.HttpClient(timeout=5, proxy="")
        _ph = [h for h in _hc.opener.handlers if type(h).__name__ == "ProxyHandler"]
        check("内网请求隔离环境代理（无生效 ProxyHandler）", not _ph,
              "%d 个" % len(_ph))
        _hc2 = M.HttpClient(timeout=5, proxy="http://1.2.3.4:8080")
        _ph2 = [h for h in _hc2.opener.handlers if type(h).__name__ == "ProxyHandler"]
        check("显式配置代理时 ProxyHandler 生效",
              bool(_ph2) and _ph2[0].proxies.get("http") == "http://1.2.3.4:8080",
              str(_ph2[0].proxies) if _ph2 else "missing")
    finally:
        if _old_env is None:
            os.environ.pop("http_proxy", None)
        else:
            os.environ["http_proxy"] = _old_env

    # ========== 18. 上行/下行独立阈值 ==========
    print("\n--- 上下行独立阈值 ---")

    def _mk_cfg(name, extra):
        f = os.path.join(tmp, name)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("[ikuai]\nhost=1.1.1.1\nusername=u\npassword=p\n"
                     "[telegram]\ntoken=1:A\nchat_id=1\n"
                     "[monitor]\ntargets=192.168.1.220=myserver\n" + extra)
        return f

    # 18.1 两个方向都设阈值
    c_thr = M.load_config(_mk_cfg("thr1.ini",
        "[alert]\nthreshold_up = 1000\nthreshold_down = 2000\nthreshold_unit = KB\n"))
    check("上行阈值独立生效",
          c_thr["threshold_up_bytes"] == 1000 * 1024, str(c_thr["threshold_up_bytes"]))
    check("下行阈值独立生效",
          c_thr["threshold_down_bytes"] == 2000 * 1024, str(c_thr["threshold_down_bytes"]))
    check("两方向均启用", c_thr["alert_any_enabled"] is True)

    # 18.2 threshold_up = 0 -> 不监控上行
    c_up0 = M.load_config(_mk_cfg("thr2.ini",
        "[alert]\nthreshold_up = 0\nthreshold_down = 2000\nthreshold_unit = KB\n"))
    check("threshold_up=0 表示不监控上行",
          c_up0["threshold_up_bytes"] == 0, str(c_up0["threshold_up_bytes"]))
    check("threshold_up=0 时下行仍生效",
          c_up0["threshold_down_bytes"] == 2000 * 1024)

    # 18.3 两个都 0 -> 告警整体关闭
    c_both0 = M.load_config(_mk_cfg("thr3.ini",
        "[alert]\nthreshold_up = 0\nthreshold_down = 0\n"))
    check("双向都为 0 时告警关闭",
          c_both0["alert_any_enabled"] is False)

    # 18.4 行为验证：只有下行超阈才触发
    mon9 = M.Monitor.__new__(M.Monitor)
    c_al = M.load_config(_mk_cfg("thr4.ini",
        "[alert]\nthreshold_up = 0\nthreshold_down = 1\nthreshold_unit = KB\n"
        "window = 60\ncount = 1\ncooldown = 0\n"))
    mon9.conf = c_al; mon9.tz = M.tz_of(c_al); mon9.state = M.load_state(c_al)
    sent9 = []
    class _TG9:
        def send_message(self, text, *a, **k):
            sent9.append(text)
    mon9.tg = _TG9()
    mon9.exceed = {"192.168.1.220": collections.deque()}
    st9 = M.ip_state(mon9.state, "192.168.1.220")
    ts9 = time.time()
    # 上行超阈（但上行不监控）-> 不应触发
    mon9._check_alert("192.168.1.220", st9, ts9, 100 * 1024 * 1024, 0)
    check("上行超阈但不监控时不告警", len(sent9) == 0, "sent=%d" % len(sent9))
    # 下行超阈 -> 应触发
    mon9._check_alert("192.168.1.220", st9, ts9 + 1, 0, 100 * 1024 * 1024)
    check("下行超阈时正常告警", len(sent9) == 1, "sent=%d" % len(sent9))
    if sent9:
        check("告警消息标明下行阈值",
              ("下行>" in sent9[0] or "下行&gt;" in sent9[0]),
              [l for l in sent9[0].split("\n") if "带宽告警：超阈" in l][:1])

    # 18.5 告警消息显示实际超阈方向
    mon10 = M.Monitor.__new__(M.Monitor)
    c_al2 = M.load_config(_mk_cfg("thr5.ini",
        "[alert]\nthreshold_up = 1\nthreshold_down = 1\nthreshold_unit = KB\n"
        "window = 60\ncount = 1\ncooldown = 0\n"))
    mon10.conf = c_al2; mon10.tz = M.tz_of(c_al2); mon10.state = M.load_state(c_al2)
    sent10 = []
    class _TG10:
        def send_message(self, text, *a, **k):
            sent10.append(text)
    mon10.tg = _TG10()
    mon10.exceed = {"192.168.1.220": collections.deque()}
    st10 = M.ip_state(mon10.state, "192.168.1.220")
    mon10._check_alert("192.168.1.220", st10, time.time(), 100 * 1024 * 1024, 200 * 1024 * 1024)
    check("双向都超阈时两个方向都列出",
          bool(sent10) and ("上行>" in sent10[0] or "上行&gt;" in sent10[0])
          and ("下行>" in sent10[0] or "下行&gt;" in sent10[0]),
          [l for l in sent10[0].split("\n") if "带宽告警：超阈" in l][:1] if sent10 else "no send")

    # ========== 19. 日志目录拓扑 ==========
    print("\n--- 日志目录拓扑 ---")
    _d = os.path.join(tmp, "topo")
    _c = M.load_config(_mk_cfg("topo.ini", ""))
    _c["data_dir"] = _d
    check("logs 根目录", M.logs_dir(_c) == os.path.join(_d, "logs"), M.logs_dir(_c))
    check("runtime 子目录",
          M.log_subdir(_c, "runtime") == os.path.join(_d, "logs", "runtime"))
    check("alert 消息目录",
          M.log_subdir(_c, "alert") == os.path.join(_d, "logs", "messages", "alert"))
    check("chart 消息目录",
          M.log_subdir(_c, "chart") == os.path.join(_d, "logs", "messages", "chart"))
    check("report 消息目录",
          M.log_subdir(_c, "report") == os.path.join(_d, "logs", "messages", "report"))
    check("图表目录", M.charts_dir(_c) == os.path.join(_d, "charts"))
    M.ensure_data_dir(_c)
    for _sub in ("logs/runtime", "logs/events", "logs/messages/alert",
                 "logs/messages/chart", "logs/messages/report", "charts"):
        check("目录已创建: %s" % _sub,
              os.path.isdir(os.path.join(_d, *_sub.split("/"))))

    # 消息日志各自独立成文件，且按天轮转
    M.setup_logging(_c)
    M.log_message(_c, "alert", "测试告警消息")
    M.log_message(_c, "chart", "测试图表消息")
    M.log_message(_c, "report", "测试报告消息")
    for _h in [h for lg in [logging.getLogger("iKuaiMonitor.msg." + k)
                            for k in ("alert", "chart", "report")]
                for h in lg.handlers]:
        _h.flush()
    for _k, _fn in (("alert", "alert.log"), ("chart", "chart.log"), ("report", "report.log")):
        _fp = os.path.join(M.log_subdir(_c, _k), _fn)
        check("消息日志独立成文件: %s" % _fn, os.path.isfile(_fp))
        if os.path.isfile(_fp):
            _txt = open(_fp, encoding="utf-8").read()
            check("%s 内容正确" % _fn, "测试" in _txt)
    # 三个文件互不混杂
    _atxt = open(os.path.join(M.log_subdir(_c, "alert"), "alert.log"), encoding="utf-8").read()
    check("消息日志互不混杂", "测试图表消息" not in _atxt)

    # ========== 19. 消息日志写入路径（作用域回归） ==========
    # 上一版 bug: 消息日志引用了只在 build_chart 内定义的 range_cn/peak_up，
    # 作用域错误导致图表发送后崩溃。必须覆盖真实 send_chart 路径。
    print("\n--- 消息日志写入路径 ---")
    _c19 = M.load_config(_mk_cfg("msg19.ini", ""))
    _c19["data_dir"] = os.path.join(tmp, "msg19")
    os.makedirs(_c19["data_dir"], exist_ok=True)
    M.setup_logging(_c19)
    _mon19 = M.Monitor.__new__(M.Monitor)
    _mon19.conf = _c19; _mon19.tz = M.tz_of(_c19)
    _mon19.state = M.load_state(_c19)
    _mon19.samples = {ip: collections.deque() for ip in _c19["targets"]}
    _mon19.exceed = {ip: collections.deque() for ip in _c19["targets"]}
    _mon19.last_prune = 0; _mon19.consecutive_errors = 0
    _mon19.report_fail_count = 0; _mon19.chart_fail_count = 0
    _sent19 = []

    class _TG19:
        def send_photo(self, path, caption, *a, **k):
            _sent19.append(("photo", caption))
        def send_message(self, text, *a, **k):
            _sent19.append(("text", text))
    _mon19.tg = _TG19()
    _ip19 = _c19["targets"][0]
    _st19 = M.ip_state(_mon19.state, _ip19)
    _prev_hour = (_dt2.fromtimestamp(time.time(), _mon19.tz)
                  .replace(minute=0, second=0, microsecond=0) - M.timedelta(hours=1))
    _st19["alert_hours"] = {_prev_hour.strftime("%Y-%m-%d %H"): 1}
    _now19 = time.time()
    _mon19.samples[_ip19] = collections.deque(
        [(_now19 - 300, 1000.0, 2000.0), (_now19, 1500.0, 2500.0)])
    _mon19.state["next_chart_ts"] = 0
    try:
        _r19 = _mon19.send_chart()
        check("图表发送路径无作用域异常", _r19 == 1, "sent=%s" % _r19)
        # 消息日志应写入 chart.log
        for _h in [h for lg in [logging.getLogger("iKuaiMonitor.msg.chart")]
                    for h in lg.handlers]:
            _h.flush()
        _cf = os.path.join(M.log_subdir(_c19, "chart"), "chart.log")
        check("图表消息日志已写入", os.path.isfile(_cf))
        if os.path.isfile(_cf):
            _ct = open(_cf, encoding="utf-8").read()
            check("图表消息日志内容完整",
                  "折线图" in _ct and "峰值" in _ct and "区间" in _ct, _ct[:80])
    except Exception as e:
        check("图表发送路径无作用域异常", False, "%s: %s" % (type(e).__name__, e))

    # 告警消息日志路径（用独立的 conf/state，避免与上面的图表测试互相影响冷却状态）
    _sent19.clear()
    _c19b = M.load_config(_mk_cfg("msg19b.ini",
        "[alert]\nthreshold_up = 1\nthreshold_down = 1\nthreshold_unit = KB\n"
        "window = 60\ncount = 3\ncooldown = 0\n"))
    _c19b["data_dir"] = os.path.join(tmp, "msg19")
    _mon19b = M.Monitor.__new__(M.Monitor)
    _mon19b.conf = _c19b; _mon19b.tz = M.tz_of(_c19b)
    _mon19b.state = M.load_state(_c19b)
    _mon19b.samples = {ip: collections.deque() for ip in _c19b["targets"]}
    _mon19b.exceed = {ip: collections.deque() for ip in _c19b["targets"]}
    _mon19b.tg = _TG19()
    _ip19b = _c19b["targets"][0]
    _st19b = M.ip_state(_mon19b.state, _ip19b)
    # 告警需窗口内超阈达到 count 次才触发，这里连续调 3 次
    _t19 = time.time()
    for _k in range(3):
        _mon19b._check_alert(_ip19b, _st19b, _t19 + _k * 0.1, 100 * 1024 * 1024, 0)
    for _h in [h for lg in [logging.getLogger("iKuaiMonitor.msg.alert")]
                for h in lg.handlers]:
        _h.flush()
    _af = os.path.join(M.log_subdir(_c19, "alert"), "alert.log")
    check("告警消息日志已写入", os.path.isfile(_af))
    if os.path.isfile(_af):
        _at = open(_af, encoding="utf-8").read()
        check("告警消息日志内容完整", "告警" in _at and "超阈" in _at, _at[:80])

    shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 56)
    passed = sum(1 for _, c, _ in CHECKS if c)
    print("回归测试结果: %d/%d 通过" % (passed, len(CHECKS)))
    print("=" * 56)
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
