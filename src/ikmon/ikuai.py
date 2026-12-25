#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
爱快 (iKuai) 路由器客户端（兼容 3.7.x 与 4.x 两种封包）。
"""

import base64
import hashlib
import logging

from .http import HttpClient
from .constants import pick, parse_rate_value, parse_size_value

log = logging.getLogger("iKuaiMonitor")


class AuthError(Exception):
    pass


class IkuaiClient:
    def __init__(self, conf):
        self.conf = conf
        scheme = "https" if conf["ik_https"] else "http"
        self.base = "%s://%s:%s" % (scheme, conf["ik_host"], conf["ik_port"])
        self.http = HttpClient(timeout=conf["ik_timeout"], verify_ssl=conf["ik_verify_ssl"])
        self._sess = None
        self._func_key = "func_name"   # 3.x/4.x 都用 func_name；旧版回退 funcname
        # 实例级标记：首次登录失败后本次进程不再带 legacy pass 字段。
        self._legacy_pass_off = False

    # -- 登录 --------------------------------------------------------------
    def login(self):
        pwd = self.conf["ik_pass"]
        payload = {
            "username": self.conf["ik_user"],
            "passwd": hashlib.md5(pwd.encode("utf-8")).hexdigest(),
            "remember_password": "",
        }
        if self.conf["ik_legacy_pass"] and not self._legacy_pass_off:
            # 部分 3.x 固件要求附带 salt 后的 base64 串
            payload["pass"] = base64.b64encode(
                ("salt_1l" + pwd).encode("utf-8")).decode("ascii")

        last_err = None
        for attempt in range(2):
            try:
                resp = self.http.post_json(self.base + "/Action/login", payload)
            except Exception as exc:  # 网络层异常
                last_err = exc
                break
            code = resp.get("Result", resp.get("Code"))
            msg = resp.get("ErrMsg", resp.get("Message", ""))
            if str(code) == "10000":
                sess = self._cookie("sess_key")
                if not sess:
                    sess = resp.get("sess_key") or ""
                if sess:
                    self._sess = sess
                    log.info("爱快登录成功 (%s)", self.base)
                    return True
                self._sess = sess or "no-cookie"
                log.info("爱快登录成功 (%s)，响应未带 sess_key Cookie", self.base)
                return True
            last_err = "Result=%s ErrMsg=%s" % (code, msg)
            log.warning("爱快登录失败（第 %d 次）: %s", attempt + 1, last_err)
            if not self.conf["ik_legacy_pass"] or self._legacy_pass_off:
                break
            payload.pop("pass", None)
            self._legacy_pass_off = True
        raise AuthError("爱快登录失败: %s" % last_err)

    def _cookie(self, name):
        for c in self.http.jar:
            if c.name == name:
                return c.value
        return ""

    def ensure_session(self):
        if not self._sess:
            self.login()

    # -- 通用调用 ----------------------------------------------------------

    # 判定响应是否为"函数名不被识别"（而非会话失效/参数错误）
    _FUNC_UNKNOWN_CODES = ("10001", "10002", "10003", "10004", "10005",
                           "40000", "40001", "40002")
    _FUNC_UNKNOWN_HINTS = ("func", "function", "no such", "not found",
                           "unknown", "不存在", "不支持")

    @classmethod
    def _is_func_unknown(cls, code, msg):
        """仅当响应明确表示"函数不存在"时才允许回退 funcname。

        会话失效（10008/10014）、参数非法等绝不能触发回退，否则会把
        _func_key 永久污染成 funcname，导致 3.x/4.x 固件此后全部调用失效。
        """
        c = str(code)
        if c in ("10008", "10014"):
            return False
        if c in cls._FUNC_UNKNOWN_CODES:
            return True
        low = msg.lower()
        has_fn = any(h in low for h in ("func", "function"))
        has_miss = any(h in low for h in ("no such", "not found", "unknown",
                                          "不存在", "不支持", "无效"))
        return has_fn and has_miss

    def call(self, func, param=None, action="show"):
        self.ensure_session()
        if param is None:
            param = {"TYPE": "data,total", "limit": "0,500"}
        body = {"action": action, "param": param}
        body[self._func_key] = func

        try:
            resp = self.http.post_json(self.base + "/Action/call", body)
        except Exception as exc:
            raise AuthError("爱快调用异常: %s" % exc)

        code = resp.get("Result", resp.get("Code"))
        msg = str(resp.get("ErrMsg", resp.get("Message", "")))

        # 会话失效 -> 重新登录后重试一次
        if str(code) in ("10008", "10014") or "login" in msg.lower():
            log.info("爱快会话失效，重新登录")
            self._sess = None
            self.login()
            body[self._func_key] = func
            resp = self.http.post_json(self.base + "/Action/call", body)
            code = resp.get("Result", resp.get("Code"))
            msg = str(resp.get("ErrMsg", resp.get("Message", "")))

        # 旧固件不认 func_name 时回退 funcname
        if self._func_key == "func_name" and self._is_func_unknown(code, msg):
            log.info("func_name 不被识别，回退 funcname 重试")
            self._func_key = "funcname"
            body = {"action": action, "param": param, "funcname": func}
            resp = self.http.post_json(self.base + "/Action/call", body)
            code = resp.get("Result", resp.get("Code"))
            msg = str(resp.get("ErrMsg", resp.get("Message", "")))

        if str(code) not in ("30000", "0"):
            raise AuthError("爱快调用 %s 失败: Result=%s ErrMsg=%s" % (func, code, msg))
        return resp

    # -- 终端流量 ----------------------------------------------------------
    def terminals(self):
        """返回 [{ip, up, down, total_up, total_down, mac, name}]，速率单位字节/秒。"""
        param = {"TYPE": "data,total", "ORDER_BY": "ip_addr_int",
                 "orderType": "IP", "limit": "0,500", "ORDER": ""}
        try:
            resp = self.call("monitor_lanip", param)
        except AuthError:
            resp = self.call("monitor_lanip", {"TYPE": "data,total", "limit": "0,500"})

        data = resp.get("Data", resp.get("Results"))
        rows = []
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            for key in ("data", "results", "Data", "list"):
                v = data.get(key)
                if isinstance(v, list):
                    rows = v
                    break
        if not rows:
            for key in ("data", "results"):
                v = resp.get(key)
                if isinstance(v, list):
                    rows = v
                    break

        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            ip = pick(row, ("ip_addr", "ip", "ipaddress"))
            if not ip:
                continue
            up = parse_rate_value(pick(row, ("upload", "up", "tx", "upload_speed")))
            down = parse_rate_value(pick(row, ("download", "down", "rx", "download_speed")))
            t_up = parse_size_value(pick(row, ("total_up", "totalupload", "up_total")))
            t_down = parse_size_value(pick(row, ("total_down", "totaldownload", "down_total")))
            cn = pick(row, ("connect_num", "conn_num", "connectnum", "online_num"))
            try:
                cn = int(float(cn)) if cn is not None else 0
            except (TypeError, ValueError):
                cn = 0

            up_since = pick(row, ("uptime", "online_time", "start_time")) or ""
            ts = pick(row, ("timestamp", "time_stamp"))
            try:
                ts = int(float(ts)) if ts is not None else 0
            except (TypeError, ValueError):
                ts = 0

            out.append({
                "ip": str(ip),
                "up": up,
                "down": down,
                "total_up": t_up,
                "total_down": t_down,
                "mac": pick(row, ("mac", "mac_addr")) or "",
                "name": pick(row, ("termname", "comment", "hostname")) or "",
                "connect_num": cn,
                "uptime": str(up_since),
                "timestamp": ts,
                "device": pick(row, ("client_device", "client_model", "apname")) or "",
            })
        return out
