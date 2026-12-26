"""A QR code for a short text, drawn as an SVG path. Pure. Only what TransArr needs: up to 213 bytes, correction level M."""
from __future__ import annotations

# version: (correction words per block, data words of each block, centres of the alignment marks)
_VERSIONS = {
    5: (24, [43] * 2, (6, 30)), 6: (16, [27] * 4, (6, 34)), 7: (18, [31] * 4, (6, 22, 38)),
    8: (22, [38] * 2 + [39] * 2, (6, 24, 42)), 9: (22, [36] * 3 + [37] * 2, (6, 26, 46)), 10: (26, [43] * 4 + [44], (6, 28, 50)),
}
_MASKS = (
    lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: r * c % 2 + r * c % 3 == 0,
    lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0,
)
_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i], _LOG[_x] = _x, _i
    _x = _x << 1 ^ (0x11D if _x & 128 else 0)
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


def _correction(data: list[int], n: int) -> list[int]:
    gen = [1]  # highest power first
    for i in range(n):
        gen = [_mul(a, _EXP[i]) ^ b for a, b in zip([0, *gen], [*gen, 0])]
    rest = data + [0] * n
    for i in range(len(data)):
        lead = rest[i]
        for j, g in enumerate(gen):
            rest[i + j] ^= _mul(g, lead)
    return rest[len(data):]


def _remainder(value: int, poly: int, bits: int) -> int:
    v = value << bits
    while v.bit_length() > bits:
        v ^= poly << (v.bit_length() - bits - 1)
    return value << bits | v


def _words(data: bytes, version: int) -> list[int]:
    n, sizes, _ = _VERSIONS[version]
    room = sum(sizes)
    bits = "0100" + format(len(data), "016b" if version > 9 else "08b") + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(room - len(words))]
    blocks, at = [], 0
    for size in sizes:
        blocks.append(words[at:at + size])
        at += size
    checks = [_correction(b, n) for b in blocks]
    return [b[i] for i in range(max(sizes)) for b in blocks if i < len(b)] + [c[i] for i in range(n) for c in checks]


def _penalty(m: list[list[int]]) -> int:
    size, score = len(m), 0
    for lines in (m, list(zip(*m))):
        for line in lines:
            text = "".join(map(str, line))
            run = 1
            for a, b in zip(text, text[1:] + "x"):
                if a == b:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            score += 40 * sum(text[i:i + 11] in ("10111010000", "00001011101") for i in range(size - 10))
    score += 3 * sum(m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    dark = 100 * sum(map(sum, m)) / size**2
    return score + 10 * int(abs(dark - 50) // 5)


def matrix(text: str) -> list[list[int]]:
    data = text.encode()
    version = next((v for v, (_, sizes, _) in _VERSIONS.items() if len(data) <= sum(sizes) - (3 if v > 9 else 2)), None)
    if version is None:
        raise ValueError("too long for this QR code")
    size = 17 + 4 * version
    base: list[list[int | None]] = [[None] * size for _ in range(size)]
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < size and 0 <= left + c < size:
                    far = max(abs(r - 3), abs(c - 3))
                    base[top + r][left + c] = int(far in (0, 1, 3))
    for r in (centres := _VERSIONS[version][2]):
        for c in centres:
            if base[r][c] is None:
                for y in range(-2, 3):
                    for x in range(-2, 3):
                        base[r + y][c + x] = int(max(abs(y), abs(x)) != 1)
    for i in range(8, size - 8):
        base[6][i] = base[i][6] = int(i % 2 == 0)
    if version >= 7:
        info = _remainder(version, 0x1F25, 12)
        for i in range(18):
            base[i // 3][size - 11 + i % 3] = base[size - 11 + i % 3][i // 3] = info >> i & 1
    around = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(i, 8) for i in range(5, -1, -1)]
    split = [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]
    for r, c in (*around, *split):
        base[r][c] = 0
    base[size - 8][8] = 1

    bits = "".join(format(w, "08b") for w in _words(data, version))
    spots = [
        (r, c) for turn, right in enumerate([*range(size - 1, 6, -2), *range(5, 0, -2)])
        for r in (range(size) if turn % 2 else range(size - 1, -1, -1)) for c in (right, right - 1) if base[r][c] is None
    ]
    best: tuple[int, list[list[int]]] | None = None
    for number, mask in enumerate(_MASKS):
        m = [[v or 0 for v in row] for row in base]
        for i, (r, c) in enumerate(spots):
            m[r][c] = (int(bits[i]) if i < len(bits) else 0) ^ mask(r, c)
        info = _remainder(number, 0x537, 10) ^ 0x5412  # level M is 00
        for i in range(15):
            for r, c in (around[i], split[i]):
                m[r][c] = info >> (14 - i) & 1
        if best is None or _penalty(m) < best[0]:
            best = _penalty(m), m
    return best[1]


def drawing(text: str) -> dict:
    """{"size", "path"} for <svg viewBox="0 0 size size">, with the white edge that readers need."""
    m = matrix(text)
    return {"size": len(m) + 8, "path": "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(m) for c, v in enumerate(row) if v)}
