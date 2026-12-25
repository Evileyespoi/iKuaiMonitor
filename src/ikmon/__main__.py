#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""支持 `python3 -m ikmon` 运行。"""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
