#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
状态存储（JSON）+ 采样存储（CSV）。
"""

import csv
import json
import logging
import os
import time

from .config import ensure_data_dir, _STATE_LAST_WRITE, _STATE_DIRTY
from .constants import ALERT_HOURS_KEEP, STATE_WRITE_INTERVAL

log = logging.getLogger("iKuaiMonitor")


def state_path(conf):
    return os.path.join(conf["data_dir"], "state.json")


def samples_path(conf):
    return os.path.join(conf["data_dir"], "samples.csv")


# 单个 IP 的状态字段默认值。
IP_STATE_DEFAULTS = {
    "hour_key": "", "day_key": "",
    "hour_up": 0.0, "hour_down": 0.0,
    "day_up": 0.0, "day_down": 0.0,
    "total_up": 0.0, "total_down": 0.0,
    "alerts_hour": 0, "alerts_day": 0,
    "exceed_hour": 0, "exceed_day": 0,
    "last_up": 0.0, "last_down": 0.0,
    "last_ts": 0.0, "last_alert_ts": 0.0,
    "ik_total_up": 0.0, "ik_total_down": 0.0,
    # 上一轮爱快计数器值：分段累计按计数器差分计算
    "prev_ik_up": None, "prev_ik_down": None,
    # 该小时发生过告警的记录：{"2026-12-24 14": 3, ...}
    "alert_hours": {},
    # 爱快端同款字段：当前连接数 / 在线起始 / 设备类型
    "connect_num": 0,
    "uptime": "",
    "timestamp": 0,
    "device": "",
}


def load_state(conf):
    """读取状态文件，并清洗历史版本遗留的废弃字段。"""
    p = state_path(conf)
    state = {"ips": {}, "next_chart_ts": 0, "next_report_ts": 0}
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                state.update(loaded)
        except (OSError, ValueError) as exc:
            log.warning("状态文件损坏，重建: %s", exc)
    if not isinstance(state.get("ips"), dict):
        state["ips"] = {}
    for st in state["ips"].values():
        if isinstance(st, dict):
            st.pop("source", None)
            for k in ("exceed_day", "alerts_hour", "alerts_day", "exceed_hour"):
                if st.get(k) is None:
                    st[k] = 0
            # 当天累计告警次数(alerts_day)在历史版本(v1.6.0及以前)未记录，
            # 而 alert_hours 字典完整保留了各小时的告警次数。启动时按当天
            # 各小时求和回填，避免字段升级后当天累计丢失历史告警次数。
            _backfill_alerts_day(st)
    for ip in list(state["ips"].keys()):
        ip_state(state, ip)
    return state


def _backfill_alerts_day(st):
    """按 alert_hours 中「当天」各小时告警次数之和，校正 alerts_day。

    alerts_day 是 v1.7.0 才新增的字段；此前版本仅记录 alert_hours（小时字典）。
    这里取当天（本地时区）所有小时键的告警次数求和，与当前 alerts_day 取较大值，
    避免历史告警次数在字段升级/重启后丢失。
    """
    hours = st.get("alert_hours")
    if not isinstance(hours, dict) or not hours:
        return
    today = time.strftime("%Y-%m-%d")
    day_total = sum(v for k, v in hours.items()
                    if isinstance(k, str) and k.startswith(today))
    cur = st.get("alerts_day") or 0
    if day_total > cur:
        st["alerts_day"] = day_total


def save_state(conf, state, force=False):
    """原子写入状态文件。

    默认按时间节流（每 30 秒最多写一次），避免每 5 秒轮询都重写一遍。
    关键节点（告警、报告、图表）用 force=True 立即落盘。
    """
    if not ensure_data_dir(conf):
        return
    now = time.time()
    if not force and now - _STATE_LAST_WRITE[0] < STATE_WRITE_INTERVAL:
        _STATE_DIRTY[0] = True
        return
    p = state_path(conf)
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
        _STATE_LAST_WRITE[0] = now
        _STATE_DIRTY[0] = False
    except OSError as exc:
        log.error("保存状态失败: %s", exc)


def flush_state(conf, state):
    """强制落盘（用于退出前或关键事件后）。"""
    _STATE_LAST_WRITE[0] = 0
    save_state(conf, state, force=True)


def ip_state(state, ip):
    """取某 IP 的状态字典，并补齐缺失字段。"""
    ips = state.get("ips")
    if not isinstance(ips, dict):
        ips = {}
        state["ips"] = ips
    st = ips.get(ip)
    if not isinstance(st, dict):
        st = {}
        ips[ip] = st
    for key, default in IP_STATE_DEFAULTS.items():
        if key not in st or st[key] is None:
            st[key] = default
    return st


def _trim_alert_hours(st, keep=None):
    """裁剪 alert_hours，只保留最近 keep 个小时键。"""
    if keep is None:
        keep = ALERT_HOURS_KEEP
    hours = st.get("alert_hours")
    if not isinstance(hours, dict) or len(hours) <= keep:
        return
    for k in sorted(hours)[:-keep]:
        hours.pop(k, None)


def append_samples(conf, rows):
    if not ensure_data_dir(conf):
        return
    p = samples_path(conf)
    new_file = not os.path.exists(p)
    try:
        with open(p, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new_file:
                w.writerow(["ts", "ip", "up", "down", "ik_total_up", "ik_total_down"])
            for r in rows:
                w.writerow([r["ts"], r["ip"], r["up"], r["down"],
                            r["ik_total_up"], r["ik_total_down"]])
    except OSError as exc:
        log.error("写入采样文件失败: %s", exc)


def load_recent_samples(conf, window_sec):
    """启动时把最近窗口的采样读回内存，供画图用。

    只读文件尾部：采样按时间递增追加，窗口内的数据一定在文件末尾。
    """
    p = samples_path(conf)
    out = {}
    if not os.path.exists(p):
        return out
    cutoff = time.time() - window_sec
    try:
        size = os.path.getsize(p)
        poll = max(conf.get("poll_interval", 5), 1)
        est_rows = int(window_sec / poll * len(conf["targets"])) * 3 + 1000
        tail_bytes = min(size, est_rows * 64)
        with open(p, "rb") as fh:
            if tail_bytes < size:
                fh.seek(size - tail_bytes)
                fh.readline()
            chunk = fh.read().decode("utf-8", "replace")
        lines = chunk.splitlines()
        if tail_bytes >= size:
            lines = lines[1:]   # 跳过表头
        for row in csv.reader(lines):
            if len(row) < 3:
                continue
            try:
                ts = float(row[0])
                up = float(row[2] or 0)
                dn = float(row[3] or 0) if len(row) > 3 else 0.0
            except (TypeError, ValueError):
                continue
            if ts < cutoff:
                continue
            out.setdefault(row[1], []).append((ts, up, dn))
    except OSError as exc:
        log.warning("读取历史采样失败: %s", exc)
    return out


def prune_samples(conf):
    """裁掉过老的采样，避免 CSV 无限增长。

    流式重写：逐行读、逐行写，不把整个文件载入内存。
    """
    p = samples_path(conf)
    if not os.path.exists(p):
        return
    cutoff = time.time() - conf["retention_hours"] * 3600
    tmp = p + ".tmp"
    kept = 0
    try:
        with open(p, "r", newline="", encoding="utf-8") as fin, \
                open(tmp, "w", newline="", encoding="utf-8") as fout:
            reader = csv.reader(fin)
            writer = csv.writer(fout)
            header = next(reader, None)
            if header is None:
                return
            writer.writerow(header)
            for row in reader:
                if not row:
                    continue
                try:
                    if float(row[0]) >= cutoff:
                        writer.writerow(row)
                        kept += 1
                except (TypeError, ValueError):
                    continue
        os.replace(tmp, p)
        log.info("采样文件已裁剪，保留 %d 行", kept)
    except OSError as exc:
        log.warning("裁剪采样文件失败: %s", exc)
        try:
            os.remove(tmp)
        except OSError:
            pass
