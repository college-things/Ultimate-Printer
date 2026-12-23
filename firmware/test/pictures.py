"""Turns the raw screens of a folder into PNGs, four times as large and in the display's colours, and into sheets.
Needs nothing but Python: pictures.py <folder with .pgm> <folder for .png>"""
import struct
import sys
import zlib
from pathlib import Path

W, H, SCALE, GAP = 128, 64, 4, 10
LIT, DARK, EDGE = (232, 244, 255), (24, 66, 190), (30, 30, 34)


def read(path):
    data = path.read_bytes()
    return data[-W * H:]


def png(path, width, rows):
    raw = b"".join(b"\0" + row for row in rows)
    chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def rows_of(screen, scale=SCALE):
    out = []
    for y in range(H):
        row = b"".join(bytes(LIT if screen[y * W + x] else DARK) * scale for x in range(W))
        out += [row] * scale
    return out


def sheet(path, screens, across=3, scale=3):
    blank = bytes(EDGE)
    width = across * (W * scale + GAP) + GAP
    rows = [blank * width] * GAP
    for i in range(0, len(screens), across):
        group = [rows_of(s, scale) for s in screens[i:i + across]]
        for y in range(H * scale):
            row = blank * GAP + b"".join(g[y] + blank * GAP for g in group)
            rows.append(row + blank * (width - len(row) // 3))
        rows += [blank * width] * GAP
    png(path, width, rows)


source, target = Path(sys.argv[1]), Path(sys.argv[2])
target.mkdir(parents=True, exist_ok=True)
files = sorted(source.glob("*.pgm"))
for f in files:
    png(target / (f.stem + ".png"), W * SCALE, rows_of(read(f)))
frames = [read(f) for f in files if "swap-" in f.stem and f.stem[-2:].isdigit()]
others = [read(f) for f in files if not ("swap-" in f.stem and f.stem[-2:].isdigit())]
if frames:
    sheet(target / "sheet-swap.png", frames, 4)
for i in range(0, len(others), 12):
    sheet(target / f"sheet-{i // 12 + 1}.png", others[i:i + 12])
print(len(files), "screens in", target)
