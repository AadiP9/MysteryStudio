"""Renderer for serial stick-figure stories: rooms + characters + camera shots + HUD + poll end card."""
from __future__ import annotations

import math
import zlib

import cv2
import numpy as np

from . import rooms, stick
from .render import Renderer, _ease

SHOTS = ("wide", "medium", "close_face", "close_hand", "door", "window", "lamp", "floor")


class SerialRenderer(Renderer):
    def __init__(self, cfg, script, images, timeline, workdir):
        super().__init__(cfg, script, [None] * len(script["scenes"]), timeline, workdir)
        self.bible = script["_bible"]
        self.looks = {c["id"]: stick.Look(c.get("look", {})) for c in self.bible["characters"]}
        self.palette = self.bible.get("palette", {})
        self._bg, self._info = {}, {}
        self.huds, self.poll, self.notes = [], {}, {}
        n_parts = self.bible.get("n_parts", 5)
        for i, sc in enumerate(script["scenes"]):
            key = (sc.get("room", "bedroom"), sc.get("lighting", "lamp"))
            if key not in self._bg:
                c, info = rooms.room(key[0], self.palette, seed=7)
                self._bg[key] = rooms.lit(c, info, key[1])
                self._info[key[0]] = info
            if sc.get("kind") == "poll":
                self.poll[i] = stick.poll_overlay(self.W, self.H, sc["poll_a"], sc["poll_b"],
                                                  headline=sc.get("poll_head", "YOUR CALL."),
                                                  foot=sc.get("poll_foot", "PART TOMORROW"))
                self.huds.append(None)
                continue
            self.huds.append(stick.hud_overlay(self.W, self.H, sc.get("clock", "1:31 AM"),
                                               sc.get("place", self.bible.get("place", "Home")), sc.get("flashback")))
            if sc.get("note_text"):
                self.notes[i] = stick.note_overlay(self.W, self.H, sc["note_text"])
        self.scene_cfg_zoom = 0.07

    # ------------------------------------------------------------------ helpers
    def _chars(self, i):
        return [c for c in self.script["scenes"][i].get("chars", []) if c.get("id") in self.looks]

    def _pose_for(self, i, ch, t):
        name = ch.get("pose", "stand")
        prev = None
        if i > 0:
            for pc in self.script["scenes"][i - 1].get("chars", []):
                if pc.get("id") == ch["id"]:
                    prev = pc.get("pose", "stand")
        k = _ease(t / 0.35)
        return name, stick.blend_pose(prev, name, k)

    def _char_world(self, ch):
        gy = rooms.GROUND * rooms.H
        return (float(ch.get("x", 0.5)) * rooms.W, gy)

    def _anchor(self, i, shot, t, info):
        chars = self._chars(i)
        W_, H_ = rooms.W, rooms.H
        gy = rooms.GROUND * H_
        if shot in ("close_face", "close_hand", "medium") and chars:
            ch = chars[0]
            name, v = self._pose_for(i, ch, t)
            j = stick._fk(v, t, name, ch.get("face", "r"), 1)
            flip = -1 if ch.get("face", "r") == "l" else 1
            wx, wy = self._char_world(ch)
            if shot == "close_face":
                p = j["head"]; return wx + flip * p[0] * stick.HC, wy + p[1] * stick.HC, 2.3
            if shot == "close_hand":
                p = j["arm_n"][1]; return wx + flip * p[0] * stick.HC, wy + p[1] * stick.HC, 2.6
            xs = [self._char_world(c)[0] for c in chars[:2]]
            span = (max(xs) - min(xs)) if len(xs) > 1 else 0
            return (sum(xs) / len(xs), gy - 0.55 * stick.HC, 1.35 if span > 0.3 * W_ else 1.8)
        if shot == "door":
            return info["door_x"] * W_, 0.46 * H_, 1.5
        if shot == "window" and info.get("window"):
            return info["window"][0] * W_, info["window"][1] * H_, 2.1
        if shot == "lamp" and info.get("lamp"):
            return info["lamp"][0] * W_, info["lamp"][1] * H_, 2.4
        if shot == "floor":
            return 0.5 * W_, 0.88 * H_, 1.5
        return 0.5 * W_, 0.56 * H_, 1.0

    # ------------------------------------------------------------------ frame
    def scene_frame(self, i: int, t: float) -> np.ndarray:
        sc = self.script["scenes"][i]
        dur = self.tl[i]["dur"] + self.T
        p = _ease(t / dur)
        Wo, Ho = self.W, self.H
        if sc.get("kind") == "poll":
            key = (sc.get("room", "bedroom"), sc.get("lighting", "dark"))
            bg = self._bg[key]
            f = cv2.resize(bg, (Wo * 2 // 3, Ho * 2 // 3), interpolation=cv2.INTER_AREA)
            f = cv2.resize(f, (Wo, Ho))
            f = cv2.GaussianBlur(f, (0, 0), 14)
            f = (f * 0.22).astype(np.uint8)
            self.poll[i].apply(f, min(1.0, t / 0.25))
            return f
        key = (sc.get("room", "bedroom"), sc.get("lighting", "lamp"))
        bg, info = self._bg[key], self._info[key[0]]
        bright = rooms.LIGHT_FACTOR.get(key[1], 0.8)
        shot = sc.get("shot", "wide")
        cx, cy, z = self._anchor(i, shot, t, info)
        # slow camera life: alternate push / pull, tiny drift
        push = 1 + self.scene_cfg_zoom * p if i % 2 == 0 else 1 + self.scene_cfg_zoom * (1 - p)
        z *= push
        flash = 0.0
        if sc.get("impact") and t < 0.45:
            k = 1 - t / 0.45
            cx += math.sin(t * 90) * 16 * k
            cy += math.cos(t * 77) * 22 * k
            flash = 0.30 * k * k
        vw = 0.86 * rooms.W / z
        vh = vw * Ho / Wo
        cx = min(max(cx, vw / 2), rooms.W - vw / 2)
        cy = min(max(cy + (0.12 * vh if shot in ("close_face", "close_hand") else 0), vh / 2), rooms.H - vh / 2)
        s = Wo / vw
        M = np.array([[s / rooms.K, 0, -cx * s + Wo / 2], [0, s / rooms.K, -cy * s + Ho / 2]], np.float32)
        f = cv2.warpAffine(bg, M, (Wo, Ho), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

        def to_screen(x, y):
            return int((x - cx) * s + Wo / 2), int((y - cy) * s + Ho / 2)

        u = stick.HC * s
        hot = []
        bed = info.get("bed")
        for ch in self._chars(i):
            look = self.looks[ch["id"]]
            name, v = self._pose_for(i, ch, t)
            face = ch.get("face", "r")
            em = ch.get("emotion", "neutral")
            wx, wy = self._char_world(ch)
            if name == "in_bed" and bed:
                hx, hy = (0.60 + 0.44 * 0.22) * rooms.W, (bed[1] - 0.012) * rooms.H
                hp = to_screen(hx, hy)
                r = int(0.15 * u)
                cv2.circle(f, hp, r + max(2, int(0.0075 * u)), stick.INK, -1, cv2.LINE_AA)
                cv2.circle(f, hp, r, stick._col(stick.SKIN, bright), -1, cv2.LINE_AA)
                sh = max(3, int(0.0075 * u))
                if em == "sleepy":
                    for sgn in (-1, 1):
                        cv2.ellipse(f, (hp[0] + sgn * int(0.06 * u), hp[1]), (int(0.027 * u), int(0.013 * u)), 0, 0, 180, stick.INK, sh, cv2.LINE_AA)
                else:
                    er = int((0.034 if em == "scared" else 0.025) * u)
                    for sgn in (-1, 1):
                        cv2.circle(f, (hp[0] + sgn * int(0.06 * u), hp[1]), er, stick.INK, -1, cv2.LINE_AA)
                    if em == "scared":
                        cv2.ellipse(f, (hp[0], hp[1] + int(0.085 * u)), (int(0.02 * u), int(0.03 * u)), 0, 0, 360, stick.INK, -1, cv2.LINE_AA)
                # quilt back over the lower half of the head
                qy = to_screen(0, (bed[1] + 0.03) * rooms.H)[1]
                bgf = cv2.warpAffine(bg, M, (Wo, Ho), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                x0 = to_screen(bed[0] * rooms.W, 0)[0]
                f[qy:, max(0, x0):] = bgf[qy:, max(0, x0):]
                continue
            res = stick.draw_character(f, look, v, name, em, face, (wx, wy), to_screen, s, t, zlib.crc32(ch["id"].encode()) % 97, bright)
            hot.append((ch, res))
            prop = ch.get("prop", "none")
            hand = to_screen(*res["to_world"](res["hand_n"]))
            if prop == "phone":
                stick.draw_phone(f, hand, u, res["flip"])
            elif prop == "flashlight":
                stick.draw_flashlight(f, hand, u, res["flip"])
        if flash > 0.01:
            f = cv2.convertScaleAbs(f, alpha=1 + flash, beta=40 * flash)
        if i in self.notes:
            f = (f * 0.35).astype(np.uint8)
            fade = min(1.0, t / 0.2)
            self.notes[i].apply(f, fade)
        if self.huds[i] is not None:
            self.huds[i].apply(f)
        return f
