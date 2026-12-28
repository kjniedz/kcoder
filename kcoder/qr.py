"""A QR code in the terminal, for pairing a phone with a computer that has no screen.

Byte mode, error correction M (the same the app's page uses), versions 1 to 20:
enough for the pairing address. `matrix(text)` gives the modules, `terminal(text)`
draws them with half blocks, two rows to a line.
"""

from __future__ import annotations

# version: (error correction codewords per block, [(blocks, data codewords per block), ...]) at level M
_BLOCKS = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
    11: (30, [(1, 50), (4, 51)]), 12: (22, [(6, 36), (2, 37)]), 13: (22, [(8, 37), (1, 38)]), 14: (24, [(4, 40), (5, 41)]), 15: (24, [(5, 41), (5, 42)]),
    16: (28, [(7, 45), (3, 46)]), 17: (28, [(10, 46), (1, 47)]), 18: (26, [(9, 43), (4, 44)]), 19: (26, [(3, 44), (11, 45)]), 20: (26, [(3, 41), (13, 42)]),
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
          11: [6, 30, 54], 12: [6, 32, 58], 13: [6, 34, 62], 14: [6, 26, 46, 66], 15: [6, 26, 48, 70], 16: [6, 26, 50, 74], 17: [6, 30, 54, 78],
          18: [6, 30, 56, 82], 19: [6, 30, 58, 86], 20: [6, 34, 62, 90]}
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]
_MASKS = [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
          lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
          lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0, lambda r, c: ((r * c) % 3 + (r + c) % 2) % 2 == 0]


class QrError(Exception):
    pass


def _ec(data: list, n: int) -> list:
    gen = [1]
    for i in range(n):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _EXP[_LOG[g] + i] if g else 0
        gen = nxt
    rem = list(data) + [0] * n
    for i in range(len(data)):
        f = rem[i]
        if f:
            for j in range(1, len(gen)):
                if gen[j]:
                    rem[i + j] ^= _EXP[_LOG[gen[j]] + _LOG[f]]
    return rem[len(data):]


def _codewords(raw: bytes) -> tuple:
    for v in range(1, 21):
        ec, groups = _BLOCKS[v]
        cap = sum(n * k for n, k in groups)
        count_bits = 8 if v < 10 else 16
        if 4 + count_bits + 8 * len(raw) <= cap * 8:
            break
    else:
        raise QrError("too long for a QR code here")
    bits = [0, 1, 0, 0] + [(len(raw) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for b in raw:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    data = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0
    while len(data) < cap:
        data.append((0xEC, 0x11)[pad % 2])
        pad += 1
    blocks, pos = [], 0
    for n, k in groups:
        for _ in range(n):
            blocks.append(data[pos:pos + k])
            pos += k
    ecs = [_ec(b, ec) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec):
        out += [e[i] for e in ecs]
    return v, out


def _bch(value: int, poly: int, bits: int) -> int:
    d = value << bits
    top = poly.bit_length()
    while d.bit_length() >= top:
        d ^= poly << (d.bit_length() - top)
    return (value << bits) | d


def _base(v: int) -> tuple:
    """The fixed patterns of a version: (modules, reserved)."""
    n = 17 + 4 * v
    m = [[0] * n for _ in range(n)]
    res = [[False] * n for _ in range(n)]

    def put(r, c, val):
        if 0 <= r < n and 0 <= c < n:
            m[r][c] = val
            res[r][c] = True
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                inside = 0 <= r <= 6 and 0 <= c <= 6
                dark = inside and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))
                put(r0 + r, c0 + c, 1 if dark else 0)
    for i in range(8, n - 8):
        put(6, i, 1 - i % 2)
        put(i, 6, 1 - i % 2)
    pos = _ALIGN[v]
    for r0 in pos:
        for c0 in pos:
            if (r0, c0) in ((6, 6), (6, pos[-1]), (pos[-1], 6)):
                continue          # a finder pattern is there
            for r in range(-2, 3):
                for c in range(-2, 3):
                    put(r0 + r, c0 + c, 1 if max(abs(r), abs(c)) != 1 else 0)
    for i in range(9):          # the format areas, filled per mask
        put(8, i, m[8][i])
        put(i, 8, m[i][8])
    for i in range(8):
        put(8, n - 1 - i, 0)
        put(n - 1 - i, 8, 0)
    put(n - 8, 8, 1)             # the dark module
    if v >= 7:
        info = _bch(v, 0x1F25, 12)
        for i in range(18):
            bit = (info >> i) & 1
            put(i // 3, n - 11 + i % 3, bit)
            put(n - 11 + i % 3, i // 3, bit)
    return m, res


def _format(m: list, mask: int) -> None:
    n = len(m)
    info = _bch((0b00 << 3) | mask, 0x537, 10) ^ 0x5412          # level M is 00
    for i in range(15):
        bit = (info >> i) & 1
        # around the top-left finder
        if i < 6:
            m[i][8] = bit
        elif i < 8:
            m[i + 1][8] = bit
        else:
            m[n - 15 + i][8] = bit
        if i < 8:
            m[8][n - 1 - i] = bit
        elif i < 9:
            m[8][15 - i - 1 + 1] = bit
        else:
            m[8][15 - i - 1] = bit
    m[n - 8][8] = 1


def _penalty(m: list) -> int:
    n = len(m)
    score = 0
    for r in range(n):
        for c in range(n):
            same = 0
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    if (dr or dc) and 0 <= r + dr < n and 0 <= c + dc < n and m[r + dr][c + dc] == m[r][c]:
                        same += 1
            if same > 5:
                score += 3 + same - 5
    for r in range(n - 1):
        for c in range(n - 1):
            s = m[r][c] + m[r + 1][c] + m[r][c + 1] + m[r + 1][c + 1]
            if s in (0, 4):
                score += 3
    for r in range(n):
        for c in range(n - 6):
            if m[r][c] and not m[r][c + 1] and m[r][c + 2] and m[r][c + 3] and m[r][c + 4] and not m[r][c + 5] and m[r][c + 6]:
                score += 40
    for c in range(n):
        for r in range(n - 6):
            if m[r][c] and not m[r + 1][c] and m[r + 2][c] and m[r + 3][c] and m[r + 4][c] and not m[r + 5][c] and m[r + 6][c]:
                score += 40
    dark = sum(sum(row) for row in m)
    score += abs(100 * dark // (n * n) - 50) // 5 * 10
    return score


def matrix(text: str, mask: int | None = None) -> list:
    """The code as rows of 0 / 1. `mask` picks one of the eight masks (tests); by default the best one."""
    v, cw = _codewords(text.encode("utf-8"))
    base, res = _base(v)
    n = len(base)
    bits = []
    for b in cw:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    best = None
    for k in ([mask] if mask is not None else range(8)):
        m = [row[:] for row in base]
        fn = _MASKS[k]
        i, up, c = 0, True, n - 1
        while c > 0:
            if c == 6:
                c -= 1
            rows = range(n - 1, -1, -1) if up else range(n)
            for r in rows:
                for cc in (c, c - 1):
                    if res[r][cc]:
                        continue
                    bit = bits[i] if i < len(bits) else 0
                    i += 1
                    m[r][cc] = bit ^ (1 if fn(r, cc) else 0)
            up = not up
            c -= 2
        _format(m, k)
        p = _penalty(m)
        if best is None or p < best[0]:
            best = (p, m)
    return best[1]


def terminal(text: str, margin: int = 2) -> str:
    """The code drawn with half blocks, black on white, for a terminal of either colour."""
    m = matrix(text)
    n = len(m) + 2 * margin
    grid = [[0] * n for _ in range(n)]
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            grid[r + margin][c + margin] = v
    if n % 2:
        grid.append([0] * n)
    lines = []
    for r in range(0, len(grid), 2):
        line = ""
        for c in range(n):
            top, bottom = grid[r][c], grid[r + 1][c]
            line += "█" if top and bottom else "▀" if top else "▄" if bottom else " "
        lines.append("\x1b[30;47m" + line + "\x1b[0m")      # black on white whatever the terminal's own colours are
    return "\n".join(lines)
