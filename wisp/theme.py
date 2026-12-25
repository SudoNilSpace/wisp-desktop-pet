"""Colors for the chat: ready-made palettes, and the user's own."""
import colorsys
from string import Template

PARTS = {"background": "Background", "surface": "Bubbles and buttons",
         "accent": "Accent", "text": "Text"}
PALETTES = {
    "ember": ("Ember", {"background": "#121212", "surface": "#212121",
                        "accent": "#f07f35", "text": "#ececec"}),
    # The built-in pets' own colors, under the same ids as the pets.
    "wisp": ("Wisp", {"background": "#12152a", "surface": "#232a4f",
                      "accent": "#7df0d0", "text": "#eaedff"}),
    "moss": ("Moss", {"background": "#151b17", "surface": "#27322a",
                      "accent": "#7db062", "text": "#e9f0e6"}),
    "luma": ("Luma", {"background": "#1c1429", "surface": "#322449",
                      "accent": "#c99af0", "text": "#f5ecfc"}),
    "bramble": ("Bramble", {"background": "#1e1410", "surface": "#38251c",
                            "accent": "#efd2a8", "text": "#f8ece0"}),
}


def rgb(color):
    return [int(color[i:i + 2], 16) for i in (1, 3, 5)]


def valid(color):
    try:
        return len(color) == 7 and color[0] == "#" and len(rgb(color)) == 3
    except (TypeError, ValueError):
        return False


def mix(one, two, amount):
    """one, moved towards two by an amount from 0 to 1."""
    return "#" + "".join(f"{round(a + (b - a) * amount):02x}" for a, b in zip(rgb(one), rgb(two)))


def brightness(color):
    channels = [c / 255 for c in rgb(color)]
    channels = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return sum(c * weight for c, weight in zip(channels, (0.2126, 0.7152, 0.0722)))


def contrast(one, two):
    """From 1 (the same) to 21 (black on white)."""
    low, high = sorted((brightness(one), brightness(two)))
    return (high + 0.05) / (low + 0.05)


def readable(color, *behind, least):
    """color, lightened or darkened only as far as it needs to show up."""
    def worst(candidate):
        return min(contrast(candidate, other) for other in behind)
    end = max("#ffffff", "#000000", key=worst)
    for step in range(21):
        candidate = mix(color, end, step / 20)
        if worst(candidate) >= least:
            return candidate
    return end


def from_picture(pixels):
    """A palette from a picture's RGBA bytes: its main color, on a dark tint of it."""
    step = max(1, len(pixels) // 4 // 20000) * 4
    solid = [pixels[i:i + 3] for i in range(0, len(pixels) - 3, step) if pixels[i + 3] > 127]
    if not solid:
        return dict(PALETTES["ember"][1])
    hues = {}
    for color in solid:
        strength = max(color) - min(color)
        if strength > 40:  # leave out greys, outlines and shadows
            hue = colorsys.rgb_to_hsv(*(c / 255 for c in color))[0]
            hues.setdefault(round(hue * 12) % 12, []).append((strength, color))
    colorful = sum(map(len, hues.values())) >= len(solid) * 0.05
    if colorful:
        main = max(hues.values(), key=lambda group: sum(strength for strength, _ in group))
    else:
        main = [(1 + sum(color), color) for color in solid]  # a grey pet: favor its light parts
    total = sum(weight for weight, _ in main)
    average = [sum(weight * color[i] for weight, color in main) / total for i in range(3)]
    hue = colorsys.rgb_to_hls(*(c / 255 for c in average))[0]

    def tint(lightness, saturation):
        color = colorsys.hls_to_rgb(hue, lightness, saturation if colorful else 0)
        return "#" + "".join(f"{round(c * 255):02x}" for c in color)
    background = tint(0.09, 0.3)
    accent = "#" + "".join(f"{round(c):02x}" for c in average)
    return {"background": background, "surface": tint(0.17, 0.28),
            "accent": readable(accent, background, least=4.5), "text": tint(0.94, 0.4)}


def shades(palette):
    """Every color the interface uses, worked out from the four main ones."""
    background, surface = palette["background"], palette["surface"]
    accent = palette["accent"]
    text = readable(palette["text"], background, surface, least=4.5)
    return {
        "background": background, "surface": surface, "accent": accent, "text": text,
        "hover": mix(surface, text, 0.1),
        "input": mix(background, surface, 0.65),
        "border": mix(background, text, 0.13),
        "outline": mix(background, text, 0.3),
        "muted": readable(mix(text, background, 0.35), background, least=4),
        "title": readable(accent, background, least=4),
        "accent_hover": mix(accent, "#ffffff", 0.2),
        "on_accent": max("#161616", "#ffffff", key=lambda color: contrast(color, accent)),
    }


def fill(css, palette):
    return Template(css).substitute(shades(palette))
