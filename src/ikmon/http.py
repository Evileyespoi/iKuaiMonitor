#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HTTP 客户端（标准库 urllib，零第三方依赖）。
"""

import json
import os
import ssl
import urllib.request
from http.cookiejar import CookieJar

from .constants import UA


class HttpClient:
    """HTTP 客户端。

    proxy="" 时显式使用空的 ProxyHandler，禁用系统环境变量里的
    http_proxy/https_proxy。否则在设置了代理的环境里，内网访问爱快
    (192.168.x.x) 会被劫持到外部代理，导致登录失败或超时。
    """

    def __init__(self, timeout=8, proxy="", verify_ssl=True):
        self.timeout = timeout
        self.jar = CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        else:
            # 显式禁用代理，不受环境变量影响
            handlers.append(urllib.request.ProxyHandler({}))
        if not verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.opener = urllib.request.build_opener(*handlers)

    def post_json(self, url, payload, timeout=None):
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json;charset=UTF-8")
        req.add_header("Accept", "application/json, text/plain, */*")
        req.add_header("User-Agent", UA)
        with self.opener.open(req, timeout=timeout or self.timeout) as resp:
            raw = resp.read()
        return json.loads(raw.decode("utf-8", "replace"))

    def post_multipart(self, url, fields, files, timeout=None):
        """files: [(field, filename, bytes, content_type)]"""
        boundary = "----iKuaiMonitor%s" % os.urandom(8).hex()
        out = bytearray()
        for k, v in fields.items():
            out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                    % (boundary, k, v)).encode("utf-8")
        for field, fname, data, ctype in files:
            out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                    "Content-Type: %s\r\n\r\n" % (boundary, field, fname, ctype)).encode("utf-8")
            out += data
            out += b"\r\n"
        out += ("--%s--\r\n" % boundary).encode("utf-8")
        req = urllib.request.Request(url, data=bytes(out), method="POST")
        req.add_header("Content-Type", "multipart/form-data; boundary=%s" % boundary)
        req.add_header("User-Agent", UA)
        with self.opener.open(req, timeout=timeout or self.timeout) as resp:
            raw = resp.read()
        return json.loads(raw.decode("utf-8", "replace"))
