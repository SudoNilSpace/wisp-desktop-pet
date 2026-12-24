"""Draws the pet onto a canvas supplied by the GTK or Qt window.

A canvas has: dot(x, y, r, color, alpha), shape(start, curves, color),
line(width, color, start, curve), image(x, y, w, h, smooth), save(), restore(),
translate(x, y) and scale(x, y).
"""
import math
import random
import time

PET_W = PET_H = 130
PIXEL_ART_MAX = 64
BODY, BELLY, DARK, EYE = "#4d5fc4", "#8fa2f0", "#2c3780", "#f6f7ff"
GLOW = {"idle": "#7df0d0", "listening": "#ff7d9c", "thinking": "#ffd873",
        "talking": "#7df0d0", "sleeping": "#6f7bb5"}


class Creature:
    """Wisp: a night-blue droplet with leaf ears and a glowing lure."""

    def __init__(self):
        self.mood = "idle"
        self.look = (0.0, 0.0)
        self.image_size = None  # set to (w, h) to show a picture instead
        self.hop_start = 0.0
        self.blink_at = time.monotonic() + 2

    def hop(self):
        self.hop_start = time.monotonic()

    def look_towards(self, dx, dy):
        scale = max(math.hypot(dx, dy), 60)
        self.look = (dx / scale, dy / scale)

    def draw(self, c):
        now, mood = time.monotonic(), self.mood
        speed = {"sleeping": 1.2, "talking": 9, "listening": 4}.get(mood, 2.2)
        breath = math.sin(now * speed)
        since_hop = now - self.hop_start
        lift = 14 * math.sin(math.pi * since_hop / 0.4) if since_hop < 0.4 else 0
        if self.image_size:
            self.draw_image(c, breath, lift)
        else:
            self.draw_wisp(c, now, breath, lift)

    def draw_image(self, c, breath, lift):
        width, height = self.image_size
        pixel_art = max(width, height) <= PIXEL_ART_MAX
        scale = min(104 / width, 104 / height)
        if pixel_art:
            # Whole-number scale and positions keep every pixel square, so
            # breathe by bobbing a little instead of stretching.
            scale = max(int(scale), 1)
            width, height = width * scale, height * scale
            lift = round(lift + 1 + breath)
        else:
            width, height = width * scale, height * scale * (1 + breath * 0.02)
        left, top = 65 - width / 2, 122 - lift - height
        if pixel_art:
            left, top = round(left), round(top)
        c.image(left, top, width, height, not pixel_art)
        if self.mood not in ("idle", "sleeping"):
            c.dot(118, 12, 6, GLOW[self.mood])

    def draw_wisp(self, c, now, breath, lift):
        mood = self.mood
        # Shadow and feet stay near the ground.
        c.save()
        c.translate(65, 121)
        c.scale(1, 0.18)
        c.dot(0, 0, 34 - lift * 0.6, "#000000", 0.28)
        c.restore()
        c.dot(52, 115 - lift, 7, DARK)
        c.dot(78, 115 - lift, 7, DARK)

        # Squash and stretch around the feet.
        c.save()
        c.translate(65, 116 - lift)
        c.scale(1 - breath * 0.015, 1 + breath * 0.025)

        wag = math.sin(now * (6 if mood == "talking" else 2)) * 4
        c.line(8, DARK, (28, -14), (44, -10, 50, -24, 45 + wag, -36))

        droop = {"sleeping": 8, "listening": -4}.get(mood, 0)
        for s in (-1, 1):
            c.shape((s * 16, -58), [
                (s * 24, -80 + droop, s * 42, -84 + droop, s * 48, -76 + droop * 2),
                (s * 48, -62 + droop, s * 40, -48, s * 28, -46)], DARK)
        c.shape((0, -80), [(18, -76, 40, -48, 38, -26), (37, -6, 20, 0, 0, 0),
                           (-20, 0, -37, -6, -38, -26), (-40, -48, -18, -76, 0, -80)], BODY)
        c.shape((0, -26), [(14, -26, 23, -16, 20, -7), (14, -1, -14, -1, -20, -7),
                           (-23, -16, -14, -26, 0, -26)], BELLY)

        # Glowing lure.
        tip_x, tip_y = 16 + math.sin(now * 1.7) * 4, -98
        c.line(3, DARK, (0, -78), (0, -92, 6, -102, tip_x, tip_y))
        pulse = 0.5 + 0.5 * math.sin(now * (6 if mood in ("thinking", "listening") else 2))
        if mood != "sleeping":
            c.dot(tip_x, tip_y, 9 + pulse * 3, GLOW[mood], 0.18)
            c.dot(tip_x, tip_y, 7, GLOW[mood], 0.3)
        c.dot(tip_x, tip_y, 4.5, GLOW[mood])

        # Face.
        if now > self.blink_at + 0.14:
            self.blink_at = now + random.uniform(2, 6)
        closed = mood == "sleeping" or now > self.blink_at
        look_x, look_y = (0, -1) if mood == "thinking" else self.look
        for s in (-1, 1):
            x = s * 14
            if closed:
                c.line(2.5, DARK, (x - 6, -42), (x - 3, -38, x + 3, -38, x + 6, -42))
            else:
                c.dot(x, -43, 8.5, EYE)
                px, py = x + look_x * 3.2, -43 + look_y * 3.2
                c.dot(px, py, 5, "#161a33")
                c.dot(px + 1.6, py - 1.8, 1.6, EYE)
            c.dot(s * 25, -32, 4, "#e58fc4", 0.6)
        if mood == "talking":
            c.dot(0, -31, 3 + 2 * abs(math.sin(now * 11)), DARK)
        elif mood == "sleeping":
            c.dot(0, -31, 2, DARK)
        else:
            c.line(2.2, DARK, (-5, -33), (-3, -29, 3, -29, 5, -33))
        c.restore()
