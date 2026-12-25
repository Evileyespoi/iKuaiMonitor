#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多通道通知分发器（Notifier）。

除 Telegram 外，还支持一批常见推送通道（Server酱 / Bark / 钉钉 / 企业微信 /
PushPlus / Gotify / PushDeer / 飞书 / Ntfy / wxPusher / SMTP / 自定义 Webhook 等）。
所有通道都在 [notify] 段配置，默认关闭——只有填入对应 key/token 才启用。
每条消息会依次尝试所有已启用通道；任一通道失败只记录日志，不影响其它通道。
折线图 PNG 对支持图片的通道也一并推送（或退化为图注文本）。
"""

import base64
import hashlib
import json
import logging
import time
import urllib.parse
import urllib.request

from .constants import UA

log = logging.getLogger("iKuaiMonitor")


def _strip_html(text):
    """把 Telegram HTML 标记去掉，便于终端直接查看效果与其它通道纯文本推送。"""
    return (text.replace("<b>", "").replace("</b>", "")
                .replace("<i>", "").replace("</i>", "")
                .replace("&lt;", "<").replace("&gt;", ">")
                .replace("&amp;", "&"))


class Notifier:
    """把一条通知广播到所有已启用的推送通道。"""

    def __init__(self, conf, telegram=None):
        self.conf = conf
        self.tg = telegram
        self._channels_cache = None

    # -- 已启用通道列表（惰性计算，结果缓存：配置加载后不再变化） ------
    def _channels(self):
        if self._channels_cache is not None:
            return self._channels_cache
        c = self.conf
        out = []
        if c.get("push_key"):
            out.append("serverchan")
        if c.get("bark_push"):
            out.append("bark")
        if c.get("dd_bot_token"):
            out.append("dingtalk")
        if c.get("qywx_key") or c.get("qywx_am"):
            out.append("wecom")
        if c.get("igot_push_key"):
            out.append("igot")
        if c.get("push_plus_token"):
            out.append("pushplus")
        if c.get("we_plus_bot_token"):
            out.append("weplus")
        if c.get("gobot_url"):
            out.append("gobot")
        if c.get("gotify_url") and c.get("gotify_token"):
            out.append("gotify")
        if c.get("deer_key"):
            out.append("pushdeer")
        if c.get("chat_url") and c.get("chat_token"):
            out.append("synologychat")
        if c.get("aibotk_key"):
            out.append("aibotk")
        if c.get("chronocat_url"):
            out.append("chronocat")
        if c.get("smtp_server") and c.get("smtp_email"):
            out.append("smtp")
        if c.get("pushme_key"):
            out.append("pushme")
        if c.get("fskey"):
            out.append("feishu")
        if c.get("qmsg_key"):
            out.append("qmsg")
        if c.get("ntfy_topic"):
            out.append("ntfy")
        if c.get("wxpusher_app_token"):
            out.append("wxpusher")
        if c.get("webhook_url"):
            out.append("webhook")
        self._channels_cache = out
        return out

    def enabled_channels(self):
        return self._channels()

    # -- 对外接口 ---------------------------------------------------------
    def send_message(self, text):
        """发送纯文本（告警、日报、测试）。Telegram 优先，再广播其它通道。"""
        plain = _strip_html(text)
        results = {}
        if self.tg is not None:
            try:
                self.tg.send_message(text)
                results["telegram"] = True
            except Exception as exc:
                results["telegram"] = False
                log.error("Telegram 发送失败: %s", exc)
        for ch in self._channels():
            try:
                ok = getattr(self, "_send_%s" % ch)(plain)
                results[ch] = ok
            except Exception as exc:
                results[ch] = False
                log.error("通知通道 %s 发送失败: %s", ch, exc)
        return results

    def send_photo(self, path, caption=""):
        """发送折线图 PNG + 图注。Telegram 发图；其它通道发图注文本。"""
        plain_cap = _strip_html(caption)
        results = {}
        if self.tg is not None:
            try:
                self.tg.send_photo(path, caption)
                results["telegram"] = True
            except Exception as exc:
                results["telegram"] = False
                log.error("Telegram 发送图片失败: %s", exc)
        for ch in self._channels():
            try:
                ok = getattr(self, "_send_%s" % ch)(plain_cap)
                results[ch] = ok
            except Exception as exc:
                results[ch] = False
                log.error("通知通道 %s 发送图注失败: %s", ch, exc)
        return results

    # -- 各通道实现（全部用标准库 urllib，不引入第三方依赖） -------------
    def _post(self, url, payload=None, headers=None, data=None, timeout=15):
        """通用 POST，返回解析后的 JSON 或 None。"""
        body = None
        if data is not None:
            body = data.encode("utf-8")
        elif payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("User-Agent", UA)
        if payload is not None and data is None:
            req.add_header("Content-Type", "application/json;charset=UTF-8")
        if headers:
            for k, v in headers.items():
                req.add_header(k, v)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return raw.decode("utf-8", "replace")

    # 1. Server酱 (https://sct.ftqq.com)
    def _send_serverchan(self, text):
        r = self._post("https://sctapi.ftqq.com/%s.send" % self.conf["push_key"],
                       payload={"title": "iKuaiMonitor", "desp": text})
        return bool(r) and (isinstance(r, str) or r.get("code") == 0)

    # 2. Bark
    def _send_bark(self, text):
        server = self.conf.get("bark_server") or "https://api.day.app"
        url = "%s/%s" % (server.rstrip("/"), self.conf["bark_push"])
        payload = {"title": "iKuaiMonitor", "body": text}
        if self.conf.get("bark_icon"):
            payload["icon"] = self.conf["bark_icon"]
        if self.conf.get("bark_sound"):
            payload["sound"] = self.conf["bark_sound"]
        if self.conf.get("bark_group"):
            payload["group"] = self.conf["bark_group"]
        r = self._post(url, payload=payload)
        return bool(r) and r.get("code") == 200

    # 3. 钉钉机器人（加签）
    def _send_dingtalk(self, text):
        token = self.conf["dd_bot_token"]
        secret = self.conf.get("dd_bot_secret") or ""
        url = "https://oapi.dingtalk.com/robot/send?access_token=%s" % token
        payload = {"msgtype": "text", "text": {"content": text}}
        if secret:
            import hmac as _hmac
            ts = str(int(time.time() * 1000))
            string_to_sign = "%s\n%s" % (ts, secret)
            sign = _hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"),
                             hashlib.sha256).digest()
            sign = urllib.parse.quote_plus(base64.b64encode(sign))
            url = "%s&timestamp=%s&sign=%s" % (url, ts, sign)
        r = self._post(url, payload=payload)
        return bool(r) and r.get("errcode") == 0

    # 4. 企业微信机器人 / 应用
    def _send_wecom(self, text):
        if self.conf.get("qywx_key"):
            r = self._post(
                "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=%s" % self.conf["qywx_key"],
                payload={"msgtype": "text", "text": {"content": text}})
            return bool(r) and r.get("errcode") == 0
        return False

    # 5. iGot 聚合
    def _send_igot(self, text):
        r = self._post("https://push.hellyw.com/%s" % self.conf["igot_push_key"],
                       payload={"title": "iKuaiMonitor", "content": text})
        return bool(r) and r.get("ret") == 0

    # 6. PushPlus
    def _send_pushplus(self, text):
        payload = {"token": self.conf["push_plus_token"], "title": "iKuaiMonitor",
                   "content": text, "template": self.conf.get("push_plus_template") or "html"}
        if self.conf.get("push_plus_topic"):
            payload["topic"] = self.conf["push_plus_topic"]
        if self.conf.get("push_plus_channel"):
            payload["channel"] = self.conf["push_plus_channel"]
        r = self._post("https://www.pushplus.plus/send", payload=payload)
        return bool(r) and r.get("code") == 200

    # 7. 微加机器人
    def _send_weplus(self, text):
        payload = {"token": self.conf["we_plus_bot_token"], "title": "iKuaiMonitor",
                   "content": text, "version": self.conf.get("we_plus_bot_version") or "pro"}
        if self.conf.get("we_plus_bot_receiver"):
            payload["receiver"] = self.conf["we_plus_bot_receiver"]
        r = self._post("http://www.weplusbot.com/send", payload=payload)
        return bool(r) and (r.get("code") == 200 or r.get("ret") == 200 or r.get("ok"))

    # 8. go-cqhttp
    def _send_gobot(self, text):
        url = self.conf["gobot_url"]
        payload = {"message": text}
        if self.conf.get("gobot_token"):
            url = "%s%saccess_token=%s" % (url, "&" if "?" in url else "?", self.conf["gobot_token"])
        if self.conf.get("gobot_qq"):
            payload["user_id" if "/send_private_msg" in url else "group_id"] = self.conf["gobot_qq"]
        r = self._post(url, payload=payload)
        return bool(r) and r.get("status") == "ok"

    # 9. Gotify
    def _send_gotify(self, text):
        url = "%s/message?token=%s" % (self.conf["gotify_url"].rstrip("/"), self.conf["gotify_token"])
        payload = {"title": "iKuaiMonitor", "message": text,
                   "priority": int(self.conf.get("gotify_priority") or 0)}
        r = self._post(url, payload=payload)
        return isinstance(r, dict) and "id" in r

    # 10. PushDeer
    def _send_pushdeer(self, text):
        r = self._post("https://api2.pushdeer.com/message/push",
                       payload={"pushkey": self.conf["deer_key"], "text": text})
        return bool(r)

    # 11. Synology Chat
    def _send_synologychat(self, text):
        url = "%s%spayload=%s" % (self.conf["chat_url"],
                                  "&" if "?" in self.conf["chat_url"] else "?",
                                  urllib.parse.quote(json.dumps({"text": text})))
        r = self._post(url)
        return bool(r)

    # 12. 智能微秘书 aibotk
    def _send_aibotk(self, text):
        payload = {"apiKey": self.conf["aibotk_key"], "type": self.conf.get("aibotk_type") or "",
                   "name": self.conf.get("aibotk_name") or "", "message": text}
        r = self._post("http://wechat.aibotk.com/openapi/v1/chat", payload=payload)
        return bool(r)

    # 13. CHRONOCAT
    def _send_chronocat(self, text):
        url = self.conf["chronocat_url"].rstrip("/")
        for qq in (self.conf.get("chronocat_qq") or "").split(";"):
            qq = qq.strip()
            if not qq:
                continue
            if qq.startswith("user_id=") or qq.startswith("group_id="):
                ep = "/api/message/send"
            else:
                continue
            key, val = qq.split("=", 1)
            payload = {key: val, "message": [{"type": "text", "data": {"text": text}}]}
            headers = {}
            if self.conf.get("chronocat_token"):
                headers["Authorization"] = "Bearer %s" % self.conf["chronocat_token"]
            self._post(url + ep, payload=payload, headers=headers)
        return True

    # 14. SMTP 邮件（用标准库 smtplib）
    def _send_smtp(self, text):
        import smtplib
        from email.mime.text import MIMEText
        from email.header import Header
        server = self.conf["smtp_server"]
        port = 465 if self.conf.get("smtp_ssl") else 25
        msg = MIMEText(text, "plain", "utf-8")
        msg["Subject"] = Header("iKuaiMonitor 通知", "utf-8")
        msg["From"] = self.conf["smtp_email"]
        msg["To"] = self.conf["smtp_email"]
        if self.conf.get("smtp_ssl"):
            smtp = smtplib.SMTP_SSL(server, 465, timeout=15)
        else:
            smtp = smtplib.SMTP(server, port, timeout=15)
        try:
            if self.conf.get("smtp_password"):
                smtp.login(self.conf["smtp_email"], self.conf["smtp_password"])
            smtp.sendmail(self.conf["smtp_email"], [self.conf["smtp_email"]], msg.as_string())
        finally:
            smtp.quit()
        return True

    # 15. PushMe
    def _send_pushme(self, text):
        url = self.conf.get("pushme_url") or "https://push.i-i.me"
        r = self._post(url.rstrip("/") + "/%s" % self.conf["pushme_key"],
                       payload={"title": "iKuaiMonitor", "content": text})
        return bool(r)

    # 16. 飞书机器人
    def _send_feishu(self, text):
        r = self._post("https://open.feishu.cn/open-apis/bot/v2/hook/%s" % self.conf["fskey"],
                       payload={"msg_type": "text", "content": {"text": text}})
        return bool(r) and r.get("code") == 0

    # 17. Qmsg酱
    def _send_qmsg(self, text):
        url = "https://qmsg.zendee.cn/%s/%s" % (self.conf.get("qmsg_type") or "send",
                                                self.conf["qmsg_key"])
        r = self._post(url, payload={"msg": text})
        return bool(r)

    # 18. Ntfy
    def _send_ntfy(self, text):
        url = "%s/%s" % (self.conf["ntfy_url"].rstrip("/"), self.conf["ntfy_topic"])
        headers = {"Priority": self.conf.get("ntfy_priority") or "3"}
        if self.conf.get("ntfy_token"):
            headers["Authorization"] = "Bearer %s" % self.conf["ntfy_token"]
        r = self._post(url, data=text, headers=headers)
        return r is not None

    # 19. wxPusher
    def _send_wxpusher(self, text):
        payload = {"appToken": self.conf["wxpusher_app_token"], "content": text,
                   "contentType": 1, "summary": "iKuaiMonitor"}
        if self.conf.get("wxpusher_topic_ids"):
            payload["topicIds"] = [x for x in self.conf["wxpusher_topic_ids"].split(";") if x]
        if self.conf.get("wxpusher_uids"):
            payload["uids"] = [x for x in self.conf["wxpusher_uids"].split(";") if x]
        r = self._post("https://wxpusher.zjiecode.com/api/send/message", payload=payload)
        return bool(r) and r.get("code") == 1000

    # 20. 自定义 Webhook
    def _send_webhook(self, text):
        url = self.conf["webhook_url"]
        method = (self.conf.get("webhook_method") or "POST").upper()
        ctype = self.conf.get("webhook_content_type") or "application/json"
        headers = {}
        for line in (self.conf.get("webhook_headers") or "").splitlines():
            line = line.strip()
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip()] = v.strip()
        body = self.conf.get("webhook_body") or ""
        if not body:
            body = json.dumps({"text": text}, ensure_ascii=False)
        else:
            body = body.replace("{{text}}", text)
        data = body.encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("User-Agent", UA)
        req.add_header("Content-Type", ctype)
        for k, v in headers.items():
            req.add_header(k, v)
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        return True
