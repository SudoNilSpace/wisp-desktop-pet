"""Turns a picture into a pet: background removal, trimming, PNG writing."""
import struct
import zlib
from collections import Counter, deque

MAX_SIZE = 256


def prepare(width, height, pixels, remove_background):
    """RGBA bytes in, (width, height, RGBA bytes) out."""
    data = bytearray(pixels)
    if remove_background:
        clear_background(width, height, data)
    return trim(width, height, data)


def clear_background(width, height, data, tolerance=40):
    """Clear the flat colour that touches the edges, leaving the inside alone."""
    edge = [x + y * width for x in range(width) for y in (0, height - 1)]
    edge += [x + y * width for y in range(height) for x in (0, width - 1)]
    solid = [i for i in edge if data[i * 4 + 3] > 10]
    if len(solid) < len(edge) / 2:
        return  # already has a transparent background
    # Group similar shades so noise doesn't split the vote.
    shades = Counter(tuple(c >> 4 for c in data[i * 4:i * 4 + 3]) for i in solid)
    common = shades.most_common(1)[0][0]
    sample = [data[i * 4:i * 4 + 3] for i in solid
              if tuple(c >> 4 for c in data[i * 4:i * 4 + 3]) == common]
    red, green, blue = (sum(channel) / len(sample) for channel in zip(*sample))

    def matches(i):
        r, g, b, a = data[i * 4:i * 4 + 4]
        return a <= 10 or max(abs(r - red), abs(g - green), abs(b - blue)) <= tolerance

    seen = bytearray(width * height)
    queue = deque()
    for i in edge:
        if not seen[i] and matches(i):
            seen[i] = 1
            queue.append(i)
    while queue:
        i = queue.popleft()
        data[i * 4 + 3] = 0
        x = i % width
        for j, inside in ((i - 1, x > 0), (i + 1, x < width - 1),
                          (i - width, i >= width), (i + width, i < width * (height - 1))):
            if inside and not seen[j] and matches(j):
                seen[j] = 1
                queue.append(j)


def trim(width, height, data):
    """Crop empty margins so the pet stands on the ground."""
    alpha = data[3::4]
    rows = [y for y in range(height) if max(alpha[y * width:(y + 1) * width]) > 10]
    if not rows:
        raise ValueError("That picture would be completely see-through.")
    columns = [x for x in range(width) if max(alpha[x::width]) > 10]
    top, bottom, left, right = rows[0], rows[-1] + 1, columns[0], columns[-1] + 1
    out = b"".join(bytes(data[(y * width + left) * 4:(y * width + right) * 4])
                   for y in range(top, bottom))
    return right - left, bottom - top, out


def png(width, height, pixels):
    def chunk(kind, body):
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body)))
    stride = width * 4
    raw = b"".join(b"\0" + pixels[y * stride:(y + 1) * stride] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
