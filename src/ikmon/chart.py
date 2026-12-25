#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PNG 折线图（纯标准库实现，zlib + struct 手写 PNG chunk）。

零第三方依赖，不装 matplotlib —— Alpine 上只需 apk add python3。
"""

import math
import struct
import zlib
from datetime import datetime

from .constants import fmt_rate_short, tz_of

# 5x7 点阵 ASCII 字体，每字符 5 列，每列一个字节（bit0 = 最上一行）
FONT5x7 = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00), "!": (0x00, 0x00, 0x5F, 0x00, 0x00),
    "#": (0x14, 0x7F, 0x14, 0x7F, 0x14), "$": (0x24, 0x2A, 0x7F, 0x2A, 0x12),
    "%": (0x23, 0x13, 0x08, 0x64, 0x62), "&": (0x36, 0x49, 0x55, 0x22, 0x50),
    "'": (0x00, 0x05, 0x03, 0x00, 0x00), "(": (0x00, 0x1C, 0x22, 0x41, 0x00),
    ")": (0x00, 0x41, 0x22, 0x1C, 0x00), "*": (0x14, 0x08, 0x3E, 0x08, 0x14),
    "+": (0x08, 0x08, 0x3E, 0x08, 0x08), ",": (0x00, 0x50, 0x30, 0x00, 0x00),
    "-": (0x08, 0x08, 0x08, 0x08, 0x08), ".": (0x00, 0x60, 0x60, 0x00, 0x00),
    "/": (0x20, 0x10, 0x08, 0x04, 0x02), "0": (0x3E, 0x51, 0x49, 0x45, 0x3E),
    "1": (0x00, 0x42, 0x7F, 0x40, 0x00), "2": (0x42, 0x61, 0x51, 0x49, 0x46),
    "3": (0x21, 0x41, 0x45, 0x4B, 0x31), "4": (0x18, 0x14, 0x12, 0x7F, 0x10),
    "5": (0x27, 0x45, 0x45, 0x45, 0x39), "6": (0x3C, 0x4A, 0x49, 0x49, 0x30),
    "7": (0x01, 0x71, 0x09, 0x05, 0x03), "8": (0x36, 0x49, 0x49, 0x49, 0x36),
    "9": (0x06, 0x49, 0x49, 0x29, 0x1E), ":": (0x00, 0x36, 0x36, 0x00, 0x00),
    ";": (0x00, 0x56, 0x36, 0x00, 0x00), "<": (0x08, 0x14, 0x22, 0x41, 0x00),
    "=": (0x14, 0x14, 0x14, 0x14, 0x14), ">": (0x00, 0x41, 0x22, 0x14, 0x08),
    "?": (0x02, 0x01, 0x51, 0x09, 0x06), "@": (0x32, 0x49, 0x79, 0x41, 0x3E),
    "A": (0x7E, 0x11, 0x11, 0x11, 0x7E), "B": (0x7F, 0x49, 0x49, 0x49, 0x36),
    "C": (0x3E, 0x41, 0x41, 0x41, 0x22), "D": (0x7F, 0x41, 0x41, 0x22, 0x1C),
    "E": (0x7F, 0x49, 0x49, 0x49, 0x41), "F": (0x7F, 0x09, 0x09, 0x09, 0x01),
    "G": (0x3E, 0x41, 0x49, 0x49, 0x7A), "H": (0x7F, 0x08, 0x08, 0x08, 0x7F),
    "I": (0x00, 0x41, 0x7F, 0x41, 0x00), "J": (0x20, 0x40, 0x41, 0x3F, 0x01),
    "K": (0x7F, 0x08, 0x14, 0x22, 0x41), "L": (0x7F, 0x40, 0x40, 0x40, 0x40),
    "M": (0x7F, 0x02, 0x0C, 0x02, 0x7F), "N": (0x7F, 0x04, 0x08, 0x10, 0x7F),
    "O": (0x3E, 0x41, 0x41, 0x41, 0x3E), "P": (0x7F, 0x09, 0x09, 0x09, 0x06),
    "Q": (0x3E, 0x41, 0x51, 0x21, 0x5E), "R": (0x7F, 0x09, 0x19, 0x29, 0x46),
    "S": (0x46, 0x49, 0x49, 0x49, 0x31), "T": (0x01, 0x01, 0x7F, 0x01, 0x01),
    "U": (0x3F, 0x20, 0x20, 0x20, 0x3F), "V": (0x1F, 0x20, 0x40, 0x20, 0x1F),
    "W": (0x7F, 0x20, 0x18, 0x20, 0x7F), "X": (0x63, 0x14, 0x08, 0x14, 0x63),
    "Y": (0x03, 0x04, 0x78, 0x04, 0x03), "Z": (0x61, 0x51, 0x49, 0x45, 0x43),
    "[": (0x00, 0x7F, 0x41, 0x41, 0x00), "]": (0x00, 0x41, 0x41, 0x7F, 0x00),
    "_": (0x40, 0x40, 0x40, 0x40, 0x40), "|": (0x00, 0x00, 0x77, 0x00, 0x00),
}

WHITE = (255, 255, 255)
PLOT_BG = (247, 249, 252)
GRID = (222, 228, 236)
AXIS = (110, 120, 135)
TEXT = (35, 42, 55)
MUTED = (130, 140, 155)
UP_COLOR = (222, 92, 66)      # 上行 - 红
DOWN_COLOR = (52, 130, 220)   # 下行 - 蓝
THR_COLOR = (245, 158, 11)    # 阈值线 - 橙


class Canvas:
    def __init__(self, width, height, bg=WHITE):
        self.w = width
        self.h = height
        self.buf = bytearray(bytes(bg) * (width * height))

    def px(self, x, y, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i:i + 3] = bytes(color)

    def rect(self, x0, y0, x1, y1, color):
        # 按整行切片填充，避免逐像素三次切片带来的 Python 循环开销。
        # 大尺寸图表（1600x900）下，这是渲染耗时的主要来源。
        xs = max(0, x0)
        xe = min(self.w, x1)
        if xs >= xe:
            return
        row = bytes(color) * (xe - xs)
        for y in range(max(0, y0), min(self.h, y1)):
            base = (y * self.w + xs) * 3
            self.buf[base:base + len(row)] = row

    def hline(self, x0, x1, y, color, dash=0):
        for x in range(max(0, x0), min(self.w, x1)):
            if dash and ((x // dash) % 2):
                continue
            self.px(x, y, color)

    def vline(self, x, y0, y1, color):
        for y in range(max(0, y0), min(self.h, y1)):
            self.px(x, y, color)

    def line(self, x0, y0, x1, y1, color, thickness=1):
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        while True:
            if thickness <= 1:
                self.px(x0, y0, color)
            else:
                r = thickness // 2
                self.rect(x0 - r, y0 - r, x0 + r + 1, y0 + r + 1, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy

    def text(self, x, y, s, color, scale=1):
        cx = x
        for ch in s.upper():
            glyph = FONT5x7.get(ch)
            if glyph is None:
                glyph = FONT5x7.get(" ")
            for col, bits in enumerate(glyph):
                for row in range(7):
                    if bits & (1 << row):
                        if scale == 1:
                            self.px(cx + col, y + row, color)
                        else:
                            self.rect(cx + col * scale, y + row * scale,
                                      cx + (col + 1) * scale, y + (row + 1) * scale, color)
            cx += 6 * scale
        return cx

    def text_width(self, s, scale=1):
        return len(s) * 6 * scale

    def png(self):
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)              # filter type 0 (None)
            raw += self.buf[y * stride:(y + 1) * stride]
        comp = zlib.compress(bytes(raw), 6)

        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        return (b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", comp)
                + chunk(b"IEND", b""))


def nice_ceil(v):
    if v <= 0:
        return 1.0
    exp = math.floor(math.log10(v))
    frac = v / (10 ** exp)
    if frac <= 1:
        n = 1
    elif frac <= 2:
        n = 2
    elif frac <= 2.5:
        n = 2.5
    elif frac <= 5:
        n = 5
    else:
        n = 10
    return n * (10 ** exp)


def render_chart(samples, title, subtitles, threshold_bytes, width, height, tz_offset=8, scale=1):
    """samples: [(ts, up_bytes_s, down_bytes_s)] 升序。返回 PNG bytes。

    subtitles: 副标题行列表（ASCII，图内字模仅支持 ASCII）
    scale: 字体与边距等比缩放系数（整数）。
    """
    scale = max(1, int(scale))
    cv = Canvas(width, height)
    ml, mr, mt, mb = 78 * scale, 24 * scale, 92 * scale, 52 * scale
    px0, py0 = ml, mt
    px1, py1 = width - mr, height - mb
    pw, ph = px1 - px0, py1 - py0

    cv.rect(px0, py0, px1, py1, PLOT_BG)

    vals = []
    for _, up, down in samples:
        vals.append(up / 1024.0)
        vals.append(down / 1024.0)
    if threshold_bytes:
        vals.append(threshold_bytes / 1024.0)
    ymax = nice_ceil(max(vals) * 1.18) if vals else 100.0
    if ymax <= 0:
        ymax = 100.0

    if not samples:
        cv.text(px0 + 20 * scale, py0 + ph // 2, "NO DATA", MUTED, 2 * scale)
        cv.text(ml - 62 * scale, 14 * scale, title, TEXT, 2 * scale)
        return cv.png()

    t_min = samples[0][0]
    t_max = samples[-1][0]
    if t_max <= t_min:
        t_max = t_min + 1

    def X(ts):
        return px0 + int((ts - t_min) / (t_max - t_min) * pw)

    def Y(kbs):
        return py1 - int(kbs / ymax * ph)

    # 网格 + Y 轴刻度（统一 KB/s）
    for i in range(6):
        val = ymax * i / 5.0
        y = Y(val)
        cv.hline(px0, px1, y, GRID)
        lbl = fmt_rate_short(val * 1024)
        cv.text(px0 - 8 * scale - cv.text_width(lbl, scale), y - 3 * scale, lbl, MUTED, scale)
    cv.text(px0 + 2 * scale, py0 - 13 * scale, "KB/S", MUTED, scale)

    # 阈值线
    if threshold_bytes:
        ty = Y(threshold_bytes / 1024.0)
        if py0 <= ty <= py1:
            cv.hline(px0, px1, ty, THR_COLOR, dash=6 * scale)
            lbl = "THRESHOLD %s" % fmt_rate_short(threshold_bytes)
            cv.text(px1 - cv.text_width(lbl, scale) - 6 * scale, ty - 12 * scale, lbl, THR_COLOR, scale)

    # 曲线
    up_pts, down_pts = [], []
    for ts, up, down in samples:
        up_pts.append((X(ts), Y(up / 1024.0)))
        down_pts.append((X(ts), Y(down / 1024.0)))
    for pts, color in ((down_pts, DOWN_COLOR), (up_pts, UP_COLOR)):
        for i in range(len(pts) - 1):
            cv.line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color, thickness=2 * scale)

    # 坐标轴
    cv.hline(px0, px1, py1, AXIS)
    cv.vline(px0, py0, py1, AXIS)

    # X 轴时间刻度
    tz = tz_of({"tz_offset": tz_offset})
    n_x = 5
    for i in range(n_x + 1):
        ts = t_min + (t_max - t_min) * i / n_x
        x = px0 + int(pw * i / n_x)
        if x > px1 - 18 * scale:
            continue
        cv.vline(x, py1, py1 + 4 * scale, AXIS)
        lbl = datetime.fromtimestamp(ts, tz).strftime("%H:%M")
        cv.text(x - cv.text_width(lbl, scale) // 2, py1 + 10 * scale, lbl, MUTED, scale)
    cv.text(px1 - cv.text_width("TIME", scale), py1 + 22 * scale, "TIME", MUTED, scale)

    # 左上角信息区
    cv.text(ml - 62 * scale, 10 * scale, title, TEXT, 2 * scale)
    sy = 32 * scale
    for line in (subtitles or []):
        cv.text(ml - 62 * scale, sy, line, MUTED, scale)
        sy += 12 * scale
    # 图例
    ly = 14 * scale
    cv.rect(px1 - 150 * scale, ly, px1 - 134 * scale, ly + 8 * scale, UP_COLOR)
    cv.text(px1 - 128 * scale, ly, "UP", UP_COLOR, scale)
    cv.rect(px1 - 100 * scale, ly, px1 - 84 * scale, ly + 8 * scale, DOWN_COLOR)
    cv.text(px1 - 78 * scale, ly, "DOWN", DOWN_COLOR, scale)

    return cv.png()
