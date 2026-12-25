#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
iKuaiMonitor 端到端自测：用模拟爱快 API + 模拟 Telegram API 验证全链路。
不依赖真实路由器，不需要网络。  运行： python3 selftest.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))
import iKuaiMonitor   # noqa: E402

PORT_IK = 18099
PORT_TG = 18098
STATE = {"logged_in": False, "calls": [], "messages": [], "photos": [], "captions": [],
         "burst": False,
         # 模拟爱快累计计数器（单调递增）
         "tot_up": 123456789.0, "tot_down": 987654321.0,
         "last_call": time.time()}


class MockIK(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/Action/login":
            STATE["logged_in"] = True
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "sess_key=MOCKSESS123; Path=/")
            self.end_headers()
            self.wfile.write(json.dumps({"Result": 10000, "ErrMsg": "Success"}).encode())
            return
        if self.path == "/Action/call":
            if not STATE["logged_in"]:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"Result": 10014, "ErrMsg": "no login"}).encode())
                return
            fn = body.get("func_name") or body.get("funcname")
            STATE["calls"].append(fn)
            if fn == "monitor_lanip":
                up = 2000000 if STATE["burst"] else 100000
                down = 3000000 if STATE["burst"] else 500000
                # 计数器按速率累加，模拟真实爱快：计数器是单调递增的累计值，
                # 累计流量由其差分得出（实测爱快 rate 字段与计数器口径一致）。
                dt = time.time() - STATE["last_call"]
                STATE["last_call"] = time.time()
                STATE["tot_up"] += int(up * dt)
                STATE["tot_down"] += int(down * dt)
                data = {"Result": 30000, "ErrMsg": "Success", "Data": {
                    "total": 2, "data": [
                        {"ip_addr": "192.168.1.220", "mac": "00:11:22:33:44:01",
                         "termname": "myserver", "client_type": "Linux",
                         "upload": up, "download": down,
                         "total_up": STATE["tot_up"], "total_down": STATE["tot_down"],
                         "connect_num": 3},
                        {"ip_addr": "192.168.1.99", "mac": "00:11:22:33:44:02",
                         "termname": "other", "upload": 1, "download": 2,
                         "total_up": 0, "total_down": 0, "connect_num": 0},
                    ]}}
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())
                return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"Result": 30000, "ErrMsg": "Success", "Data": {}}).encode())


class MockTG(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) or b""
        ctype = self.headers.get("Content-Type", "")
        if "multipart" in ctype:
            boundary = ctype.split("boundary=")[-1].encode()
            parts = raw.split(b"--" + boundary)
            text_parts = []
            for p in parts:
                if b"filename=" in p:
                    STATE["photos"].append(len(p))
                elif b'name="caption"' in p:
                    body = p.split(b"\r\n\r\n", 1)[-1].replace(b"\r\n--", b"")
                    STATE["captions"].append(body.decode("utf-8", "replace"))
                elif b'name="text"' in p:
                    body = p.split(b"\r\n\r\n", 1)[-1].replace(b"\r\n--", b"")
                    text_parts.append(body.decode("utf-8", "replace"))
            if text_parts:
                STATE["messages"].append(text_parts[0])
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "result": {"message_id": len(STATE["messages"])}}).encode())
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True}).encode())


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()


def write_config(path, tmp, extra=""):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("""
[ikuai]
host = 127.0.0.1
port = %d
username = admin
password = testpass

[telegram]
token = 123:FAKE
chat_id = 999
proxy =

[display]
show_ip = false
show_date = true

[monitor]
poll_interval = 0.2
targets = 192.168.1.220=myserver,192.168.1.99=nas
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
""" % (PORT_IK, tmp, extra))


def main():
    ik_srv = HTTPServer(("127.0.0.1", PORT_IK), MockIK)
    tg_srv = HTTPServer(("127.0.0.1", PORT_TG), MockTG)
    start(ik_srv)
    start(tg_srv)
    time.sleep(0.3)

    tmp = tempfile.mkdtemp(prefix="ikmon_test_")
    cfg_path = os.path.join(tmp, "config.ini")
    write_config(cfg_path, tmp)

    ok = True
    checks = []

    def check(name, cond, extra=""):
        nonlocal ok
        checks.append((name, bool(cond), extra))
        if not cond:
            ok = False
        print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))

    orig_api = iKuaiMonitor.Telegram.API
    iKuaiMonitor.Telegram.API = "http://127.0.0.1:%d" % PORT_TG
    try:
        conf = iKuaiMonitor.load_config(cfg_path)
        iKuaiMonitor.set_process_timezone(conf["tz_offset"])
        iKuaiMonitor.setup_logging(conf)

        # ---------- 配置解析 ----------
        check("配置解析: 2 个监控目标", len(conf["targets"]) == 2, str(conf["targets"]))
        check("配置解析: 别名映射", conf["names"].get("192.168.1.99") == "nas")
        check("配置解析: 已移除 local 数据源", conf.get("sources") is None)
        check("配置解析: 已移除 local_iface", "local_iface" not in conf)
        check("显示名默认不显示 IP", conf["show_ip"] is False)
        check("阈值换算 1500KB/s = 1536000 B/s", conf["threshold_bytes"] == 1500 * 1024,
              str(conf["threshold_bytes"]))

        # ---------- 显示名逻辑 ----------
        check("display_name 只返回别名", iKuaiMonitor.display_name(conf, "192.168.1.220") == "myserver",
              iKuaiMonitor.display_name(conf, "192.168.1.220"))
        check("display_name 无别名时回退 IP",
              iKuaiMonitor.display_name(conf, "1.2.3.4") == "1.2.3.4")
        conf_show = dict(conf)
        conf_show["show_ip"] = True
        check("show_ip=true 显示 名称+IP",
              iKuaiMonitor.display_name(conf_show, "192.168.1.220") == "myserver (192.168.1.220)",
              iKuaiMonitor.display_name(conf_show, "192.168.1.220"))

        # ---------- 爱快客户端 ----------
        mon = iKuaiMonitor.Monitor(conf)
        mon.ik.login()
        check("爱快登录取得 sess_key", mon.ik._sess == "MOCKSESS123", mon.ik._sess)

        term = mon.ik.terminals()
        check("终端列表解析出 2 条", len(term) == 2, str(len(term)))
        t0 = [t for t in term if t["ip"] == "192.168.1.220"][0]
        check("速率字段单位为字节/秒", t0["up"] == 100000 and t0["down"] == 500000,
              "up=%s down=%s" % (t0["up"], t0["down"]))
        check("累计流量字段解析为字节",
              t0["total_up"] >= 123456789 and t0["total_down"] >= 987654321,
              "up=%s down=%s" % (t0["total_up"], t0["total_down"]))
        check("非监控 IP 也在结果里(供多IP监控)", any(t["ip"] == "192.168.1.99" for t in term))

        # ---------- 采样与积分 ----------
        for _ in range(5):
            mon.poll_once()
        check("低速时不告警", len(STATE["messages"]) == 0, "messages=%d" % len(STATE["messages"]))

        st = iKuaiMonitor.ip_state(mon.state, "192.168.1.220")
        # 累计流量按爱快计数器差分计算（权威口径），不再是速率积分
        check("低速时小时累计>0(计数器差分生效)", st["hour_up"] > 0,
              "hour_up=%.0f" % st["hour_up"])
        check("小时累计=当日累计(同一时段)", abs(st["hour_up"] - st["day_up"]) < 1,
              "hour=%.0f day=%.0f" % (st["hour_up"], st["day_up"]))
        # 设备累计(total_*) 取爱快计数器原值，与爱快端显示一致；
        # 分段累计(hour_/day_) 走差分。
        check("设备累计=爱快计数器原值",
              abs(st["total_up"] - STATE["tot_up"]) < 1,
              "total_up=%.0f 爱快=%.0f" % (st["total_up"], STATE["tot_up"]))
        check("分段累计与设备累计口径不同(差分 vs 原值)",
              st["day_up"] < st["total_up"],
              "day=%.0f total=%.0f" % (st["day_up"], st["total_up"]))
        check("速率取自爱快", st["last_up"] == 100000, str(st["last_up"]))
        check("已移除 source 字段", "source" not in st)

        # ---------- 告警 ----------
        STATE["burst"] = True
        for _ in range(3):
            mon.poll_once()
        check("60秒内3次超阈触发告警", len(STATE["messages"]) == 1, "messages=%d" % len(STATE["messages"]))
        if STATE["messages"]:
            msg = STATE["messages"][0]
            check("告警含 设备名", "myserver" in msg)
            check("告警【不泄露IP地址】", "192.168.1.220" not in msg, "告警中出现了 IP")
            check("告警含阈值行", "带宽告警：超阈(" in msg),
            check("告警含设备图标", "🖥️" in msg)
            check("告警含上行速率行", "上行速率" in msg)
            check("告警含下行速率行", "下行速率" in msg)
            check("告警速率含双单位", "KB/s" in msg and "Mbps" in msg)
            check("告警含时间(精确到秒)", "🕒 " in msg and "秒" in msg)
            check("告警含本小时告警次数", "本小时告警:" in msg)
            check("告警含当天累计", "当天累计" in msg)
            check("告警含累计上下行", "累计上下行:" in msg)
            check("告警不含旧图标 ⏫⏬", "⏫" not in msg and "⏬" not in msg)

        for _ in range(5):
            mon.poll_once()
        check("冷却期内不重复告警", len(STATE["messages"]) == 1, "messages=%d" % len(STATE["messages"]))
        check("超阈计数继续累加",
              iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["exceed_hour"] >= 8,
              "exceed=%d" % iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["exceed_hour"])
        check("全天超阈计数独立累加",
              iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["exceed_day"] >= 8,
              "exceed_day=%d" % iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["exceed_day"])
        # 计数口径：本小时告警 / 当天累计 = 实际发送的告警消息数（而非超阈采样点）
        check("本小时告警=发送消息数",
              iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["alerts_hour"] == 1,
              "alerts_hour=%d" % iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["alerts_hour"])
        check("当天累计=发送消息数",
              iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["alerts_day"] == 1,
              "alerts_day=%d" % iKuaiMonitor.ip_state(mon.state, "192.168.1.220")["alerts_day"])

        # ---------- 报告 ----------
        ok_report = mon.send_report(force=True)
        check("报告发送成功", ok_report)
        check("报告条数=2", len(STATE["messages"]) == 2, "messages=%d" % len(STATE["messages"]))
        if len(STATE["messages"]) > 1:
            rep = STATE["messages"][1]
            check("报告含 时间行(精确到秒)", "🕒 " in rep and "秒" in rep)
            check("报告含 设备图标行", "🖥️" in rep)
            check("报告含 设备状态行", "📹当前设备状态:" in rep)
            check("报告含 上行速率行", "上行速率：" in rep)
            check("报告含 下行速率行", "下行速率：" in rep)
            check("报告含 告警阈值行", "带宽告警：超阈(" in rep)
            check("报告含 本小时告警次数", "本小时告警:" in rep)
            check("报告含 当天累计次数", "当天累计" in rep)
            check("报告含 本小时实时速率累计", "本小时实时速率累计:" in rep)
            check("报告含 设备累计上下行", "设备累计上下行:" in rep)
            check("报告含 合计段", "🖥️" in rep and "合计（全部监控设备）" in rep)
            check("报告含 当日设备告警累计", "当日设备告警累计：" in rep)
            check("报告不含旧图标 ⏫⏬", "⏫" not in rep and "⏬" not in rep)
            check("报告无多余 emoji 前缀", "🛠️" not in rep and "🎯" not in rep)
            check("报告含 IP 行(爱快模板同款)", "IP：192.168.1.220" in rep)
            check("报告含两个设备名", "myserver" in rep and "nas" in rep)
            check("报告含 IP 行(爱快模板同款)",
                  "IP：192.168.1.220" in rep and "IP：192.168.1.99" in rep)
            check("报告含合计段", "合计" in rep)
            check("报告含中文日期时间", "2026年" in rep and "月" in rep and "日" in rep)
            check("报告含 当前连接数", "当前连接数：" in rep)
            check("报告含 累计上行", "累计上行：" in rep)
            check("报告含 累计下行", "累计下行：" in rep)
            check("报告含 在线时长", "在线时长：" in rep)
            check("报告速率双单位(KB/s + Mbps)",
                  "KB/s" in rep and "Mbps" in rep)
            check("报告累计值与爱快端同口径",
                  "累计上行：" in rep and "设备上下行总累计:" in rep)

        # ---------- 图表 ----------
        # 新语义: 折线图仅在该小时发生过带宽告警时才发送。
        # 前面已在模拟告警阶段触发过告警, 这里补上该小时的告警标记。
        for ip in conf["targets"]:
            _st = iKuaiMonitor.ip_state(mon.state, ip)
            _st.setdefault("alert_hours", {})[
                iKuaiMonitor.datetime.fromtimestamp(time.time(),
                    iKuaiMonitor.tz_of(conf)).strftime("%Y-%m-%d %H")] = 1
        sent = mon.send_chart(force=True)
        check("图表发送成功", sent == 2, "sent=%d" % (sent or 0))
        check("收到 PNG 照片", len(STATE["photos"]) == 2, "photos=%d" % len(STATE["photos"]))
        if len(STATE["captions"]) >= 1:
            cap = STATE["captions"][0]
            check("图注含中文时间范围", "月" in cap and "日" in cap and "~" in cap, cap[:160])
            check("图注含设备图标", "🖥️" in cap, cap[:160])
            check("图注含峰值行", "峰值" in cap, cap[:200])
        png_path = os.path.join(conf["data_dir"], "charts", "chart_192_168_1_220.png")
        check("PNG 文件落盘", os.path.exists(png_path))
        if os.path.exists(png_path):
            with open(png_path, "rb") as fh:
                head = fh.read(8)
            check("PNG 魔数正确", head == b"\x89PNG\r\n\x1a\n")

        # ---------- 存储 ----------
        csv_path = iKuaiMonitor.samples_path(conf)
        check("CSV 采样文件生成", os.path.exists(csv_path))
        if os.path.exists(csv_path):
            with open(csv_path, encoding="utf-8") as fh:
                lines = fh.read().strip().split("\n")
            check("CSV 表头正确", lines[0].split(",")[:3] == ["ts", "ip", "up"], lines[0])
            check("CSV 行数合理(>=12)", len(lines) >= 12, "rows=%d" % (len(lines) - 1))
        check("状态文件生成", os.path.exists(iKuaiMonitor.state_path(conf)))

        # ---------- 会话失效自动重连 ----------
        STATE["logged_in"] = False
        mon.ik._sess = None
        mon.poll_once()
        check("会话失效后能自动重新登录", STATE["logged_in"] is True)

        # ---------- 工具函数 ----------
        check("解析 '5.94 KB/s' 字符串", iKuaiMonitor.parse_rate_value("5.94 KB/s") == 5.94 * 1024)
        check("解析 '486 B/s' 字符串", iKuaiMonitor.parse_rate_value("486 B/s") == 486)
        check("解析 '238.05 MB' 累计",
              abs(iKuaiMonitor.parse_size_value("238.05 MB") - 238.05 * 1024 ** 2) < 1)
        check("解析 0 不被当作缺失", iKuaiMonitor.pick({"upload": 0}, ("upload", "up")) == 0)
        check("fmt_bytes 正确", iKuaiMonitor.fmt_bytes(1536) == "1.50 KB", iKuaiMonitor.fmt_bytes(1536))
        check("fmt_rate 双单位",
              "KB/s" in iKuaiMonitor.fmt_rate(1024 * 1024) and "Mbps" in iKuaiMonitor.fmt_rate(1024 * 1024))

        # ---------- 中文时间/地区格式化 ----------
        from datetime import datetime as _dt
        d = _dt(2026, 12, 24, 9, 30, 0)
        check("fmt_date_cn", iKuaiMonitor.fmt_date_cn(d) == "2026年12月24日", iKuaiMonitor.fmt_date_cn(d))
        check("fmt_md_cn", iKuaiMonitor.fmt_md_cn(d) == "12月24日", iKuaiMonitor.fmt_md_cn(d))
        check("fmt_time_cn 含分", iKuaiMonitor.fmt_time_cn(d) == "9点30分", iKuaiMonitor.fmt_time_cn(d))
        check("fmt_time_cn 整点", iKuaiMonitor.fmt_time_cn(_dt(2026, 12, 24, 9, 0)) == "9点",
              iKuaiMonitor.fmt_time_cn(_dt(2026, 12, 24, 9, 0)))
        check("fmt_datetime_cn", iKuaiMonitor.fmt_datetime_cn(d) == "2026年12月24日 9点30分",
              iKuaiMonitor.fmt_datetime_cn(d))
        check("fmt_datetime_cn 带秒", iKuaiMonitor.fmt_datetime_cn(d, True) == "2026年12月24日 9点30分00秒",
              iKuaiMonitor.fmt_datetime_cn(d, True))
        check("fmt_threshold KB", iKuaiMonitor.fmt_threshold(1500 * 1024, "KB") == "1500KB/s",
              iKuaiMonitor.fmt_threshold(1500 * 1024, "KB"))
        check("fmt_threshold MB", iKuaiMonitor.fmt_threshold(1536 * 1024, "MB") == "1.5MB/s",
              iKuaiMonitor.fmt_threshold(1536 * 1024, "MB"))
        check("fmt_threshold kbit", iKuaiMonitor.fmt_threshold(1500 * 1000 / 8, "KBIT") == "1500kbit/s",
              iKuaiMonitor.fmt_threshold(1500 * 1000 / 8, "KBIT"))

        # ---------- 图表速率单位统一 KB ----------
        check("fmt_rate_short 统一 KB(大值不转M)", iKuaiMonitor.fmt_rate_short(10 * 1024 * 1024) == "10240K",
              iKuaiMonitor.fmt_rate_short(10 * 1024 * 1024))
        check("fmt_rate_short 小值", iKuaiMonitor.fmt_rate_short(1536) == "1.5K", iKuaiMonitor.fmt_rate_short(1536))
        check("fmt_rate_short 百级", iKuaiMonitor.fmt_rate_short(500 * 1024) == "500K",
              iKuaiMonitor.fmt_rate_short(500 * 1024))

        # ---------- 日志模块 ----------
        check("日志保留天数=7", conf["log_retention_days"] == 7, str(conf["log_retention_days"]))
        check("采样保留=168小时(7天)", conf["retention_hours"] == 168, str(conf["retention_hours"]))

        log_path = os.path.join(conf["data_dir"], "logs", "runtime", "iKuaiMonitor.log")
        ev_path = os.path.join(conf["data_dir"], "logs", "events", "events.log")
        check("运行日志文件生成", os.path.exists(log_path))
        check("事件日志文件生成", os.path.exists(ev_path))

        from logging.handlers import TimedRotatingFileHandler
        import logging as _lg
        fh_handlers = [h for h in iKuaiMonitor.log.handlers
                       if isinstance(h, TimedRotatingFileHandler)]
        check("运行日志使用按天轮转 handler", len(fh_handlers) == 1)
        if fh_handlers:
            h = fh_handlers[0]
            check("轮转间隔=1天(午夜)",
                  h.when.upper() == "MIDNIGHT" and h.interval == 86400,
                  "%s/%s" % (h.when, h.interval))
            check("备份保留 7 份", h.backupCount == 7, str(h.backupCount))

        ev_logger = _lg.getLogger("iKuaiMonitor.events")
        ev_handlers = [h for h in ev_logger.handlers
                       if isinstance(h, TimedRotatingFileHandler)]
        check("事件日志使用按天轮转 handler", len(ev_handlers) == 1)
        if ev_handlers:
            check("事件日志备份保留 7 份", ev_handlers[0].backupCount == 7,
                  str(ev_handlers[0].backupCount))

        iKuaiMonitor.log_event(conf, "selftest_marker", ip="192.168.1.220", value=42)
        for h in ev_logger.handlers:
            h.flush()
        found_event = None
        if os.path.exists(ev_path):
            with open(ev_path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if obj.get("event") == "selftest_marker":
                        found_event = obj
        check("事件日志写入 JSON 结构", found_event is not None)
        if found_event:
            check("事件含 event/ts/time 字段",
                  all(k in found_event for k in ("event", "ts", "time")))
            check("事件含自定义字段",
                  found_event.get("ip") == "192.168.1.220" and found_event.get("value") == 42)

        old = os.path.join(conf["data_dir"], "logs", "runtime", "iKuaiMonitor.log.2020-01-01")
        with open(old, "w", encoding="utf-8") as fh:
            fh.write("old\n")
        os.utime(old, (time.time() - 30 * 86400, time.time() - 30 * 86400))
        iKuaiMonitor.prune_old_logs(conf)
        check("30天前的日志被清理", not os.path.exists(old))
        check("当前日志未被误删", os.path.exists(log_path))

        has_tzset = hasattr(time, "tzset")
        iKuaiMonitor.set_process_timezone(8)
        if has_tzset:
            check("进程时区设为 UTC+8", time.strftime("%z") == "+0800", time.strftime("%z"))
            iKuaiMonitor.set_process_timezone(0)
            check("进程时区可切回 UTC+0", time.strftime("%z") == "+0000", time.strftime("%z"))
        else:
            check("TZ 环境变量设为 UTC-8(等价UTC+8)",
                  os.environ.get("TZ") == "UTC-8", os.environ.get("TZ"))
        iKuaiMonitor.set_process_timezone(8)

        png2 = iKuaiMonitor.render_chart([(time.time() - 60, 1000, 2000)], "T", "S", 1536000,
                                   400, 300, tz_offset=0)
        check("render_chart 支持自定义时区", png2[:8] == b"\x89PNG\r\n\x1a\n")

        # ---------- 密码写入（明文，交互式） ----------
        enc_cfg = os.path.join(tmp, "enc.ini")
        write_config(enc_cfg, tmp)
        econf = iKuaiMonitor.load_config(enc_cfg)
        iKuaiMonitor.write_password(econf, "newpass123")
        with open(enc_cfg, encoding="utf-8") as fh:
            content = fh.read()
        check("配置文件已写入 password", "password = newpass123" in content)
        check("密码行唯一", content.count("password = ") == 1, str(content.count("password = ")))
        re_conf = iKuaiMonitor.load_config(enc_cfg)
        check("重新加载能读到密码", re_conf["ik_pass"] == "newpass123", re_conf["ik_pass_source"])
        check("密码来源标记为配置文件", "配置文件" in re_conf["ik_pass_source"])

        # 环境变量优先级
        os.environ["IKUAI_PASSWORD"] = "envpass"
        try:
            ec = iKuaiMonitor.load_config(enc_cfg)
            check("环境变量密码覆盖配置文件", ec["ik_pass"] == "envpass", ec["ik_pass_source"])
        finally:
            del os.environ["IKUAI_PASSWORD"]

        # 缺密码时应报错
        nopwd = os.path.join(tmp, "nopwd.ini")
        with open(nopwd, "w", encoding="utf-8") as fh:
            fh.write("[ikuai]\nhost = 1.1.1.1\nusername = u\n\n[telegram]\ntoken = t\nchat_id = 1\n\n"
                     "[monitor]\ntargets = 1.2.3.4=x\n")
        try:
            iKuaiMonitor.load_config(nopwd)
            check("缺密码应报错", False)
        except SystemExit:
            check("缺密码应报错", True)

    finally:
        iKuaiMonitor.Telegram.API = orig_api
        ik_srv.shutdown()
        tg_srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 56)
    passed = sum(1 for _, c, _ in checks if c)
    print("结果: %d/%d 通过" % (passed, len(checks)))
    print("=" * 56)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
