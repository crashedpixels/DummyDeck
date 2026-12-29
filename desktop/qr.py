"""QR codes for pairing, with nothing to install: byte mode, error correction level M, up to 106 characters."""

from __future__ import annotations

from typing import List

# Version: (error correction bytes per block, data bytes in each block, centre of the lower right alignment mark)
VERSIONS = {1: (10, [16], 0), 2: (16, [28], 18), 3: (26, [44], 22), 4: (18, [32] * 2, 26), 5: (24, [43] * 2, 30), 6: (16, [27] * 4, 34)}
MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: r * c % 2 + r * c % 3 == 0,
    lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0,
)

EXP, LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    EXP[_i], LOG[_x] = _x, _i
    _x = _x << 1 ^ (0x11D if _x & 0x80 else 0)
EXP[255:510] = EXP[:255]


def _error_correction(data: List[int], count: int) -> List[int]:
    poly = [1]
    for i in range(count):  # multiply by (x - 2^i)
        poly = [a ^ (EXP[LOG[b] + i] if b else 0) for a, b in zip(poly + [0], [0] + poly)]
    rest = data + [0] * count
    for i in range(len(data)):
        lead = rest[i]
        if lead:
            for j, p in enumerate(poly):
                rest[i + j] ^= EXP[LOG[p] + LOG[lead]]
    return rest[len(data):]


def _bits(text: str) -> tuple:
    raw = text.encode()
    version = next((v for v, (_, blocks, _a) in VERSIONS.items() if sum(blocks) >= len(raw) + 2), None)
    if version is None:
        raise ValueError("Too long for a QR code")
    ec, blocks, _a = VERSIONS[version]
    bits = "0100" + f"{len(raw):08b}" + "".join(f"{b:08b}" for b in raw) + "0000"
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(sum(blocks) - len(data))]
    parts = [data[sum(blocks[:i]):sum(blocks[:i + 1])] for i in range(len(blocks))]
    checks = [_error_correction(p, ec) for p in parts]
    mixed = [b for group in (parts, checks) for column in zip(*group) for b in column]
    return version, "".join(f"{b:08b}" for b in mixed)


def _penalty(m: List[List[bool]]) -> int:
    """How hard a pattern is to read: long runs, solid blocks, shapes like a corner mark, too much of one colour."""
    size, score = len(m), 0
    for lines in (m, list(zip(*m))):
        for line in lines:
            text = "".join("1" if v else "0" for v in line)
            runs = text.replace("01", "0 1").replace("10", "1 0").split()
            score += sum(len(r) - 2 for r in runs if len(r) >= 5)
            score += 40 * (text.count("10111010000") + text.count("00001011101"))
    score += 3 * sum(m[r][c] == m[r + 1][c] == m[r][c + 1] == m[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    dark = sum(map(sum, m)) * 100 / size ** 2
    return score + 10 * int(abs(dark - 50) // 5)


def matrix(text: str) -> List[List[bool]]:
    """Rows of dark (True) and light modules, without the quiet border of 4 that it needs around it."""
    version, bits = _bits(text)
    size, align = version * 4 + 17, VERSIONS[version][2]
    m: List[List[bool]] = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def put(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            m[r][c], fixed[r][c] = dark, True

    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                ring = max(abs(r - 3), abs(c - 3))
                put(top + r, left + c, ring in (0, 1, 3))
    if align:
        for r in range(-2, 3):
            for c in range(-2, 3):
                put(align + r, align + c, max(abs(r), abs(c)) != 1)

    def put_format(mask: int) -> None:
        value = rest = mask << 10  # level M is 00
        for i in range(4, -1, -1):
            if rest >> (i + 10) & 1:
                rest ^= 0x537 << i
        code = (value | rest) ^ 0x5412
        for i in range(15):
            bit = bool(code >> i & 1)
            put(*((i if i < 6 else i + 1, 8) if i < 8 else (size - 15 + i, 8)), bit)
            put(*((8, size - 1 - i) if i < 8 else (8, 7 if i == 8 else 14 - i)), bit)
        put(size - 8, 8, True)

    put_format(0)  # reserves the place
    spots = []
    for right in range(size - 1, 0, -2):
        column = right if right > 6 else right - 1  # skip the line of dots
        rows = range(size - 1, -1, -1) if (size - 1 - right) // 2 % 2 == 0 else range(size)
        spots += [(r, c) for r in rows for c in (column, column - 1) if not fixed[r][c]]
    best = None
    for number, mask in enumerate(MASKS):
        for i, (r, c) in enumerate(spots):
            m[r][c] = (i < len(bits) and bits[i] == "1") != mask(r, c)
        put_format(number)
        score = _penalty(m)
        if best is None or score < best[0]:
            best = (score, [row[:] for row in m])
    return best[1]


def svg(text: str) -> str:
    rows = matrix(text)
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(rows) for c, dark in enumerate(row) if dark)
    side = len(rows) + 8
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {side} {side}" shape-rendering="crispEdges" role="img" '
            f'aria-label="QR code for pairing"><path fill="#fff" d="M0 0h{side}v{side}H0z"/><path d="{path}"/></svg>')
