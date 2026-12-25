#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
监控主体：采样、告警判定、折线图、日报调度与发送。
"""

import html
import logging
import os
import signal
import time
from collections import deque
from datetime import datetime, timedelta

from .config import (ensure_data_dir, charts_dir, log_event, log_message,
                     load_config, set_process_timezone)
from .constants import (VERSION, TG_MAX_TEXT, RETRY_BACKOFF_BASE, RETRY_BACKOFF_MAX,
                        tz_of, display_name, fmt_rate, fmt_rate_ik, fmt_rate_kb_only,
                        fmt_rate_short, fmt_bytes_ik, fmt_uptime, fmt_threshold,
                        fmt_md_cn, fmt_time_cn, fmt_stamp_cn, _fmt_window, _safe_int,
                        _safe_float, split_message, uptime_seconds)
from .ikuai import IkuaiClient
from .telegram import Telegram
from .notifier import Notifier, _strip_html
from .storage import (load_state, save_state, flush_state, ip_state, append_samples,
                      load_recent_samples, prune_samples, _trim_alert_hours)
from .chart import render_chart
from .config import prune_old_logs

log = logging.getLogger("iKuaiMonitor")


class Monitor:
    def __init__(self, conf):
        self.conf = conf
        self.tz = tz_of(conf)
        if not ensure_data_dir(conf):
            raise SystemExit("数据目录不可用: %s" % conf["data_dir"])
        self.ik = IkuaiClient(conf)
        self.tg = Telegram(conf)
        self._notifier_cache = None
        self.state = load_state(conf)
        self.samples = {}          # ip -> deque[(ts, up, down)]
        self.exceed = {}           # ip -> deque[ts]  (滑动窗口内的超阈时间戳)
        self.last_prune = 0
        self.consecutive_errors = 0
        self.report_fail_count = 0    # 报告连续失败次数（用于指数退避）
        self.chart_fail_count = 0     # 图表连续失败次数（用于指数退避）

        window = int(conf["chart_window"] / max(conf["poll_interval"], 1)) + 120
        for ip in conf["targets"]:
            self.samples[ip] = deque(maxlen=window)
            self.exceed[ip] = deque()

        # 恢复历史采样
        for ip, rows in load_recent_samples(conf, conf["chart_window"]).items():
            if ip in self.samples:
                for r in rows:
                    self.samples[ip].append(r)

        # 初始化调度时间
        now = time.time()
        if not self.state.get("next_chart_ts"):
            self.state["next_chart_ts"] = self._next_aligned(now, conf["chart_interval"], conf["chart_align"])
        if not self.state.get("next_report_ts"):
            self.state["next_report_ts"] = self._next_report_time(now)

        # 配置文件热加载：记录初始 mtime，供 run() 每轮检测变化
        self._conf_path = conf.get("_config_path")
        self._conf_mtime = self._stat_conf_mtime()

    @property
    def notifier(self):
        """通知分发器（惰性装配，跟随 self.tg 变化）。"""
        cache = self.__dict__.get("_notifier_cache")
        if cache is None or cache.tg is not self.tg:
            cache = Notifier(self.conf, telegram=self.tg)
            self.__dict__["_notifier_cache"] = cache
        return cache

    def _stat_conf_mtime(self):
        """读取配置文件的 mtime；文件不存在返回 None。"""
        try:
            return os.stat(self._conf_path).st_mtime_ns
        except OSError:
            return None

    def reload_config(self):
        """检测配置文件是否变化，变化则热加载（无需重启进程）。

        返回 True 表示发生了重载；False 表示无变化或加载失败（保留旧配置）。

        防护策略（原子化）：先完整构建所有新对象，全部成功后一次性赋值；
        任一环节抛异常则整体回滚旧配置，进程绝不崩溃，并主动告警。
        """
        mtime = self._stat_conf_mtime()
        if mtime is None or mtime == self._conf_mtime:
            return False

        # ---- 阶段一：解析 + 校验新配置（失败 → 保留旧配置）----
        try:
            new_conf = load_config(self._conf_path)
        except SystemExit as exc:
            self._reload_failed(mtime, "解析/校验失败: %s" % exc)
            return False
        except Exception as exc:
            self._reload_failed(mtime, "解析异常: %s" % exc)
            return False

        # ---- 阶段二：构建所有新对象（失败 → 保留旧配置）----
        try:
            new_tz = tz_of(new_conf)
            new_ik = IkuaiClient(new_conf)
            new_tg = Telegram(new_conf)
            window = int(new_conf["chart_window"] / max(new_conf["poll_interval"], 1)) + 120
            # 预演 targets 同步：计算要增删的 key，但不真正改动 samples/exceed
            old_targets = set(self.conf.get("targets") or [])
            new_targets = set(new_conf["targets"])
            add = new_targets - old_targets
            remove = old_targets - new_targets
            # 校验时区偏移可被设置（不真正设置，避免副作用）
            _ = tz_of(new_conf)
        except Exception as exc:
            self._reload_failed(mtime, "构建新对象失败: %s" % exc)
            return False

        # ---- 阶段三：设置进程时区（失败 → 保留旧配置）----
        try:
            set_process_timezone(new_conf["tz_offset"])
        except Exception as exc:
            self._reload_failed(mtime, "设置时区失败: %s" % exc)
            return False

        # ---- 阶段四：原子提交（此处起不应再失败）----
        try:
            self.conf = new_conf
            self.tz = new_tz
            self.ik = new_ik
            self.tg = new_tg
            self._notifier_cache = None
            self._conf_mtime = mtime
            # 同步监控目标的采样与超阈窗口
            for ip in add:
                if ip not in self.samples:
                    self.samples[ip] = deque(maxlen=window)
                if ip not in self.exceed:
                    self.exceed[ip] = deque()
            for ip in remove:
                self.samples.pop(ip, None)
                self.exceed.pop(ip, None)
            for ip in new_targets:
                dq = self.samples.get(ip)
                if dq is not None and getattr(dq, "maxlen", None) != window:
                    self.samples[ip] = deque(dq, maxlen=window)
        except Exception as exc:
            # 理论上不应到达：阶段二已预演；此处兜底，仍回滚
            self._reload_failed(mtime, "提交失败: %s" % exc)
            return False

        log.info("配置已热加载: 目标 %d 个 | 轮询 %ss | 阈值 上行>%s 下行>%s",
                 len(new_conf["targets"]), new_conf["poll_interval"],
                 fmt_threshold(new_conf["threshold_up_bytes"], new_conf["alert_unit"]),
                 fmt_threshold(new_conf["threshold_down_bytes"], new_conf["alert_unit"]))
        return True

    def _reload_failed(self, mtime, reason):
        """热加载失败的统一处理：保留旧配置、记录 mtime 避免反复重试、主动告警。"""
        self._conf_mtime = mtime
        log.error("配置热加载失败（沿用旧配置）: %s", reason)
        try:
            self.notifier.send_message(
                "<b>⚠️ 配置热加载失败</b>\n程序仍按旧配置运行，未重启、未中断。\n"
                "错误: <code>%s</code>\n请检查并修正配置文件后保存，将自动重试。"
                % html.escape(reason[:300]))
        except Exception:
            pass

    def _next_report_time(self, now):
        """计算下一次日报发送时刻。"""
        times = self.conf["report_times"] or [(8, 0), (20, 0)]
        local = datetime.fromtimestamp(now, self.tz)
        cands = []
        for day_offset in (0, 1):
            day = local + timedelta(days=day_offset)
            for hh, mm in times:
                cand = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
                cands.append(cand.timestamp())
        future = [c for c in cands if c > now + 1]
        if future:
            return min(future)
        return min(cands)

    def _next_aligned(self, now, interval, align):
        """计算下一次触发的时刻。

        align=true 时对齐到本地时钟的自然边界（整点 / 半点）。
        """
        if not align or interval <= 0:
            return now + interval
        local = datetime.fromtimestamp(now, self.tz)
        base = local.replace(hour=0, minute=0, second=0, microsecond=0)
        step_min = max(int(interval // 60), 1)
        minutes = local.hour * 60 + local.minute
        minutes -= minutes % step_min
        cand = base + timedelta(minutes=minutes)
        nxt = cand.timestamp()
        if nxt <= now:
            nxt = cand.timestamp() + interval
        return max(nxt, now + min(interval, 30))

    # -- 采样 --------------------------------------------------------------
    def poll_once(self):
        ts = time.time()

        terminals = self.ik.terminals()
        by_ip = {t["ip"]: t for t in terminals}

        rows = []
        local_now = datetime.fromtimestamp(ts, self.tz)
        hour_key = local_now.strftime("%Y-%m-%d %H")
        day_key = local_now.strftime("%Y-%m-%d")

        for ip in self.conf["targets"]:
            st = ip_state(self.state, ip)
            info = by_ip.get(ip)
            up = _safe_float(info.get("up")) if info else 0.0
            down = _safe_float(info.get("down")) if info else 0.0

            # 设备离线/无流量事件
            if info is None:
                if not st.get("offline_reported"):
                    st["offline_reported"] = True
                    log.warning("终端 %s 未在爱快列表中出现（离线或无流量）", ip)
                    log_event(self.conf, "device_offline", ip=ip)
            else:
                if st.get("offline_reported"):
                    st["offline_reported"] = False
                    log.info("终端 %s 已恢复在线", ip)
                    log_event(self.conf, "device_online", ip=ip)
                st["ik_total_up"] = _safe_float(info.get("total_up"))
                st["ik_total_down"] = _safe_float(info.get("total_down"))

            # 滚动窗口重置
            if st["hour_key"] != hour_key:
                st["hour_key"] = hour_key
                st["hour_up"] = st["hour_down"] = 0.0
                st["alerts_hour"] = 0
                st["exceed_hour"] = 0
            if st["day_key"] != day_key:
                st["day_key"] = day_key
                st["day_up"] = st["day_down"] = 0.0
                st["exceed_day"] = 0
                st["alerts_day"] = 0

            # ---- 累计流量：以爱快计数器差分为权威口径 ----
            last_ts = st.get("last_ts") or 0
            dt = 0.0
            if last_ts > 0:
                dt = ts - last_ts
                if dt < 0:
                    dt = 0.0
                if dt > max(self.conf["poll_interval"] * 3, 30):
                    dt = max(self.conf["poll_interval"] * 3, 30)

            d_up = d_down = 0.0
            if info is not None:
                prev_ik_up = st.get("prev_ik_up")
                prev_ik_down = st.get("prev_ik_down")
                cur_ik_up = _safe_float(info.get("total_up"))
                cur_ik_down = _safe_float(info.get("total_down"))
                if prev_ik_up is not None and cur_ik_up >= prev_ik_up:
                    d_up = cur_ik_up - prev_ik_up
                if prev_ik_down is not None and cur_ik_down >= prev_ik_down:
                    d_down = cur_ik_down - prev_ik_down
                if prev_ik_up is not None and cur_ik_up < prev_ik_up:
                    log.warning("终端 %s 爱快上行计数器清零: %.0f -> %.0f",
                                ip, prev_ik_up, cur_ik_up)
                    log_event(self.conf, "ik_counter_reset", ip=ip,
                              direction="up", before=prev_ik_up, after=cur_ik_up)
                if prev_ik_down is not None and cur_ik_down < prev_ik_down:
                    log.warning("终端 %s 爱快下行计数器清零: %.0f -> %.0f",
                                ip, prev_ik_down, cur_ik_down)
                    log_event(self.conf, "ik_counter_reset", ip=ip,
                              direction="down", before=prev_ik_down, after=cur_ik_down)
                st["prev_ik_up"] = cur_ik_up
                st["prev_ik_down"] = cur_ik_down

            # 分段累计（本小时 / 当日）走计数器差分
            st["hour_up"] += d_up
            st["hour_down"] += d_down
            st["day_up"] += d_up
            st["day_down"] += d_down
            # 设备累计（total_*）直接取爱快计数器原值
            if info is not None:
                st["total_up"] = _safe_float(info.get("total_up"))
                st["total_down"] = _safe_float(info.get("total_down"))
                try:
                    st["connect_num"] = int(float(info.get("connect_num") or 0))
                except (TypeError, ValueError):
                    st["connect_num"] = 0
                st["uptime"] = info.get("uptime") or ""
                st["timestamp"] = _safe_int(info.get("timestamp"))
                st["device"] = info.get("device") or ""
            st["last_up"] = up
            st["last_down"] = down
            st["last_ts"] = ts

            self.samples[ip].append((ts, up, down))
            rows.append({"ts": ts, "ip": ip, "up": up, "down": down,
                         "ik_total_up": st["ik_total_up"],
                         "ik_total_down": st["ik_total_down"]})

            # 告警判定
            self._check_alert(ip, st, ts, up, down)

        append_samples(self.conf, rows)
        save_state(self.conf, self.state, force=True)
        return rows

    def build_alert(self, ip, st, ts, up, down, window_hits=None):
        """构建带宽告警消息（不发送）。"""
        conf = self.conf
        label = display_name(conf, ip)
        stamp = fmt_stamp_cn(conf, datetime.fromtimestamp(ts, self.tz), seconds=True)
        thr_up = conf["threshold_up_bytes"]
        thr_down = conf["threshold_down_bytes"]
        thr_lines = []
        if thr_up and up > thr_up:
            thr_lines.append("上行>%s" % fmt_threshold(thr_up, conf["alert_unit"]))
        if thr_down and down > thr_down:
            thr_lines.append("下行>%s" % fmt_threshold(thr_down, conf["alert_unit"]))
        if not thr_lines:
            if thr_up:
                thr_lines.append("上行>%s" % fmt_threshold(thr_up, conf["alert_unit"]))
            if thr_down:
                thr_lines.append("下行>%s" % fmt_threshold(thr_down, conf["alert_unit"]))
            if not thr_lines:
                thr_lines.append("告警已关闭")
        thr_txt = "，".join(thr_lines)
        if window_hits is None:
            window_hits = len(self.exceed.get(ip) or [])
        rate_up = fmt_rate_ik(up) if conf["alert_show_mbps"] else fmt_rate_kb_only(up)
        rate_down = fmt_rate_ik(down) if conf["alert_show_mbps"] else fmt_rate_kb_only(down)
        return (
            "<b>⚠️ 带宽告警</b>\n"
            "🖥️<b>%s</b>\n"
            "🕒 %s\n"
            "⚠️ %s 秒内速率超阈值 <b>%d</b> 次\n"
            "⚠️ 带宽告警：超阈(%s)\n"
            "🎥当前速率:\n"
            "上行速率 <b>%s</b>\n"
            "下行速率<b>%s</b>\n"
            "本小时告警: <b>%d</b> 次\n"
            "当天累计 <b>%d</b> 次\n"
            "实时上下行速率: ↑%s  ↓%s\n"
            "设备累计上下行:  ↑%s  ↓ %s"
            % (
                html.escape(label),
                html.escape(stamp),
                _fmt_window(conf["alert_window"]),
                _safe_int(window_hits),
                html.escape(thr_txt),
                html.escape(rate_up),
                html.escape(rate_down),
                _safe_int(st.get("alerts_hour")),
                _safe_int(st.get("alerts_day")),
                html.escape(fmt_rate_kb_only(up)),
                html.escape(fmt_rate_kb_only(down)),
                html.escape(fmt_bytes_ik(st.get("total_up") or 0.0)),
                html.escape(fmt_bytes_ik(st.get("total_down") or 0.0)),
            )
        )

    def _check_alert(self, ip, st, ts, up, down):
        conf = self.conf
        if not conf["alert_enabled"]:
            return
        thr_up = conf["threshold_up_bytes"]
        thr_down = conf["threshold_down_bytes"]
        if not thr_up and not thr_down:
            return
        up_hit = bool(thr_up) and up > thr_up
        down_hit = bool(thr_down) and down > thr_down
        if conf["alert_mode"] == "sum":
            limit = thr_up + thr_down
            triggered = (up + down) > limit
            up_hit = up_hit or (triggered and bool(thr_up))
            down_hit = down_hit or (triggered and bool(thr_down))
        else:
            triggered = up_hit or down_hit
        if not triggered:
            return

        st["exceed_hour"] = (st.get("exceed_hour") or 0) + 1
        st["exceed_day"] = (st.get("exceed_day") or 0) + 1
        win = self.exceed[ip]
        win.append(ts)
        cutoff = ts - conf["alert_window"]
        while win and win[0] < cutoff:
            win.popleft()

        if len(win) < conf["alert_count"]:
            return
        last_alert = st.get("last_alert_ts") or 0
        if ts - last_alert < conf["alert_cooldown"]:
            return
        alert_hour_key = datetime.fromtimestamp(ts, self.tz).strftime("%Y-%m-%d %H")

        # 计数口径：「本小时告警次数」「当天累计」严格等于告警「真实触发次数」，
        # 与消息发送成功与否无关。触发判定通过即累加，发送失败不回滚。
        st["alerts_hour"] = (st.get("alerts_hour") or 0) + 1
        st["alerts_day"] = (st.get("alerts_day") or 0) + 1
        st["alert_hours"] = st.get("alert_hours") or {}
        st["alert_hours"][alert_hour_key] = (st["alert_hours"].get(alert_hour_key, 0) or 0) + 1
        _trim_alert_hours(st)

        text = self.build_alert(ip, st, ts, up, down, len(win))
        try:
            results = self.notifier.send_message(text)
            tg_ok = results.get("telegram", False)
            if self.tg is None or not self.conf.get("tg_token"):
                tg_ok = any(results.get(k) for k in results if k != "telegram")
            if not tg_ok:
                raise RuntimeError("所有通知通道均发送失败: %s" % results)
        except Exception as exc:
            log.error("告警发送失败: %s", exc)
            log_event(self.conf, "alert_failed", ip=ip, error=str(exc)[:300])
            return
        st["last_alert_ts"] = ts
        log.warning("已发送告警: %s up=%.0f down=%.0f", ip, up, down)
        _tu = conf["threshold_up_bytes"]
        _td = conf["threshold_down_bytes"]
        _hit = []
        if _tu and up > _tu:
            _hit.append("上行>%s" % fmt_threshold(_tu, conf["alert_unit"]))
        if _td and down > _td:
            _hit.append("下行>%s" % fmt_threshold(_td, conf["alert_unit"]))
        log_message(self.conf, "alert",
                    "告警 | %s | ↑%s ↓%s | 超阈 %s" % (
                        display_name(self.conf, ip),
                        fmt_rate_ik(up), fmt_rate_ik(down),
                        "，".join(_hit) if _hit else "合计超阈"))
        log_event(self.conf, "alert", ip=ip, up=up, down=down,
                  threshold=self.conf["threshold_bytes"],
                  window_hits=len(win), alerts_hour=(st.get("alerts_hour") or 0),
                  exceed_hour=(st.get("exceed_hour") or 0),
                  hour_up=st["hour_up"], hour_down=st["hour_down"],
                  day_up=st["day_up"], day_down=st["day_down"])

    def send_alert_now(self):
        """立即用当前数据构造并发送一条带宽告警（用于测试模板）。"""
        conf = self.conf
        sent = 0
        for ip in conf["targets"]:
            st = ip_state(self.state, ip)
            up = st.get("last_up") or 0.0
            down = st.get("last_down") or 0.0
            text = self.build_alert(ip, st, time.time(), up, down,
                                    int(conf["alert_count"]))
            try:
                results = self.notifier.send_message(text)
                tg_ok = results.get("telegram", False)
                if not tg_ok:
                    raise RuntimeError("通知发送失败: %s" % results)
                sent += 1
                log.info("测试告警已发送: %s", ip)
                log_message(self.conf, "alert",
                            "测试告警 | %s | ↑%s ↓%s" % (
                                display_name(conf, ip),
                                fmt_rate_ik(up), fmt_rate_ik(down)))
                log_event(self.conf, "alert_test_sent", ip=ip, up=up, down=down)
            except Exception as exc:
                log.error("测试告警发送失败 %s: %s", ip, exc)
                log_event(self.conf, "alert_test_failed", ip=ip, error=str(exc)[:300])
        return sent

    # -- 图表 --------------------------------------------------------------
    def build_chart(self, ip, data):
        """构建折线图 PNG 与图注（不发送）。"""
        conf = self.conf
        label = display_name(conf, ip)
        peak_up = max(d[1] for d in data)
        peak_down = max(d[2] for d in data)

        dt_start = datetime.fromtimestamp(data[0][0], self.tz)
        dt_end = datetime.fromtimestamp(data[-1][0], self.tz)
        range_ascii = "%s ~ %s" % (dt_start.strftime("%m/%d %H:%M"),
                                   dt_end.strftime("%m/%d %H:%M"))
        range_cn = "%s%s ~ %s%s" % (fmt_md_cn(dt_start), fmt_time_cn(dt_start),
                                    fmt_md_cn(dt_end), fmt_time_cn(dt_end))
        if dt_end.minute == 0 and dt_end.second == 0:
            range_cn = "%s%s ~ %s%d点" % (fmt_md_cn(dt_start), fmt_time_cn(dt_start),
                                         fmt_md_cn(dt_end), dt_end.hour)

        ts_peak_up = max(data, key=lambda d: d[1])[0]
        ts_peak_down = max(data, key=lambda d: d[2])[0]
        peak_up_time = datetime.fromtimestamp(ts_peak_up, self.tz).strftime("%H:%M:%S")
        peak_down_time = datetime.fromtimestamp(ts_peak_down, self.tz).strftime("%H:%M:%S")

        title = "TRAFFIC %s %s" % (label, ip)
        subtitles = [
            "RANGE %s ~ %s" % (range_ascii.split(" ~ ")[0], range_ascii.split(" ~ ")[-1]),
            "PEAK UP %s/s AT %s" % (fmt_rate_short(peak_up), peak_up_time),
            "PEAK DOWN %s/s AT %s" % (fmt_rate_short(peak_down), peak_down_time),
        ]
        chart_scale = max(1, int(round(conf["chart_width"] / 900.0)))
        png = render_chart(data, title, subtitles, conf["threshold_bytes"],
                           conf["chart_width"], conf["chart_height"], conf["tz_offset"],
                           chart_scale)
        caption = ("<b>📈 流量折线图</b>\n"
                   "🖥️<b>%s</b>\n"
                   "🕒 %s\n"
                   "🕒 区间: %s (%d 个采样点)\n"
                   "上下行峰值:\n"
                   "上行峰值速率：%s %s\n"
                   "下行峰值速率：%s %s\n"
                   "📹当前实时上下行速率:\n"
                   "上行实时速率：%s\n"
                   "下行实时速率：%s"
                   % (html.escape(label),
                      html.escape(fmt_stamp_cn(conf, dt_end, seconds=True)),
                      html.escape(range_cn), len(data),
                      html.escape(fmt_rate_ik(peak_up)), peak_up_time,
                      html.escape(fmt_rate_ik(peak_down)), peak_down_time,
                      html.escape(fmt_rate_ik(data[-1][1])),
                      html.escape(fmt_rate_ik(data[-1][2]))))
        return caption, png, {
            "range_cn": range_cn,
            "peak_up": peak_up,
            "peak_down": peak_down,
            "peak_up_time": peak_up_time,
            "peak_down_time": peak_down_time,
        }

    def send_chart(self, force=False, now=None):
        conf = self.conf
        if now is None:
            now = time.time()
        if not conf["chart_enabled"]:
            return
        if not force and now < self.state.get("next_chart_ts", 0):
            return

        window = conf["chart_window"]
        sent = 0
        failed = False
        local_now = datetime.fromtimestamp(now, self.tz)
        if conf["chart_align"]:
            cover_end = local_now.replace(minute=0, second=0, microsecond=0)
        else:
            cover_end = local_now
        cutoff = (cover_end - timedelta(seconds=window)).timestamp()
        alert_hour_keys = []
        k = datetime.fromtimestamp(cutoff, self.tz).replace(minute=0, second=0, microsecond=0)
        end_hour = datetime.fromtimestamp(cover_end.timestamp() - 1, self.tz).replace(
            minute=0, second=0, microsecond=0)
        while k <= end_hour:
            alert_hour_keys.append(k.strftime("%Y-%m-%d %H"))
            k += timedelta(hours=1)
        for ip in conf["targets"]:
            st = ip_state(self.state, ip)
            if conf["chart_only_on_alert"] and not force:
                alert_hours = st.get("alert_hours") or {}
                if not any(alert_hours.get(kh) for kh in alert_hour_keys):
                    log.info("图表跳过 %s: %s 时段未发生带宽告警", ip,
                             ",".join(alert_hour_keys))
                    continue
            data = list(self.samples[ip])
            if len(data) < 2:
                log.info("图表跳过 %s: 采样点不足", ip)
                continue
            data = [d for d in data if d[0] >= cutoff] or data

            caption, png, _stats = self.build_chart(ip, data)

            path = os.path.join(charts_dir(conf), "chart_%s.png" % ip.replace(".", "_"))
            try:
                with open(path, "wb") as fh:
                    fh.write(png)
                results = self.notifier.send_photo(path, caption)
                if not results.get("telegram", False):
                    raise RuntimeError("通知发送失败: %s" % results)
                sent += 1
                log.info("图表已发送: %s (%d 点)", ip, len(data))
                log_message(self.conf, "chart",
                            "折线图 | %s | 区间 %s | 采样点 %d | 峰值 ↑%s(%s) ↓%s(%s)" % (
                                display_name(self.conf, ip), _stats["range_cn"], len(data),
                                fmt_rate_ik(_stats["peak_up"]), _stats["peak_up_time"],
                                fmt_rate_ik(_stats["peak_down"]), _stats["peak_down_time"]))
                log_event(self.conf, "chart_sent", ip=ip, points=len(data),
                          peak_up=_stats["peak_up"],
                          peak_down=_stats["peak_down"],
                          current_up=data[-1][1], current_down=data[-1][2])
            except Exception as exc:
                log.error("图表发送失败 %s: %s", ip, exc)
                log_event(self.conf, "chart_failed", ip=ip, error=str(exc)[:300])
                failed = True

        if failed:
            self.chart_fail_count += 1
            delay = min(RETRY_BACKOFF_MAX,
                        RETRY_BACKOFF_BASE * (2 ** (self.chart_fail_count - 1)))
            self.state["next_chart_ts"] = now + delay
            log.warning("图表将在 %.0f 秒后重试（第 %d 次失败）",
                        delay, self.chart_fail_count)
        else:
            self.chart_fail_count = 0
            self.state["next_chart_ts"] = self._next_aligned(
                now, conf["chart_interval"], conf["chart_align"])
        save_state(self.conf, self.state, force=True)
        return sent

    # -- 报告 --------------------------------------------------------------
    def build_report(self):
        """生成流量监控报告（一条消息，含所有设备 + 合计）。"""
        conf = self.conf
        now = time.time()
        local_now = datetime.fromtimestamp(now, self.tz)
        header = ["<b>📊 流量监控报告</b>",
                  "🕒 %s" % html.escape(fmt_stamp_cn(self.conf, local_now, seconds=True))]

        SEP = "*" * 49

        tot_last_up = tot_last_down = 0.0
        tot_total_up = tot_total_down = 0.0
        tot_alerts = tot_alerts_day = 0

        status_blocks = []
        alert_blocks = []
        for ip in conf["targets"]:
            st = ip_state(self.state, ip)
            label = display_name(conf, ip)
            tot_last_up += st.get("last_up") or 0.0
            tot_last_down += st.get("last_down") or 0.0
            tot_total_up += st.get("total_up") or 0.0
            tot_total_down += st.get("total_down") or 0.0
            tot_alerts += (st.get("alerts_hour") or 0)
            tot_alerts_day += (st.get("alerts_day") or 0)

            status_blocks.append(
                "🖥️<b>%s</b>\n"
                "IP：%s\n"
                "📹当前设备状态:\n"
                "当前连接数：<b>%d</b>\n"
                "实时上行速率：<b>%s</b>\n"
                "实时下行速率：<b>%s</b>\n"
                "累计上行：<b>%s</b>\n"
                "累计下行：<b>%s</b>\n"
                "在线时长：<b>%s</b>"
                % (html.escape(label),
                   html.escape(ip),
                   _safe_int(st.get("connect_num")),
                   html.escape(fmt_rate_ik(st["last_up"])),
                   html.escape(fmt_rate_ik(st["last_down"])),
                   html.escape(fmt_bytes_ik(st.get("total_up") or 0)),
                   html.escape(fmt_bytes_ik(st.get("total_down") or 0)),
                   html.escape(fmt_uptime(uptime_seconds(st, now)))))

            up = st.get("last_up") or 0.0
            down = st.get("last_down") or 0.0
            alert_blocks.append(self.build_alert(ip, st, now, up, down,
                                                 int(conf["alert_count"])))

        agg_block = ("🖥️<b>合计（全部监控设备）</b>\n"
                     "累计上行：<b>%s</b>\n"
                     "累计下行：<b>%s</b>\n"
                     "本小时实时速率累计: ↑%s ↓%s\n"
                     "设备上下行总累计:  ↑%s  ↓ %s\n"
                     "本小时告警合计: <b>%d</b> 次\n"
                     "当日设备告警累计：<b>%d</b> 次"
                     % (html.escape(fmt_bytes_ik(tot_total_up)),
                        html.escape(fmt_bytes_ik(tot_total_down)),
                        html.escape(fmt_rate_kb_only(tot_last_up)),
                        html.escape(fmt_rate_kb_only(tot_last_down)),
                        html.escape(fmt_bytes_ik(tot_total_up)),
                        html.escape(fmt_bytes_ik(tot_total_down)),
                        tot_alerts,
                        tot_alerts_day))

        blocks = status_blocks + alert_blocks + [agg_block]
        body = ("\n" + SEP + "\n").join(blocks)
        return "\n".join(header + [body])

    def send_report(self, force=False):
        conf = self.conf
        now = time.time()
        if not conf["report_enabled"]:
            return False
        if not force and now < self.state.get("next_report_ts", 0):
            return False
        text = self.build_report()
        try:
            parts = split_message(text, TG_MAX_TEXT)
            for i, part in enumerate(parts):
                if len(parts) > 1:
                    part = "<b>【报告 %d/%d】</b>\n%s" % (i + 1, len(parts), part)
                results = self.notifier.send_message(part)
                if not results.get("telegram", False):
                    raise RuntimeError("通知发送失败: %s" % results)
            log.info("监控报告已发送（%d 条）", len(parts))
            log_message(self.conf, "report",
                        "流量报告 | %d 台设备 | %d 字符 | %d 条消息" % (
                            len(self.conf["targets"]), len(text), len(parts)))
            log_event(self.conf, "report_sent", targets=len(self.conf["targets"]),
                      parts=len(parts))
            self.report_fail_count = 0
        except Exception as exc:
            log.error("报告发送失败: %s", exc)
            log_event(self.conf, "report_failed", error=str(exc)[:300])
            self.report_fail_count += 1
            delay = min(RETRY_BACKOFF_MAX,
                        RETRY_BACKOFF_BASE * (2 ** (self.report_fail_count - 1)))
            retry_at = now + delay
            planned = self._next_report_time(now)
            self.state["next_report_ts"] = min(retry_at, planned)
            log.warning("报告将在 %.0f 秒后重试（第 %d 次失败）",
                        max(0, self.state["next_report_ts"] - now),
                        self.report_fail_count)
            save_state(self.conf, self.state, force=True)
            return False
        self.state["next_report_ts"] = self._next_report_time(now)
        save_state(self.conf, self.state, force=True)
        return True

    # -- 主循环 ------------------------------------------------------------
    def install_signal_handlers(self):
        """收到 SIGTERM/SIGINT 时先落盘状态再退出。"""
        def _handler(signum, _frame):
            log.info("收到信号 %d，正在保存状态并退出", signum)
            try:
                flush_state(self.conf, self.state)
            except Exception:
                pass
            raise SystemExit(0)
        for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
            if sig is None:
                continue
            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):
                pass

    def run(self):
        conf = self.conf
        self.install_signal_handlers()
        log.info("iKuaiMonitor %s 启动 | 监控 %d 个 IP: %s | 轮询 %ss",
                 VERSION, len(conf["targets"]), ", ".join(conf["targets"]),
                 conf["poll_interval"])
        _tu = conf["threshold_up_bytes"]
        _td = conf["threshold_down_bytes"]
        _thr_desc = "、".join(
            [("%s>%s" % (d, fmt_rate(v))) for d, v in
             (("上行", _tu), ("下行", _td)) if v]) or "带宽告警已关闭（上下行阈值均为 0）"
        log.info("阈值 %s | 告警窗口 %ss x %d 次 | 冷却 %ss",
                 _thr_desc, conf["alert_window"],
                 conf["alert_count"], conf["alert_cooldown"])
        try:
            self.ik.login()
        except Exception as exc:
            log.error("初始登录失败: %s（将持续重试）", exc)

        while True:
            started = time.time()
            try:
                self.reload_config()
                self.poll_once()
                self.consecutive_errors = 0
            except Exception as exc:
                self.consecutive_errors += 1
                log.error("采样失败 (%d): %s", self.consecutive_errors, exc)
                if self.consecutive_errors in (3, 10, 60):
                    try:
                        self.notifier.send_message(
                            "<b>⚠️ 监控采集异常</b>\n已连续失败 <b>%d</b> 次\n错误: <code>%s</code>"
                            % (self.consecutive_errors, html.escape(str(exc)[:300])))
                    except Exception:
                        pass

            try:
                self.send_chart()
                self.send_report()
            except Exception as exc:
                log.error("通知任务异常: %s", exc)

            now = time.time()
            if now - self.last_prune > 3600:
                prune_samples(self.conf)
                prune_old_logs(self.conf)
                self.last_prune = now

            sleep_for = self.conf["poll_interval"] - (time.time() - started)
            if sleep_for < 0.1:
                sleep_for = 0.1
            time.sleep(sleep_for)
