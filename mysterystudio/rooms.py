"""Procedural flat-illustration rooms (thick outlines, muted palette) for the serial-story mode.

Everything is drawn in "world" units (1296 x 2304, the same space the camera works in) onto a 2x canvas so
close-up shots stay crisp. Geometry is known, so characters always stand on the floor and the camera can
aim at the door, the lamp or the window.
"""
from __future__ import annotations

import cv2
import numpy as np

W, H = 1296, 2304
K = 2                                   # canvas scale
GROUND = 0.86                           # characters' feet (fraction of H)
INK = (22, 18, 20)                      # outline colour (BGR)

DEFAULT_PALETTE = {"wall_a": "#E3BFB8", "wall_b": "#EFD8CB", "floor": "#8C5E41", "accent": "#5C6DB0",
                   "wood": "#6B4A35"}


def _bgr(hexs: str) -> tuple[int, int, int]:
    hexs = hexs.lstrip("#")
    return (int(hexs[4:6], 16), int(hexs[2:4], 16), int(hexs[0:2], 16))


def _mix(c, d, t):
    return tuple(int(c[i] * (1 - t) + d[i] * t) for i in range(3))


class Canvas:
    def __init__(self):
        self.img = np.zeros((H * K, W * K, 3), np.uint8)
        self.ol = 5 * K

    def _p(self, x, y):
        return int(round(x * W * K)), int(round(y * H * K))

    def rect(self, x0, y0, x1, y1, col, ol=True):
        a, b = self._p(x0, y0), self._p(x1, y1)
        cv2.rectangle(self.img, a, b, col, -1)
        if ol:
            cv2.rectangle(self.img, a, b, INK, self.ol, cv2.LINE_AA)

    def ell(self, cx, cy, rx, ry, col, ol=True):
        c = self._p(cx, cy)
        r = (int(rx * W * K), int(ry * H * K))
        cv2.ellipse(self.img, c, r, 0, 0, 360, col, -1, cv2.LINE_AA)
        if ol:
            cv2.ellipse(self.img, c, r, 0, 0, 360, INK, self.ol, cv2.LINE_AA)

    def poly(self, pts, col, ol=True):
        p = np.array([self._p(x, y) for x, y in pts], np.int32)
        cv2.fillPoly(self.img, [p], col, cv2.LINE_AA)
        if ol:
            cv2.polylines(self.img, [p], True, INK, self.ol, cv2.LINE_AA)

    def line(self, x0, y0, x1, y1, col=INK, w=1.0):
        cv2.line(self.img, self._p(x0, y0), self._p(x1, y1), col, max(1, int(self.ol * w)), cv2.LINE_AA)


def _wall_and_floor(c: Canvas, pal, stripes=True, wall_end=0.74):
    a, b = _bgr(pal["wall_a"]), _bgr(pal["wall_b"])
    c.rect(0, 0, 1, wall_end, a, ol=False)
    if stripes:
        n = 16
        for i in range(0, n, 2):
            c.rect(i / n, 0, (i + 1) / n, wall_end, b, ol=False)
    # soft ceiling shade
    shade = np.linspace(0.78, 1.0, int(0.16 * H * K))[:, None, None]
    c.img[:shade.shape[0]] = (c.img[:shade.shape[0]] * shade).astype(np.uint8)
    wood = _bgr(pal["wood"])
    c.rect(0, wall_end - 0.03, 1, wall_end, wood)                       # skirting
    fl = _bgr(pal["floor"])
    c.rect(0, wall_end, 1, 1, fl, ol=False)
    c.line(0, wall_end, 1, wall_end)
    dark = _mix(fl, INK, 0.35)
    for k, y in enumerate((0.795, 0.86, 0.93, 0.995)):
        c.line(0, y, 1, y, dark, 0.5)
        off = 0.07 if k % 2 else 0.0
        for x in np.arange(off, 1.0, 0.22):
            c.line(x, y, x, min(1.0, y + 0.065), dark, 0.5)


def _door(c, pal, x0, x1, top=0.14, bottom=0.74):
    wood = _bgr(pal["wood"])
    c.rect(x0 - 0.012, top - 0.012, x1 + 0.012, bottom, _mix(wood, INK, 0.25))
    c.rect(x0, top, x1, bottom, _mix(wood, (200, 200, 205), 0.30))
    pw, ph = (x1 - x0) * 0.34, (bottom - top) * 0.22
    for ix in (0.12, 0.54):
        for iy in (0.08, 0.42):
            px = x0 + (x1 - x0) * ix
            py = top + (bottom - top) * iy
            c.rect(px, py, px + pw, py + ph, _mix(wood, (200, 200, 205), 0.16))
    c.ell(x1 - (x1 - x0) * 0.12, top + (bottom - top) * 0.52, 0.012, 0.0075, (70, 160, 200))


def _window(c, pal, x0, y0, x1, y1, night=True):
    c.rect(x0 - 0.01, y0 - 0.008, x1 + 0.01, y1 + 0.008, _bgr(pal["wood"]))
    c.rect(x0, y0, x1, y1, (70, 40, 25) if night else (235, 200, 150))
    if night:
        c.ell(x0 + (x1 - x0) * 0.68, y0 + (y1 - y0) * 0.30, 0.03, 0.017, (215, 235, 245), ol=False)
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    c.line(xm, y0, xm, y1, w=1.4)
    c.line(x0, ym, x1, ym, w=1.4)
    cur = _bgr(pal["accent"])
    c.poly([(x0 - 0.012, y0 - 0.02), (x0 + (x1 - x0) * 0.26, y0 - 0.02), (x0 + (x1 - x0) * 0.20, y1 + 0.02),
            (x0 - 0.012, y1 + 0.02)], cur)
    c.poly([(x1 + 0.012, y0 - 0.02), (x1 - (x1 - x0) * 0.26, y0 - 0.02), (x1 - (x1 - x0) * 0.20, y1 + 0.02),
            (x1 + 0.012, y1 + 0.02)], cur)


def _lamp(c, x, y_base, pal):
    c.rect(x - 0.012, y_base - 0.05, x + 0.012, y_base, _bgr(pal["wood"]))
    c.poly([(x - 0.045, y_base - 0.05), (x + 0.045, y_base - 0.05), (x + 0.028, y_base - 0.105),
            (x - 0.028, y_base - 0.105)], (170, 220, 245))
    return (x, y_base - 0.08)


def _shelf(c, pal, x0, y0, x1, y1, seed):
    rng = np.random.default_rng(seed)
    wood = _bgr(pal["wood"])
    c.rect(x0, y0, x1, y1, _mix(wood, INK, 0.2))
    n = 4
    sh = (y1 - y0) / n
    cols = [(60, 80, 180), (90, 150, 90), (170, 110, 70), (80, 170, 200), (150, 80, 120), (200, 190, 150)]
    for r in range(n):
        top = y0 + r * sh
        c.rect(x0 + 0.008, top + 0.008, x1 - 0.008, top + sh - 0.004, _mix(wood, (30, 30, 30), 0.35), ol=False)
        x = x0 + 0.014
        while x < x1 - 0.03:
            bw = float(rng.uniform(0.012, 0.024))
            bh = float(rng.uniform(0.55, 0.88)) * (sh - 0.012)
            if r == 0 and x < x0 + 0.05:
                c.poly([(x, top + sh - 0.008), (x + 0.032, top + sh - 0.008), (x + 0.026, top + sh - 0.04),
                        (x + 0.006, top + sh - 0.04)], (60, 190, 235))        # trophy
                c.ell(x + 0.016, top + sh - 0.05, 0.015, 0.008, (60, 190, 235))
                x += 0.045
                continue
            c.rect(x, top + sh - 0.008 - bh, x + bw, top + sh - 0.008, cols[int(rng.integers(0, len(cols)))])
            x += bw + 0.002


def _bed(c, pal, x0, y0, x1, y1):
    wood = _bgr(pal["wood"])
    n = 9
    for i in range(n):                                                    # headboard rails
        x = x0 + (x1 - x0) * 0.04 + i * (x1 - x0) * 0.1
        c.rect(x, y0 - 0.07, x + 0.012, y0 + 0.03, (225, 225, 230))
    c.rect(x0, y0 - 0.075, x1, y0 - 0.058, (225, 225, 230))
    c.rect(x0, y0 + 0.02, x1, y1, _mix(wood, (235, 235, 240), 0.2))      # frame
    c.ell(x0 + (x1 - x0) * 0.22, y0 + 0.01, 0.1, 0.022, (245, 240, 235))  # pillow
    qa, qb = _bgr(pal["accent"]), (170, 200, 235)
    cols = [qa, qb, (160, 190, 140), (200, 170, 190)]
    qy0 = y0 + 0.045
    cw = (x1 - x0) / 8
    rows = 3
    rh = (y1 - qy0 - 0.012) / rows
    for r in range(rows):
        for q in range(8):
            c.rect(x0 + q * cw, qy0 + r * rh, x0 + (q + 1) * cw, qy0 + (r + 1) * rh, cols[(q + r) % 4], ol=False)
    c.rect(x0, qy0, x1, y1 - 0.012, INK, ol=False) if False else None
    c.rect(x0, qy0, x1, y1 - 0.012, (0, 0, 0), ol=False) if False else None
    cv2.rectangle(c.img, c._p(x0, qy0), c._p(x1, y1 - 0.012), INK, c.ol, cv2.LINE_AA)


def _frame_pic(c, pal, x, y, w, h, col):
    c.rect(x, y, x + w, y + h, _bgr(pal["wood"]))
    c.rect(x + w * 0.1, y + h * 0.08, x + w * 0.9, y + h * 0.92, col)


def room(kind: str, palette: dict | None, seed: int = 0) -> tuple[Canvas, dict]:
    pal = dict(DEFAULT_PALETTE)
    pal.update({k: v for k, v in (palette or {}).items() if isinstance(v, str) and v.startswith("#")})
    c = Canvas()
    info = {"ground": GROUND, "lamp": None, "window": None, "door_x": 0.17, "bed": None, "kind": kind}
    if kind == "hallway":
        _wall_and_floor(c, pal, stripes=False)
        for k, (x0, x1) in enumerate(((0.05, 0.29), (0.38, 0.62), (0.71, 0.95))):
            _door(c, pal, x0, x1, top=0.16)
        for k, x in enumerate((0.325, 0.665)):
            _frame_pic(c, pal, x - 0.025, 0.28, 0.05, 0.075, (150, 175, 200))
        info["lamp"] = (0.5, 0.15)
        c.ell(0.5, 0.15, 0.03, 0.012, (170, 225, 245))
        c.rect(0.19, 0.74, 0.81, 1.0, _mix(_bgr(pal["accent"]), INK, 0.2), ol=False)   # runner
        c.rect(0.2, 0.745, 0.80, 0.995, _bgr(pal["accent"]), ol=True)
        info["door_x"] = 0.5
    elif kind == "kitchen":
        _wall_and_floor(c, pal, stripes=False)
        c.rect(0.0, 0.50, 0.62, 0.74, (225, 225, 230))                                   # lower cabinets
        c.rect(0.0, 0.47, 0.62, 0.50, (190, 190, 195))
        for i in range(4):
            c.rect(0.01 + i * 0.152, 0.52, 0.15 + i * 0.152, 0.73, (212, 212, 218))
            c.rect(0.07 + i * 0.152, 0.55, 0.09 + i * 0.152, 0.57, (80, 80, 90))
        for i in range(3):
            c.rect(0.01 + i * 0.205, 0.12, 0.20 + i * 0.205, 0.30, (205, 215, 225))     # upper cabinets
        _window(c, pal, 0.20, 0.34, 0.42, 0.45, night=True)
        c.rect(0.70, 0.22, 0.97, 0.74, (225, 232, 235))                                  # fridge
        c.line(0.70, 0.43, 0.97, 0.43)
        c.rect(0.715, 0.27, 0.725, 0.38, (120, 120, 130))
        info["lamp"] = (0.5, 0.10); info["window"] = (0.31, 0.40)
        c.ell(0.5, 0.10, 0.04, 0.012, (170, 225, 245))
        info["door_x"] = 0.83
    elif kind == "living_room":
        _wall_and_floor(c, pal, stripes=True)
        _window(c, pal, 0.06, 0.15, 0.30, 0.42)
        _frame_pic(c, pal, 0.46, 0.18, 0.12, 0.10, (170, 190, 150))
        _frame_pic(c, pal, 0.62, 0.20, 0.09, 0.07, (160, 150, 190))
        c.rect(0.34, 0.56, 0.98, 0.72, _mix(_bgr(pal["accent"]), INK, 0.15))             # sofa
        c.rect(0.34, 0.50, 0.98, 0.60, _bgr(pal["accent"]))
        c.ell(0.46, 0.56, 0.045, 0.02, (225, 205, 190)); c.ell(0.86, 0.56, 0.045, 0.02, (225, 205, 190))
        info["lamp"] = _lamp(c, 0.12, 0.74, pal)
        c.rect(0.04, 0.62, 0.20, 0.74, _bgr(pal["wood"]))
        info["lamp"] = _lamp(c, 0.12, 0.62, pal)
        info["window"] = (0.18, 0.28); info["door_x"] = 0.8
    elif kind == "porch":
        c.rect(0, 0, 1, 0.74, (60, 38, 28), ol=False)                                    # night sky
        rng = np.random.default_rng(seed + 3)
        for _ in range(40):
            c.ell(float(rng.uniform(0, 1)), float(rng.uniform(0, 0.25)), 0.002, 0.001, (210, 220, 235), ol=False)
        c.ell(0.82, 0.12, 0.05, 0.028, (215, 235, 245), ol=False)
        c.rect(0, 0.28, 1, 0.74, _mix(_bgr(pal["wall_a"]), INK, 0.45), ol=False)         # siding
        for y in np.arange(0.30, 0.74, 0.04):
            c.line(0, float(y), 1, float(y), _mix(_bgr(pal["wall_a"]), INK, 0.7), 0.5)
        _door(c, pal, 0.36, 0.64, top=0.20)
        c.rect(0.0, 0.74, 1, 1, (70, 70, 75), ol=False)
        c.rect(0.0, 0.74, 1, 0.80, _mix(_bgr(pal["floor"]), INK, 0.2))
        info["lamp"] = (0.72, 0.30)
        c.rect(0.70, 0.27, 0.74, 0.33, (150, 220, 245))
        info["door_x"] = 0.5
    else:   # bedroom (default)
        _wall_and_floor(c, pal, stripes=True)
        _door(c, pal, 0.05, 0.27)
        _shelf(c, pal, 0.31, 0.26, 0.47, 0.74, seed)
        _window(c, pal, 0.56, 0.14, 0.80, 0.40)
        c.ell(0.40, 0.915, 0.34, 0.045, _mix(_bgr(pal["accent"]), INK, 0.2), ol=False)  # rug
        c.ell(0.40, 0.915, 0.30, 0.036, _bgr(pal["accent"]), ol=True)
        c.ell(0.40, 0.915, 0.20, 0.024, (170, 200, 230), ol=False)
        c.rect(0.50, 0.57, 0.60, 0.74, _bgr(pal["wood"]))                                # nightstand
        info["lamp"] = _lamp(c, 0.55, 0.57, pal)
        _bed(c, pal, 0.60, 0.50, 1.04, 0.77)
        info["window"] = (0.68, 0.27); info["door_x"] = 0.16; info["bed"] = (0.60, 0.50, 1.0, 0.77)
    return c, info


def lit(c: Canvas, info: dict, mode: str) -> np.ndarray:
    """Apply a lighting mood to a finished room. Returns a BGR uint8 canvas."""
    img = c.img.astype(np.float32)
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    def glow(pos, radius, col, amt):
        if not pos:
            return 0
        px, py = pos[0] * w, pos[1] * h
        d = np.sqrt((xx - px) ** 2 + (yy - py) ** 2) / (radius * w)
        return (np.clip(1 - d, 0, 1) ** 2)[..., None] * np.array(col, np.float32) * amt

    if mode == "day":
        img = img * np.array([0.96, 1.0, 1.04], np.float32) * 1.02
    elif mode == "lamp":
        img = img * np.array([0.60, 0.74, 0.90], np.float32) + glow(info["lamp"], 0.55, (60, 130, 190), 0.9)
    elif mode in ("dark", "flash"):
        base = np.array([0.50, 0.34, 0.26], np.float32) * (1.0 if mode == "dark" else 0.80)
        img = img * base + glow(info.get("window"), 0.40, (120, 70, 35), 0.6)
        if info.get("lamp") and mode == "dark":
            img += glow(info["lamp"], 0.25, (20, 55, 90), 0.5)
    return np.clip(img, 0, 255).astype(np.uint8)


LIGHT_FACTOR = {"day": 1.0, "lamp": 0.86, "dark": 0.58, "flash": 0.52}
