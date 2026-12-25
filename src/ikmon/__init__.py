#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ikmon —— 爱快 (iKuai) 终端流量监控包。

模块化拆分后的统一入口：对外 `import ikmon` 即可访问所有子模块导出的
符号，等价于旧版单文件 `iKuaiMonitor.py` 暴露的全局命名空间。
这样 chatid.py 与测试脚本只需改一行 import 即可无缝迁移。

子模块：
  constants    全局常量、纯工具函数（格式化/数值解析）
  config       配置解析、目录拓扑、日志初始化、密码写入
  http         HTTP 客户端（禁用代理/SSL 配置）
  ikuai        爱快路由器客户端（登录/调用/终端解析）
  telegram     Telegram Bot 客户端
  notifier     多通道通知分发器（21 类推送通道）
  storage      状态 JSON + 采样 CSV 存取
  chart        纯标准库 PNG 折线图渲染
  monitor      监控主体（采样/告警/图表/报告调度）
  cli          命令行入口
"""

from . import constants as _constants
from .constants import *          # noqa: F401,F403
from . import config as _config
from .config import *             # noqa: F401,F403
from . import http as _http
from .http import *               # noqa: F401,F403
from . import ikuai as _ikuai
from .ikuai import *              # noqa: F401,F403
from . import telegram as _telegram
from .telegram import *           # noqa: F401,F403
from . import notifier as _notifier
from .notifier import *           # noqa: F401,F403
from . import storage as _storage
from .storage import *            # noqa: F401,F403
from . import chart as _chart
from .chart import *              # noqa: F401,F403
from . import monitor as _monitor
from .monitor import *            # noqa: F401,F403
from . import cli as _cli
from .cli import *                # noqa: F401,F403

VERSION = _constants.VERSION

__all__ = ["VERSION"]
