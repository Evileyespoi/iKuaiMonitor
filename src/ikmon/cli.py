#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
命令行入口与模拟渲染（--simulate）。
"""

import argparse
import collections
import getpass
import json
import os
import sys
import time
from datetime import datetime

from .config import (load_config, set_process_timezone, setup_logging,
                     write_password, logs_dir, log)
from .constants import VERSION, tz_of, fmt_rate_ik
from .notifier import Notifier, _strip_html
from .ikuai import IkuaiClient
from .telegram import Telegram
from .monitor import Monitor
from .storage import ip_state, load_state


def simulate_messages(conf, out_dir=None):
    """渲染告警 / 折线图 / 日报 三种消息模板（模拟数据，不真实发送）。"""
    now = time.time()
    mon = Monitor.__new__(Monitor)
    mon.conf = conf
    mon.tz = tz_of(conf)
    mon.state = load_state(conf)
    mon.samples = {}
    mon.exceed = {}
    mon.last_prune = 0
    mon.consecutive_errors = 0
    mon.report_fail_count = 0
    mon.chart_fail_count = 0

    mock_devices = [
        {"ip": "192.168.1.220", "name": "myserver",
         "total_up": 6028382483.0, "total_down": 1098127310.0,
         "hour_up": 22439621.98, "hour_down": 36202386.35,
         "day_up": 2776616913.0, "day_down": 1142558677.0,
         "connect_num": 8, "uptime": "2026-12-17 09:03:27",
         "timestamp": int(now - 7 * 86400 - 5 * 3600 - 11 * 60),
         "device": "Proxmox"},
        {"ip": "192.168.1.240", "name": "nas",
         "total_up": 4744532123.0, "total_down": 3061942837.0,
         "hour_up": 12000000.0, "hour_down": 58000000.0,
         "day_up": 880000000.0, "day_down": 1450000000.0,
         "connect_num": 12, "uptime": "2026-11-02 18:22:41",
         "timestamp": int(now - 52 * 86400 - 4 * 3600),
         "device": "Linux"},
    ]
    for dev in mock_devices:
        st = ip_state(mon.state, dev["ip"])
        for k in ("total_up", "total_down", "hour_up", "hour_down",
                  "day_up", "day_down", "connect_num", "uptime",
                  "timestamp", "device"):
            st[k] = dev[k]
        st["alerts_hour"] = 1
        st["alerts_day"] = 27
        st["exceed_day"] = 27
        win = int(conf["chart_window"] / max(conf["poll_interval"], 1))
        poll = max(conf["poll_interval"], 1)
        local_now = datetime.fromtimestamp(now, tz_of(conf))
        hour_end = local_now.replace(minute=0, second=0, microsecond=0).timestamp()
        samples = collections.deque(maxlen=max(win + 120, 120))
        for i in range(win):
            ts = hour_end - (win - i) * poll
            up = 27000 + (400000 if 40 < i < 55 else 0) + (i * 50)
            dn = 60000 + (1900000 if 40 < i < 55 else 0) + (i * 80)
            samples.append((ts, up, dn))
        mon.samples[dev["ip"]] = samples
        mon.exceed[dev["ip"]] = collections.deque(
            [now - 30, now - 20, now - 10], maxlen=60)

    print("=" * 64)
    print("iKuaiMonitor 消息模板模拟预览")
    print("（模拟数据，不会真实发送到 Telegram）")
    print("=" * 64)
    print("监控设备: %s" % ", ".join(
        "%s(%s)" % (conf["names"].get(ip, ip), ip) for ip in conf["targets"]))
    print()

    print("-" * 64)
    print("【第一种】带宽告警")
    print("-" * 64)
    for dev in mock_devices:
        if dev["ip"] not in conf["targets"]:
            continue
        st = ip_state(mon.state, dev["ip"])
        text = mon.build_alert(dev["ip"], st, now, 1892700.0, 27430.0, 3)
        print(_strip_html(text))
        print()

    print("-" * 64)
    print("【第二种】流量折线图")
    print("-" * 64)
    for dev in mock_devices:
        if dev["ip"] not in conf["targets"]:
            continue
        data = list(mon.samples[dev["ip"]])
        if len(data) < 2:
            continue
        caption, png, _st = mon.build_chart(dev["ip"], data)
        print(_strip_html(caption))
        if out_dir:
            try:
                os.makedirs(out_dir, exist_ok=True)
                fp = os.path.join(out_dir, "sim_chart_%s.png" % dev["ip"].replace(".", "_"))
                with open(fp, "wb") as fh:
                    fh.write(png)
                print("  [折线图已保存: %s]" % fp)
            except OSError as exc:
                print("  [折线图保存失败: %s]" % exc)
        print()

    print("-" * 64)
    print("【第三种】流量监控报告")
    print("-" * 64)
    print(_strip_html(mon.build_report()))
    print()

    print("=" * 64)
    print("模拟预览结束（未发送任何 Telegram 消息）")
    print("=" * 64)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="iKuaiMonitor - 爱快终端流量监控 + Telegram 通知")
    ap.add_argument("--config", default=None, help="配置文件路径")
    ap.add_argument("--once", action="store_true", help="跑一轮采样后退出")
    ap.add_argument("--probe", action="store_true", help="打印爱快原始响应后退出")
    ap.add_argument("--test-telegram", action="store_true", help="发送测试消息后退出")
    ap.add_argument("--alert-now", action="store_true",
                    help="立即发送一条测试告警（用当前数据，不影响计数与冷却）")
    ap.add_argument("--chart-now", action="store_true", help="立即画图并发送")
    ap.add_argument("--report-now", action="store_true", help="立即发送报告")
    ap.add_argument("--logs", action="store_true", help="列出日志文件后退出")
    ap.add_argument("--set-password", action="store_true",
                    help="加密保存爱快密码到配置文件（交互式输入）")
    ap.add_argument("--simulate", action="store_true",
                    help="模拟预览三种消息模板（假数据，不发送 Telegram）")
    ap.add_argument("--simulate-out", default=None, metavar="DIR",
                    help="配合 --simulate 使用：把模拟折线图 PNG 保存到指定目录")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    from .config import DEFAULT_CONFIG
    config_path = args.config or os.environ.get("IKUAI_CONFIG") or DEFAULT_CONFIG

    conf = load_config(config_path, allow_missing_password=args.set_password)
    set_process_timezone(conf["tz_offset"])
    setup_logging(conf, args.verbose)

    if args.set_password:
        print("=" * 56)
        print("设置爱快登录密码")
        print("=" * 56)
        print("密码将写入 %s 的 [ikuai] password" % conf["_config_path"])
        print("（交互式输入，不会出现在 shell 历史里）")
        print()
        try:
            pwd = getpass.getpass("请输入爱快密码: ")
        except (EOFError, KeyboardInterrupt):
            print("\n已取消")
            return 1
        if not pwd:
            print("密码为空，已取消")
            return 1
        try:
            written = write_password(conf, pwd)
        except (OSError, ValueError) as exc:
            print("失败: %s" % exc)
            return 1
        print()
        print("✅ 已写入 %s" % written)
        print("   配置文件权限已设为 600（仅 root 可读）")
        return 0

    if args.probe:
        ik = IkuaiClient(conf)
        ik.login()
        term = ik.terminals()
        print(json.dumps(term, ensure_ascii=False, indent=2))
        print("\n解析到 %d 个终端，监控目标 %s" % (len(term), ", ".join(conf["targets"])), file=sys.stderr)
        for ip in conf["targets"]:
            hit = [t for t in term if t["ip"] == ip]
            if hit:
                t = hit[0]
                print("  %s -> up=%.0f B/s down=%.0f B/s (爱快累计: up=%.0f down=%.0f)"
                      % (ip, t["up"], t["down"], t["total_up"], t["total_down"]), file=sys.stderr)
            else:
                print("  %s -> 未在爱快终端列表中出现（可能离线或无流量）" % ip, file=sys.stderr)
        return 0

    if args.logs:
        root = logs_dir(conf)
        if not os.path.isdir(root):
            print("日志目录不存在: %s" % root)
            return 1
        print("日志目录: %s\n" % root)
        rows = []
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                if not (".log" in name):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    stt = os.stat(path)
                except OSError:
                    continue
                rel = os.path.relpath(path, root).replace("\\", "/")
                rows.append((rel, stt.st_size, stt.st_mtime))
        rows.sort()
        print("%-46s %10s  %s" % ("文件", "大小", "修改时间"))
        print("-" * 76)
        for rel, size, mtime in rows:
            print("%-46s %10s  %s" % (
                rel, "%.1f KB" % (size / 1024.0),
                datetime.fromtimestamp(mtime, tz_of(conf)).strftime("%Y-%m-%d %H:%M")))
        print("\n保留天数: %d 天 | 总大小上限: %.0f MB" % (
            conf["log_retention_days"], conf["log_max_total_mb"]))
        print("查看运行日志: tail -f %s" % os.path.join(root, "runtime", "iKuaiMonitor.log"))
        print("查看事件日志: tail -f %s" % os.path.join(root, "events", "events.log"))
        return 0

    if args.simulate:
        return simulate_messages(conf, args.simulate_out)

    if args.test_telegram:
        tg = Telegram(conf)
        notifier = Notifier(conf, telegram=tg)
        results = notifier.send_message(
            "<b>✅ ikmon 测试成功</b>\n版本 %s\n时间 %s"
            % (VERSION, datetime.now(tz_of(conf)).strftime("%Y-%m-%d %H:%M:%S")))
        enabled = notifier.enabled_channels()
        print("Telegram 测试消息已发送")
        if enabled:
            print("已启用其它通知通道: %s" % ", ".join(enabled))
        print("各通道结果: %s" % json.dumps(results, ensure_ascii=False))
        return 0

    mon = Monitor(conf)

    if args.alert_now:
        n = mon.send_alert_now()
        print("测试告警已发送: %d 条" % n)
        return 0
    if args.chart_now:
        mon.send_chart(force=True)
        return 0
    if args.report_now:
        mon.send_report(force=True)
        return 0
    if args.once:
        rows = mon.poll_once()
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    try:
        mon.run()
    except KeyboardInterrupt:
        log.info("收到中断，退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
