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
    """Any of the pets. The built-in looks are the draw_<look> methods."""

    def __init__(self):
        self.mood = "idle"
        self.look_name = "wisp"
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
            getattr(self, f"draw_{self.look_name}", self.draw_wisp)(c, now, breath, lift)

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

    def ground(self, c, lift, breath, feet=None):
        """Shadow and feet, then squash and stretch everything drawn after."""
        c.save()
        c.translate(65, 121)
        c.scale(1, 0.18)
        c.dot(0, 0, 34 - lift * 0.6, "#000000", 0.28)
        c.restore()
        if feet:
            c.dot(52, 115 - lift, 7, feet)
            c.dot(78, 115 - lift, 7, feet)
        c.save()
        c.translate(65, 116 - lift)
        c.scale(1 - breath * 0.015, 1 + breath * 0.025)

    def face(self, c, now, y, gap, dark, blush="#e58fc4", nose=None):
        """Eyes at height y, gap either side of the middle, and a mouth below."""
        mood = self.mood
        if now > self.blink_at + 0.14:
            self.blink_at = now + random.uniform(2, 6)
        closed = mood == "sleeping" or now > self.blink_at
        look_x, look_y = (0, -1) if mood == "thinking" else self.look
        for s in (-1, 1):
            x = s * gap
            if closed:
                c.line(2.5, dark, (x - 6, y + 1), (x - 3, y + 5, x + 3, y + 5, x + 6, y + 1))
            else:
                c.dot(x, y, 8.5, EYE)
                px, py = x + look_x * 3.2, y + look_y * 3.2
                c.dot(px, py, 5, "#161a33")
                c.dot(px + 1.6, py - 1.8, 1.6, EYE)
            c.dot(s * (gap + 11), y + 11, 4, blush, 0.6)
        mouth = y + 12
        if nose:
            c.dot(0, y + 8, 4.5, nose)
            mouth = y + 17
        if mood == "talking":
            c.dot(0, mouth, 3 + 2 * abs(math.sin(now * 11)), dark)
        elif mood == "sleeping":
            c.dot(0, mouth, 2, dark)
        else:
            c.line(2.2, dark, (-5, mouth - 2), (-3, mouth + 2, 3, mouth + 2, 5, mouth - 2))

    def glow(self, c, now, x, y, size=4.5):
        """The light every pet shows its mood with."""
        color = GLOW[self.mood]
        pulse = 0.5 + 0.5 * math.sin(
            now * (6 if self.mood in ("thinking", "listening") else 2))
        if self.mood != "sleeping":
            c.dot(x, y, size * 2 + pulse * 3, color, 0.18)
            c.dot(x, y, size * 1.55, color, 0.3)
        c.dot(x, y, size, color)

    def draw_wisp(self, c, now, breath, lift):
        """A night-blue droplet with leaf ears and a glowing lure."""
        mood = self.mood
        self.ground(c, lift, breath, DARK)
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
        tip_x, tip_y = 16 + math.sin(now * 1.7) * 4, -98
        c.line(3, DARK, (0, -78), (0, -92, 6, -102, tip_x, tip_y))
        self.glow(c, now, tip_x, tip_y)
        self.face(c, now, -43, 14, DARK)
        c.restore()

    def draw_moss(self, c, now, breath, lift):
        """A round old stone with a mossy cap, a mushroom and a glowing bud."""
        stone, light, dark = "#8d9693", "#a9b2ae", "#4b5552"
        moss, bright, stem = "#5d8f4a", "#7db062", "#4a7a3c"
        self.ground(c, lift, breath * 0.6, dark)
        c.shape((0, -68), [(30, -68, 47, -46, 46, -24), (45, -5, 26, 0, 0, 0),
                           (-26, 0, -45, -5, -46, -24), (-47, -46, -30, -68, 0, -68)], stone)
        c.shape((2, -20), [(16, -20, 27, -13, 24, -6), (16, -1, -10, -1, -18, -6),
                           (-22, -13, -12, -20, 2, -20)], light)
        for x, y, r in ((-35, -20, 3), (-30, -12, 2), (36, -16, 2.5)):
            c.dot(x, y, r, dark, 0.45)
        # Cap of moss, hanging lower in places.
        c.shape((-41, -46), [(-36, -64, -18, -73, 0, -73), (20, -73, 37, -64, 42, -46),
                             (37, -40, 33, -50, 27, -52), (21, -54, 21, -47, 13, -54),
                             (6, -60, -4, -60, -11, -54), (-20, -47, -22, -56, -28, -51),
                             (-33, -47, -37, -40, -41, -46)], moss)
        for x, y, r in ((-24, -62, 4), (-6, -67, 3), (24, -61, 3.5), (34, -52, 2.5)):
            c.dot(x, y, r, bright)
        # Mushroom.
        c.line(6, "#efe3cf", (27, -64), (27, -69, 28, -72, 28, -76))
        c.shape((15, -75), [(16, -90, 40, -91, 42, -76), (35, -72, 22, -71, 15, -75)], "#cf6a4c")
        c.dot(24, -81, 2, "#f6e9d6")
        c.dot(33, -80, 2.4, "#f6e9d6")
        # Sprout: perks up to listen, wilts to sleep.
        bend = {"sleeping": 9, "listening": -4}.get(self.mood, 0)
        sway = math.sin(now * 1.3) * 3
        top_x, top_y = -12 + sway - bend, -98 + max(bend, 0)
        c.line(3, stem, (-8, -70), (-9, -80, -10, -90, top_x, top_y))
        c.shape((-9, -80), [(-20, -92 + bend, -32, -90 + bend, -34, -83 + bend * 1.5),
                            (-28, -76 + bend, -16, -76, -9, -80)], bright)
        c.shape((-9, -84), [(-4, -96 + bend, 6, -98 + bend, 10, -93 + bend * 1.5),
                            (6, -84 + bend, -2, -82, -9, -84)], moss)
        self.glow(c, now, top_x, top_y, 4)
        self.face(c, now, -36, 15, dark, blush="#d99a8a")
        c.restore()

    def draw_luma(self, c, now, breath, lift):
        """A lilac jellyfish that drifts above the ground."""
        bell, inner, dark, frill = "#b98ae6", "#d9b8f5", "#5b3a8c", "#f2c4e4"
        self.ground(c, 10 + lift, breath)
        calm = 0.4 if self.mood == "sleeping" else 1
        c.translate(0, -20 + math.sin(now * 1.4) * 4 * calm)
        for i, x in enumerate((-26, -13, 0, 13, 26)):
            wave = math.sin(now * 2 * calm + i * 0.9) * 6
            length = 20 if i % 2 else 13
            c.line(5 if i % 2 else 4, frill if i % 2 else dark, (x, -16),
                   (x + wave, -8, x - wave, length * 0.4, x + wave * 0.7, length))
        c.shape((0, -82), [(28, -82, 46, -58, 44, -26), (43, -14, -43, -14, -44, -26),
                           (-46, -58, -28, -82, 0, -82)], bell)
        c.shape((-8, -76), [(-24, -73, -34, -58, -35, -46), (-29, -50, -20, -66, -8, -76)], inner)
        for x in (-36, -24, -12, 0, 12, 24, 36):
            c.dot(x, -19 + abs(x) * -0.06, 6.5, frill)
        self.glow(c, now, 0, -70, 4.5)
        for s in (-1, 1):
            c.dot(s * 14, -65, 2.4, GLOW[self.mood], 0.8)
            c.dot(s * 25, -56, 1.9, GLOW[self.mood], 0.8)
        self.face(c, now, -45, 14, dark, blush="#f08fc0")
        c.restore()

    def draw_bramble(self, c, now, breath, lift):
        """A hedgehog with russet spines, a leaf and a glowing berry."""
        spine, tip, fur, dark = "#7d4630", "#a8643f", "#efd2a8", "#4a2a20"
        self.ground(c, lift, breath, dark)
        # Two fans of spines, bristling when it listens.
        spread = {"listening": 7, "sleeping": -5}.get(self.mood, 0)
        for color, count, reach in ((spine, 13, 53), (tip, 12, 46)):
            for i in range(count):
                angle = math.radians(-12 + 204 * i / (count - 1))
                far = reach + spread + math.sin(now * 2 + i) * 0.8
                x, y = math.cos(angle), -math.sin(angle)
                bx, by = x * 32, -36 + y * 31
                tx, ty = x * far, -36 + y * far * 0.98
                c.shape((bx - y * 9, by + x * 9), [
                    (bx - y * 6, by + x * 6, tx, ty, tx, ty),
                    (tx, ty, bx + y * 6, by - x * 6, bx + y * 9, by - x * 9)], color)
        c.shape((0, -72), [(26, -72, 41, -52, 40, -28), (39, -7, 22, 0, 0, 0),
                           (-22, 0, -39, -7, -40, -28), (-41, -52, -26, -72, 0, -72)], spine)
        for s in (-1, 1):
            c.dot(s * 25, -56, 7.5, fur)
            c.dot(s * 25, -56, 4, "#dc9c86")
        c.shape((0, -52), [(12, -62, 32, -52, 32, -30), (32, -8, 18, -1, 0, -1),
                           (-18, -1, -32, -8, -32, -30), (-32, -52, -12, -62, 0, -52)], fur)
        # A leaf and a berry caught in the spines.
        c.shape((-14, -80), [(-20, -96, -36, -98, -42, -92), (-38, -80, -26, -74, -14, -80)],
                "#d98a3a")
        c.line(1.5, spine, (-16, -81), (-24, -85, -30, -88, -37, -91))
        self.glow(c, now, 14, -83, 5)
        self.face(c, now, -36, 13, dark, blush="#e39a86", nose=dark)
        c.restore()
