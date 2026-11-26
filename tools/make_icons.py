"""Draw the app icons (a simple cart on green) as PNGs, no extra libraries."""
import os
import struct
import zlib

GREEN = (11, 93, 59)
WHITE = (255, 255, 255)
YELLOW = (255, 213, 74)


def png(path, size):
    s = size / 512.0
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            X, Y = x / s, y / s
            c = GREEN
            # roof
            if 120 <= X <= 392 and 120 <= Y <= 150:
                c = YELLOW
            # posts
            if (140 <= X <= 160 or 352 <= X <= 372) and 150 <= Y <= 250:
                c = WHITE
            # body
            if 100 <= X <= 412 and 250 <= Y <= 340:
                c = WHITE
            # wheels
            for cx in (170, 342):
                d = (X - cx) ** 2 + (Y - 345) ** 2
                if d <= 52 ** 2:
                    c = (30, 30, 30)
                if d <= 22 ** 2:
                    c = (200, 200, 200)
            row += bytes(c)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
    for n in (192, 512):
        png(os.path.join(out, f"icon-{n}.png"), n)
    print("icons written")
