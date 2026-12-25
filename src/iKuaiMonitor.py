#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
向后兼容别名模块：让 `import iKuaiMonitor` 等价于 `import ikmon`。

旧版是单文件 iKuaiMonitor.py，测试脚本（selftest.py / regress.py / chatid.py）
用 `import iKuaiMonitor` 引用全局符号。拆分后这些符号都搬进了 ikmon 包，
本文件仅做一次 re-export，保证旧引用零改动即可运行。
"""

from ikmon import *  # noqa: F401,F403
from ikmon import (  # noqa: F401
    VERSION, log,
    load_config, set_process_timezone, setup_logging, write_password,
    logs_dir, log_subdir, charts_dir, ensure_data_dir,
    prune_old_logs, log_event, log_message,
    HttpClient, AuthError, IkuaiClient, Telegram, Notifier,
    load_state, save_state, flush_state, ip_state, append_samples,
    load_recent_samples, prune_samples, state_path, samples_path,
    IP_STATE_DEFAULTS, render_chart, Monitor,
)
from ikmon.storage import _trim_alert_hours  # noqa: F401
from ikmon.constants import (  # noqa: F401
    TG_MAX_TEXT, RETRY_BACKOFF_BASE, RETRY_BACKOFF_MAX, STATE_WRITE_INTERVAL,
    ALERT_HOURS_KEEP, UA,
    fmt_bytes, fmt_rate, fmt_bytes_ik, fmt_rate_kb_only, fmt_rate_ik,
    fmt_uptime, uptime_seconds, fmt_rate_short, fmt_date_cn, fmt_md_cn,
    fmt_time_cn, fmt_datetime_cn, fmt_stamp_cn, fmt_threshold,
    parse_rate_value, parse_size_value, _safe_int, _safe_float, pick,
    _fmt_window, split_message, tz_of, display_name,
)
from ikmon.ikuai import AuthError as _AuthError  # noqa: F401

# 旧单文件在模块顶层 `from datetime import datetime` / `import time` 等，
# 测试脚本（selftest.py）会直接访问 `iKuaiMonitor.datetime` 这类模块属性，
# 这里原样暴露，保证零改动兼容。
import time as time  # noqa: F401
from datetime import datetime as datetime  # noqa: F401
from datetime import timedelta as timedelta  # noqa: F401
from datetime import timezone as timezone  # noqa: F401
