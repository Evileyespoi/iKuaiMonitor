#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
iKuaiMonitor —— 爱快 (iKuai) 终端流量监控 + Telegram 通知。

本文件是命令行入口（薄封装），真正逻辑位于 src/ikmon/ 包内。
模块化拆分后，等价于旧版单文件 iKuaiMonitor.py 的全部能力。

命令行：
  iKuaiMonitor.py                前台常驻运行
  iKuaiMonitor.py --once         跑一轮采样后退出（便于排障）
  iKuaiMonitor.py --probe        打印爱快 monitor_lanip 原始 JSON 与解析摘要
  iKuaiMonitor.py --test-telegram 发一条测试消息，验证 token/chat_id/代理
  iKuaiMonitor.py --chart-now    立即画图并发送
  iKuaiMonitor.py --report-now   立即发送报告
  iKuaiMonitor.py --simulate     模拟预览三种消息模板（假数据，不发送）
"""

import os
import sys

# 让 `import iKuaiMonitor`（旧文件名）与 `import ikmon`（新包名）等价，
# 测试与 chatid.py 可无缝迁移。
_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(_HERE, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from ikmon.cli import main  # noqa: E402


if __name__ == "__main__":
    sys.exit(main())
