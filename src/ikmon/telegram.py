#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Telegram Bot 客户端。
"""

import os

from .http import HttpClient


class Telegram:
    API = "https://api.telegram.org"

    def __init__(self, conf):
        self.conf = conf
        self.http = HttpClient(timeout=conf["tg_timeout"], proxy=conf["tg_proxy"])

    def _url(self, method):
        return "%s/bot%s/%s" % (self.API, self.conf["tg_token"], method)

    def _check(self, resp):
        if not isinstance(resp, dict) or not resp.get("ok"):
            desc = ""
            if isinstance(resp, dict):
                desc = resp.get("description", "")
            raise RuntimeError("Telegram 接口返回失败: %s" % (desc or resp))
        return resp

    def send_message(self, text, parse_mode="HTML"):
        fields = {"chat_id": self.conf["tg_chat_id"], "text": text,
                  "disable_web_page_preview": "true"}
        if parse_mode:
            fields["parse_mode"] = parse_mode
        return self._check(self.http.post_multipart(self._url("sendMessage"), fields, []))

    def send_photo(self, path, caption=""):
        with open(path, "rb") as fh:
            data = fh.read()
        fields = {"chat_id": self.conf["tg_chat_id"]}
        if caption:
            fields["caption"] = caption
            fields["parse_mode"] = "HTML"
        files = [("photo", os.path.basename(path), data, "application/png")]
        return self._check(self.http.post_multipart(self._url("sendPhoto"), fields, files))

    def get_updates(self):
        resp = self.http.post_multipart(self._url("getUpdates"), {"timeout": "0"}, [])
        return resp.get("result", []) if isinstance(resp, dict) else []
