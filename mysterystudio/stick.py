"""Stick-figure characters, props and overlays for the serial-story mode (drawn in screen space, anti-aliased)."""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import FONT_PATH

INK = (22, 18, 20)
SKIN = (200, 222, 240)          # cream (BGR)
HC = 0.36 * 2304                # character height in world units

# pose = (lean, tilt, hip_drop, armFar(a1,a2), armNear(a1,a2), legFar(b1,b2), legNear(b1,b2))   degrees / fraction of HC
POSES = {
    "stand":      (0, 0, 0.0,   (6, 4),    (-6, -4),   (3, 0),    (-3, 0)),
    "hold_phone": (0, 4, 0.0,   (6, 4),    (50, 98),   (3, 0),    (-3, 0)),
    "point":      (2, 0, 0.0,   (6, 4),    (88, 4),    (3, 0),    (-3, 0)),
    "reach":      (6, 2, 0.0,   (70, 8),   (80, 6),    (10, 0),   (-6, -6)),
    "scared":     (-4, 6, 0.02, (35, 130), (42, 124),  (8, -10),  (-8, -6)),
    "crouch":     (14, 8, 0.14, (30, 40),  (36, 44),   (62, -78), (48, -70)),
    "cover":      (10, 10, 0.05, (60, 140), (66, 146), (10, -12), (-8, -8)),
    "hold_up":    (0, 0, 0.0,   (6, 4),    (122, -20), (3, 0),    (-3, 0)),
    "walk":       (3, 0, 0.0,   (6, 4),    (-6, -4),   (3, 0),    (-3, 0)),
    "slump":      (12, 14, 0.03, (4, 6),   (-2, 4),    (6, 0),    (-4, 0)),
    "in_bed":     (0, 0, 0.0,   (6, 4),    (-6, -4),   (3, 0),    (-3, 0)),
}
EMOTIONS = ("neutral", "smile", "scared", "worried", "shout", "blank", "sleepy")


def _col(c, k):
    return tuple(int(v * k) for v in c)


def _hex(h: str):
    h = h.lstrip("#")
    return (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))


def pose_vec(name: str):
    p = POSES.get(name, POSES["stand"])
    return np.array([p[0], p[1], p[2], *p[3], *p[4], *p[5], *p[6]], np.float32)


def blend_pose(a: str | None, b: str, k: float) -> np.ndarray:
    vb = pose_vec(b)
    if a is None or k >= 1:
        return vb
    return pose_vec(a) * (1 - k) + vb * k


def _fk(v, t, name, face, seed):
    """Joint positions in character space (x forward, y down), origin at the feet/ground under the hip."""
    lean, tilt, drop, f1, f2, n1, n2, g1, g2, h1, h2 = [float(x) for x in v]
    ph = t * 2 * math.pi * 1.55
    if name == "walk":
        g1 += 28 * math.sin(ph); h1 += 28 * math.sin(ph + math.pi)
        g2 += -14 * max(0, math.sin(ph + 1.2)); h2 += -14 * max(0, math.sin(ph + 1.2 + math.pi))
        f1 += 24 * math.sin(ph + math.pi); n1 += 24 * math.sin(ph)
        drop += 0.012 * abs(math.sin(ph))
    sway = math.sin(t * 2.1 + seed) * 1.6
    lean += sway * 0.6; f1 += sway; n1 -= sway * 0.8
    hip = np.array([0.0, -0.47 + drop])
    L = 0.31
    neck = hip + L * np.array([math.sin(math.radians(lean)), -math.cos(math.radians(lean))])
    head = neck + 0.16 * np.array([math.sin(math.radians(lean + tilt)), -math.cos(math.radians(lean + tilt))])

    def chain(origin, a1, a2, l1, l2):
        e = origin + l1 * np.array([math.sin(math.radians(a1)), math.cos(math.radians(a1))])
        h = e + l2 * np.array([math.sin(math.radians(a1 + a2)), math.cos(math.radians(a1 + a2))])
        return e, h

    sh = neck + np.array([0, 0.02])
    ae_f, ah_f = chain(sh, f1, f2, 0.19, 0.19)
    ae_n, ah_n = chain(sh, n1, n2, 0.19, 0.19)
    le_f, lf_f = chain(hip, g1, g2, 0.235, 0.235)
    le_n, lf_n = chain(hip, h1, h2, 0.235, 0.235)
    return dict(hip=hip, neck=neck, head=head, sh=sh, arm_f=(ae_f, ah_f), arm_n=(ae_n, ah_n), leg_f=(le_f, lf_f),
                leg_n=(le_n, lf_n))


class Look:
    def __init__(self, d: dict):
        d = d or {}
        self.hair = d.get("hair", "none")
        self.glasses = bool(d.get("glasses", False))
        self.outfit = _hex(d.get("outfit_color", "#5a7a9a"))
        self.wrist = d.get("accessory") == "wristband"
        self.scarf = d.get("accessory") == "scarf"


def draw_character(frame, look: Look, pose_v: np.ndarray, pose_name: str, emotion: str, face: str,
                   world_xy: tuple[float, float], to_screen, s: float, t: float, seed: int, bright: float = 1.0,
                   blink: bool = True):
    """Draw one character. world_xy = (x, ground_y) in world units; to_screen maps world->screen px."""
    j = _fk(pose_v, t, pose_name, face, seed)
    flip = -1 if face == "l" else 1
    front = face == "f"

    def P(p):
        return to_screen(world_xy[0] + flip * p[0] * HC, world_xy[1] + p[1] * HC)

    u = HC * s                       # character height in px
    lw = max(3, int(0.034 * u))
    ow = max(2, int(0.0075 * u))
    skin = _col(SKIN, bright)
    outfit = _col(look.outfit, bright)

    def limb(a, b, col, w=lw):
        pa, pb = P(a), P(b)
        cv2.line(frame, pa, pb, INK, w + 2 * ow, cv2.LINE_AA)
        cv2.line(frame, pa, pb, col, w, cv2.LINE_AA)

    def limb2(p, col, w=lw):
        limb(p[0], p[1], col, w)

    def seg(chain_pts, col, w=lw):
        for a, b in zip(chain_pts[:-1], chain_pts[1:]):
            pa, pb = P(a), P(b)
            cv2.line(frame, pa, pb, INK, w + 2 * ow, cv2.LINE_AA)
        for a, b in zip(chain_pts[:-1], chain_pts[1:]):
            cv2.line(frame, P(a), P(b), col, w, cv2.LINE_AA)

    # shadow
    sx, sy = to_screen(world_xy[0], world_xy[1] + 8)
    ov = frame.copy()
    cv2.ellipse(ov, (sx, sy), (int(0.17 * u), int(0.018 * u)), 0, 0, 360, (10, 8, 10), -1, cv2.LINE_AA)
    cv2.addWeighted(ov, 0.35, frame, 0.65, 0, frame)

    hip, neck, head = j["hip"], j["neck"], j["head"]
    # long hair sits behind the head and body
    if look.hair == "long":
        hp = P(head)
        cv2.ellipse(frame, (hp[0], hp[1] + int(0.05 * u)), (int(0.14 * u), int(0.17 * u)), 0, 0, 360, INK, -1, cv2.LINE_AA)
    # far limbs
    seg([hip, *j["leg_f"]], _col(skin, 0.92)); seg([j["sh"], *j["arm_f"]], _col(skin, 0.92))
    # foot stubs
    for lg in (j["leg_f"], j["leg_n"]):
        f0 = lg[1]
        f1 = f0 + np.array([0.055, 0.0])
        limb(f0, f1, _col(skin, 0.95), int(lw * 1.05))
    # torso
    pa, pb = P(hip), P(neck)
    cv2.line(frame, pa, pb, INK, int(lw * 1.9) + 2 * ow, cv2.LINE_AA)
    cv2.line(frame, pa, pb, outfit, int(lw * 1.9), cv2.LINE_AA)
    if look.scarf:
        cv2.line(frame, P(neck + np.array([0, 0.03])), P(neck + np.array([0.0, 0.0])), (60, 60, 190), int(lw * 2.2), cv2.LINE_AA)
    # near leg / arm
    seg([hip, *j["leg_n"]], skin); seg([j["sh"], *j["arm_n"]], skin)
    if look.wrist:
        w_ = j["arm_n"][1]
        cv2.line(frame, P(w_ - np.array([0.0, 0.0])), P(w_ + (j["arm_n"][1] - j["arm_n"][0]) * -0.15), (60, 60, 200),
                 int(lw * 1.3), cv2.LINE_AA)
    for h_ in (j["arm_f"][1], j["arm_n"][1]):                       # hands
        cv2.circle(frame, P(h_), int(lw * 0.85), INK, -1, cv2.LINE_AA)
        cv2.circle(frame, P(h_), int(lw * 0.62), skin, -1, cv2.LINE_AA)

    # head
    hp = P(head)
    r = int(0.15 * u)
    if look.hair == "bun":
        cv2.circle(frame, (hp[0] - int(0.01 * u), hp[1] - int(0.135 * u)), int(0.065 * u), INK, -1, cv2.LINE_AA)
    cv2.circle(frame, hp, r + ow, INK, -1, cv2.LINE_AA)
    cv2.circle(frame, hp, r, skin, -1, cv2.LINE_AA)
    # hair: a dome above a hairline, not a half-coloured head
    if look.hair in ("bun", "short", "long", "cap"):
        col = (40, 38, 55) if look.hair != "cap" else (70, 70, 190)
        col = _col(col, 0.9 + 0.1 * bright)
        cen = (hp[0], hp[1] - int(0.30 * r))
        ax = (int(r * 0.99), int(r * 0.70))
        cv2.ellipse(frame, cen, ax, 0, 180, 360, col, -1, cv2.LINE_AA)
        cv2.ellipse(frame, hp, (r, r), 0, 190, 350, INK, max(2, ow), cv2.LINE_AA)
        if look.hair == "cap":
            cv2.rectangle(frame, (hp[0] - r, hp[1] - int(0.32 * r)), (hp[0] + (int(flip * 1.35 * r) if not front else r),
                                                                  hp[1] - int(0.20 * r)), INK, -1)
    elif look.hair == "spiky":
        for k in range(5):
            a = math.radians(-160 + k * 35)
            p0 = (int(hp[0] + math.cos(a) * r), int(hp[1] + math.sin(a) * r))
            p1 = (int(hp[0] + math.cos(a) * r * 1.45), int(hp[1] + math.sin(a) * r * 1.45))
            a2 = a + math.radians(14)
            p2 = (int(hp[0] + math.cos(a2) * r), int(hp[1] + math.sin(a2) * r))
            cv2.fillPoly(frame, [np.array([p0, p1, p2], np.int32)], _col((40, 38, 55), 1.0), cv2.LINE_AA)
    # face
    shift = 0 if front else int(flip * 0.045 * u)
    ex = int(0.060 * u)
    ey = hp[1] - int(0.005 * u)
    er = max(2, int((0.025 if emotion != "scared" else 0.034) * u))
    blinking = blink and (math.sin(t * 1.35 + seed * 1.7) > 0.992) and emotion != "scared"
    if emotion == "sleepy" or blinking:
        for sgn in (-1, 1):
            cv2.ellipse(frame, (hp[0] + shift + sgn * ex, ey), (er + 2, er // 2 + 1), 0, 0, 180, INK, max(2, ow), cv2.LINE_AA)
    elif emotion == "blank":
        for sgn in (-1, 1):
            cv2.circle(frame, (hp[0] + shift + sgn * ex, ey), int(er * 1.6), INK, -1, cv2.LINE_AA)
    else:
        for sgn in (-1, 1):
            cv2.circle(frame, (hp[0] + shift + sgn * ex, ey), er, INK, -1, cv2.LINE_AA)
    if look.glasses:
        for sgn in (-1, 1):
            cv2.circle(frame, (hp[0] + shift + sgn * ex, ey), int(er * 2.4), INK, max(2, ow), cv2.LINE_AA)
        cv2.line(frame, (hp[0] + shift - ex + int(er * 2.4), ey), (hp[0] + shift + ex - int(er * 2.4), ey), INK, max(2, ow))
    my = hp[1] + int(0.075 * u)
    mx = hp[0] + shift
    mw = int(0.04 * u)
    if emotion == "smile":
        cv2.ellipse(frame, (mx, my - int(0.012 * u)), (mw, int(0.022 * u)), 0, 15, 165, INK, max(2, ow), cv2.LINE_AA)
    elif emotion in ("scared", "shout"):
        cv2.ellipse(frame, (mx, my + int(0.01 * u)), (int(mw * 0.55), int(0.03 * u if emotion == "scared" else 0.04 * u)),
                    0, 0, 360, INK, -1, cv2.LINE_AA)
    elif emotion == "worried":
        cv2.ellipse(frame, (mx, my + int(0.02 * u)), (mw, int(0.02 * u)), 0, 195, 345, INK, max(2, ow), cv2.LINE_AA)
    elif emotion == "blank":
        cv2.line(frame, (mx - mw // 2, my), (mx + mw // 2, my), INK, max(2, ow), cv2.LINE_AA)
    else:
        cv2.line(frame, (mx - mw // 2, my), (mx + mw // 2, my), INK, max(2, ow), cv2.LINE_AA)
    return {"head": head, "hand_n": j["arm_n"][1], "hand_f": j["arm_f"][1], "flip": flip,
            "to_world": lambda p: (world_xy[0] + flip * p[0] * HC, world_xy[1] + p[1] * HC)}


# ------------------------------------------------------------------ props & light
def add_light(frame, center, radius, color, amount):
    """Soft additive radial glow (phone / lamp)."""
    h, w = frame.shape[:2]
    x0, x1 = max(0, int(center[0] - radius)), min(w, int(center[0] + radius))
    y0, y1 = max(0, int(center[1] - radius)), min(h, int(center[1] + radius))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    d = np.sqrt((xx - center[0]) ** 2 + (yy - center[1]) ** 2) / radius
    g = (np.clip(1 - d, 0, 1) ** 2)[..., None] * np.array(color, np.float32) * amount
    reg = frame[y0:y1, x0:x1].astype(np.float32) + g
    frame[y0:y1, x0:x1] = np.clip(reg, 0, 255).astype(np.uint8)


def draw_phone(frame, hand_px, u, flip, glow=True):
    w, h = int(0.07 * u), int(0.115 * u)
    x, y = hand_px
    ang = -18 * flip
    box = cv2.boxPoints(((x + flip * w * 0.2, y - h * 0.35), (w, h), ang)).astype(np.int32)
    cv2.fillPoly(frame, [box], (35, 30, 30), cv2.LINE_AA)
    inner = cv2.boxPoints(((x + flip * w * 0.2, y - h * 0.35), (w * 0.82, h * 0.86), ang)).astype(np.int32)
    cv2.fillPoly(frame, [inner], (255, 235, 200), cv2.LINE_AA)
    cv2.polylines(frame, [box], True, INK, max(2, int(0.006 * u)), cv2.LINE_AA)
    if glow:
        add_light(frame, (x, y - h * 0.4), 0.34 * u, (255, 220, 150), 0.55)


def draw_flashlight(frame, hand_px, u, flip, aim=(1.0, 0.0)):
    x, y = hand_px
    ln = int(0.07 * u)
    p1 = (int(x), int(y))
    p2 = (int(x + flip * ln), int(y))
    cv2.line(frame, p1, p2, INK, int(0.03 * u), cv2.LINE_AA)
    cv2.line(frame, p1, p2, (60, 60, 200), int(0.02 * u), cv2.LINE_AA)
    # beam
    h, w = frame.shape[:2]
    ov = np.zeros((h, w), np.float32)
    L = 1.6 * u
    sp = 0.20 * u
    pts = np.array([p2, (int(p2[0] + flip * L), int(p2[1] - sp)), (int(p2[0] + flip * L), int(p2[1] + sp))], np.int32)
    cv2.fillPoly(ov, [pts], 1.0)
    ov = cv2.GaussianBlur(ov, (0, 0), 0.05 * u)
    frame[:] = np.clip(frame.astype(np.float32) + ov[..., None] * np.array([150, 215, 255], np.float32) * 0.55, 0, 255).astype(np.uint8)


# ------------------------------------------------------------------ overlays (pre-rendered RGBA regions)
def _font(path: str | None, size: int):
    for p in ([path] if path else []) + [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", str(FONT_PATH)]:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


class Overlay:
    """A pre-rendered RGBA layer composited only inside its bounding box."""

    def __init__(self, layer: Image.Image):
        arr = np.array(layer)
        ys = np.where(arr[..., 3].max(axis=1) > 0)[0]
        if len(ys) == 0:
            self.y0 = self.y1 = 0
            self.alpha = self.rgb = None
            return
        self.y0, self.y1 = max(0, ys.min() - 2), min(arr.shape[0], ys.max() + 3)
        reg = arr[self.y0:self.y1]
        self.alpha = reg[..., 3:4].astype(np.float32) / 255.0
        self.rgb = reg[..., :3][..., ::-1].astype(np.float32)

    def apply(self, frame, fade=1.0):
        if self.alpha is None or fade <= 0.01:
            return
        a = self.alpha * fade
        reg = frame[self.y0:self.y1]
        reg[:] = np.clip(reg.astype(np.float32) * (1 - a) + self.rgb * a, 0, 255).astype(np.uint8)


def hud_overlay(W, H, clock: str, place: str, flashback: str | None = None) -> Overlay:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    small, big = _font(None, int(W * 0.024)), _font(None, int(W * 0.066))
    x, y = int(W * 0.045), int(H * 0.058)
    d.text((x, y), "● " + place.upper(), font=small, fill=(255, 90, 90, 235))
    num, suffix = (clock.split(" ") + [""])[:2] if " " in clock else (clock, "")
    d.text((x, y + int(H * 0.022)), num, font=big, fill=(255, 255, 255, 245), stroke_width=2, stroke_fill=(0, 0, 0, 200))
    if suffix:
        wnum = big.getlength(num)
        d.text((x + wnum + 8, y + int(H * 0.018) + int(big.size * 0.52)), suffix, font=small, fill=(255, 255, 255, 235))
    if flashback:
        f = _font(None, int(W * 0.026))
        tw = f.getlength(flashback)
        d.rounded_rectangle([x, y + int(H * 0.085), x + tw + 36, y + int(H * 0.085) + int(W * 0.05)], 8, fill=(15, 15, 15, 215))
        d.text((x + 18, y + int(H * 0.085) + 6), flashback, font=f, fill=(255, 255, 255, 245))
    return Overlay(layer)


def poll_overlay(W, H, a: str, b: str, ca=(255, 190, 70), cb=(90, 170, 255), headline="YOUR CALL.", foot="PART {n} DROPS TOMORROW") -> Overlay:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f1, f2, f3 = ImageFont.truetype(str(FONT_PATH), int(W * 0.115)), ImageFont.truetype(str(FONT_PATH), int(W * 0.06)), ImageFont.truetype(str(FONT_PATH), int(W * 0.04))
    y = int(H * 0.35)
    tw = f1.getlength(headline)
    d.text(((W - tw) / 2, y), headline, font=f1, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
    y += int(W * 0.17)
    for tag, text, col in (("A", a, ca), ("B", b, cb)):
        line = f"{tag}  {text.upper()}"
        while f2.getlength(line) > W * 0.88 and len(line) > 6:
            line = line[:-2]
        tw = f2.getlength(line)
        d.text(((W - tw) / 2, y), line, font=f2, fill=col + (255,), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        y += int(W * 0.095)
    y += int(W * 0.05)
    t = foot
    tw = f3.getlength(t)
    d.text(((W - tw) / 2, y), t, font=f3, fill=(235, 235, 235, 240))
    return Overlay(layer)


def note_overlay(W, H, text: str, seed: int = 0) -> Overlay:
    """Paper note held in a glove, like a close-up of a handwritten warning."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cw, ch = int(W * 0.84), int(H * 0.17)
    cx, cy = W // 2 + int(W * 0.03), int(H * 0.38)
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle([0, 0, cw - 1, ch - 1], 14, fill=(232, 210, 165, 255), outline=(40, 30, 25, 255), width=6)
    f = None
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-BoldItalic.ttf", str(FONT_PATH)):
        try:
            f = ImageFont.truetype(p, int(ch * 0.30)); break
        except Exception:
            continue
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        if f.getlength((cur + " " + w_).strip()) <= cw * 0.86:
            cur = (cur + " " + w_).strip()
        else:
            lines.append(cur); cur = w_
    lines.append(cur)
    lh = int(ch * 0.34)
    y0 = (ch - lh * len(lines)) // 2
    for k, ln in enumerate(lines[:3]):
        tw = f.getlength(ln)
        cd.text(((cw - tw) / 2, y0 + k * lh), ln, font=f, fill=(30, 45, 110, 255))
    card = card.rotate(-4, expand=True, resample=Image.BICUBIC)
    layer.alpha_composite(card, (cx - card.width // 2, cy - card.height // 2))
    # glove hand
    gx, gy = int(W * 0.10), cy + ch // 2 - 10
    for k, (dx, dy, ln) in enumerate(((0, -60, 120), (55, -95, 135), (110, -105, 130), (160, -85, 105))):
        d.line([gx + dx, gy + 160, gx + dx + 10, gy + dy - ln // 2 + 120], fill=(25, 22, 24, 255), width=70)
        d.line([gx + dx, gy + 160, gx + dx + 10, gy + dy - ln // 2 + 120], fill=(240, 240, 242, 255), width=54)
    d.rounded_rectangle([gx - 40, gy + 120, gx + 220, gy + 420], 40, fill=(25, 22, 24, 255))
    d.rounded_rectangle([gx - 28, gy + 132, gx + 208, gy + 408], 34, fill=(240, 240, 242, 255))
    d.rectangle([gx - 28, gy + 330, gx + 208, gy + 372], fill=(220, 50, 50, 255))
    return Overlay(layer)
