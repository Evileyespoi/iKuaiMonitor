#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
获取 Telegram chat_id。

用法：
  1. 先把 bot token 填入 config.ini 的 [telegram] token
  2. 用手机或 Telegram 客户端给你的 bot 发一条消息（随便什么内容）
  3. 运行：  python3 chatid.py --config /etc/iKuaiMonitor/config.ini
  4. 终端会打印 chat_id，把它填回 config.ini 的 chat_id 即可

注意：bot 必须先收到过一条消息，getUpdates 才有数据。
如果之前拉取过 update，需要先调 getUpdates?offset 消费掉，
本脚本会自动处理（打印最近 24 小时内所有可用会话）。
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from iKuaiMonitor import load_config, Telegram  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="获取 Telegram chat_id")
    ap.add_argument("--config", default="/etc/iKuaiMonitor/config.ini")
    args = ap.parse_args()

    conf = load_config(args.config)
    if not conf["tg_token"] or conf["tg_token"] == "CHANGE_ME":
        print("错误: 请先在 %s 的 [telegram] token 填入 BotFather 给的 token" % args.config)
        return 1

    tg = Telegram(conf)
    print("正在查询 getUpdates ...")
    try:
        updates = tg.get_updates()
    except Exception as exc:
        print("查询失败: %s" % exc)
        print("\n排查建议：")
        print("  1. token 是否填错")
        print("  2. 国内网络是否需要代理 -> 在 config.ini 的 [telegram] proxy 填写")
        print("  3. 是否已给 bot 发过消息")
        return 1

    if not updates:
        print("\n没有找到任何消息。")
        print("请先给 bot 发一条消息，然后重新运行本脚本。")
        return 1

    print("\n找到 %d 条消息，候选会话如下：\n" % len(updates))
    seen = {}
    for upd in updates:
        for key in ("message", "edited_message", "channel_post"):
            msg = upd.get(key)
            if not isinstance(msg, dict):
                continue
            chat = msg.get("chat") or {}
            cid = chat.get("id")
            if cid is None:
                continue
            title = chat.get("title") or chat.get("username") or chat.get("first_name") or "?"
            kind = chat.get("type", "?")
            if cid not in seen:
                seen[cid] = (kind, title, msg.get("date"))
            print("chat_id=%-14s type=%-8s name=%s" % (cid, kind, title))

    if not seen:
        print("更新里没有可用的 chat_id")
        return 1

    print("\n个人对话用正数，群组/频道用负数。把目标 chat_id 填入 config.ini 的 [telegram] chat_id。")
    print("若同时有多个候选，通常选你刚发消息的那个（时间最近）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
