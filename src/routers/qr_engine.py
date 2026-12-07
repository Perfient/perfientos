"""
Clean-room ISO/IEC 18004 QR Code SVG encoder for PerfientOS.

Copyright (c) 2026 Perfient Technologies. Zero third-party dependencies.
Supports Byte mode for QR Versions 1 through 10 at Error Correction Levels M and L.
"""
from __future__ import annotations

import itertools


_EC_M = 0  # Format indicator 0b00
_EC_L = 1  # Format indicator 0b01

# Alignment pattern center coordinates per ISO/IEC 18004 Table E.1 (Versions 1..10)
_ALIGNMENT_CENTERS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

# ISO/IEC 18004 Table 9: (ec_codewords_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
_RS_SPEC: dict[tuple[int, int], tuple[int, int, int, int, int]] = {
    (1, _EC_L): (7, 1, 19, 0, 0),
    (1, _EC_M): (10, 1, 16, 0, 0),
    (2, _EC_L): (10, 1, 34, 0, 0),
    (2, _EC_M): (16, 1, 28, 0, 0),
    (3, _EC_L): (15, 1, 55, 0, 0),
    (3, _EC_M): (26, 1, 44, 0, 0),
    (4, _EC_L): (20, 1, 80, 0, 0),
    (4, _EC_M): (18, 2, 32, 0, 0),
    (5, _EC_L): (26, 1, 108, 0, 0),
    (5, _EC_M): (24, 2, 43, 0, 0),
    (6, _EC_L): (18, 2, 68, 0, 0),
    (6, _EC_M): (16, 4, 27, 0, 0),
    (7, _EC_L): (20, 2, 78, 0, 0),
    (7, _EC_M): (18, 4, 31, 0, 0),
    (8, _EC_L): (24, 2, 97, 0, 0),
    (8, _EC_M): (22, 2, 38, 2, 39),
    (9, _EC_L): (30, 2, 116, 0, 0),
    (9, _EC_M): (22, 3, 36, 2, 37),
    (10, _EC_L): (18, 2, 68, 2, 69),
    (10, _EC_M): (26, 4, 43, 1, 44),
}


def _build_gf256_tables() -> tuple[list[int], list[int]]:
    """Precompute GF(256) exp and log lookup tables modulo 0x11D."""
    exp_tbl = [0] * 512
    log_tbl = [0] * 256
    val = 1
    for idx in range(255):
        exp_tbl[idx] = val
        log_tbl[val] = idx
        val <<= 1
        if val & 0x100:
            val ^= 0x11D
    for idx in range(255, 512):
        exp_tbl[idx] = exp_tbl[idx - 255]
    return exp_tbl, log_tbl


_GF_EXP, _GF_LOG = _build_gf256_tables()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(ec_count: int) -> list[int]:
    poly = [1]
    for i in range(ec_count):
        factor = [1, _GF_EXP[i]]
        nxt = [0] * (len(poly) + 1)
        for p_idx, p_val in enumerate(poly):
            for f_idx, f_val in enumerate(factor):
                nxt[p_idx + f_idx] ^= _gf_mul(p_val, f_val)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        lead = buf[i]
        if lead != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], lead)
    return buf[len(data):]


def _select_version_and_ec(payload_len: int) -> tuple[int, int]:
    """Choose the smallest QR version (1..10), preferring ECC M then ECC L."""
    for ec_level in (_EC_M, _EC_L):
        for version in range(1, 11):
            ec_cw, g1_b, g1_d, g2_b, g2_d = _RS_SPEC[(version, ec_level)]
            total_data_cw = g1_b * g1_d + g2_b * g2_d
            count_bits = 8 if version < 10 else 16
            byte_capacity = (total_data_cw * 8 - 4 - count_bits) // 8
            if payload_len <= byte_capacity:
                return version, ec_level
    raise ValueError(f"Payload exceeds Version 10 capacity ({payload_len} bytes)")


def _encode_codewords(payload: bytes, version: int, ec_level: int) -> list[int]:
    ec_cw, g1_b, g1_d, g2_b, g2_d = _RS_SPEC[(version, ec_level)]
    total_data_cw = g1_b * g1_d + g2_b * g2_d
    count_bits = 8 if version < 10 else 16

    bits: list[int] = []

    def push_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(payload), count_bits)
    for b in payload:
        push_bits(b, 8)

    cap_bits = total_data_cw * 8
    terminator_len = min(4, cap_bits - len(bits))
    bits.extend([0] * terminator_len)
    while len(bits) % 8 != 0:
        bits.append(0)

    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(bits) < cap_bits:
        push_bits(pad_cycle[pad_idx % 2], 8)
        pad_idx += 1

    data_bytes = [
        sum(bits[i + b] << (7 - b) for b in range(8))
        for i in range(0, cap_bits, 8)
    ]

    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    pos = 0
    for count, size in ((g1_b, g1_d), (g2_b, g2_d)):
        for _ in range(count):
            chunk = data_bytes[pos : pos + size]
            pos += size
            blocks_data.append(chunk)
            blocks_ec.append(_rs_remainder(chunk, ec_cw))

    interleaved: list[int] = []
    max_data_len = max(len(b) for b in blocks_data)
    for col in range(max_data_len):
        for b in blocks_data:
            if col < len(b):
                interleaved.append(b[col])
    for col in range(ec_cw):
        for b in blocks_ec:
            interleaved.append(b[col])
    return interleaved


def _format_bch(ec_level: int, mask: int) -> int:
    data = ((ec_level & 0x3) << 3) | (mask & 0x7)
    rem = data << 10
    for bit in range(14, 9, -1):
        if (rem >> bit) & 1:
            rem ^= 0x537 << (bit - 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bch(version: int) -> int:
    rem = version << 12
    for bit in range(17, 11, -1):
        if (rem >> bit) & 1:
            rem ^= 0x1F25 << (bit - 12)
    return (version << 12) | rem


def _mask_predicate(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    return (((r + c) % 2 + (r * c) % 3) % 2) == 0


def _build_base_matrix(version: int) -> tuple[list[list[bool | None]], list[list[bool]]]:
    size = 17 + 4 * version
    grid: list[list[bool | None]] = [[None] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        grid[r][c] = dark
        reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = top + dr, left + dc
                if 0 <= rr < size and 0 <= cc < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(rr, cc, bool(in_outer and (on_border or in_center)))

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    centers = _ALIGNMENT_CENTERS[version]
    for cy, cx in itertools.product(centers, centers):
        if grid[cy][cx] is not None:
            continue
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                is_dark = max(abs(dy), abs(dx)) != 1
                set_fn(cy + dy, cx + dx, is_dark)

    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Dark module required by ISO/IEC 18004 Section 7.9.1
    set_fn(4 * version + 9, 8, True)

    # Reserve format areas
    for i in range(9):
        reserved[8][i] = True
        reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
    for i in range(size - 7, size):
        reserved[i][8] = True

    # Version information blocks for Version >= 7
    if version >= 7:
        ver_bits = _version_bch(version)
        for idx in range(18):
            bit = bool((ver_bits >> idx) & 1)
            set_fn(size - 11 + (idx % 3), idx // 3, bit)
            set_fn(idx // 3, size - 11 + (idx % 3), bit)

    return grid, reserved


def _apply_format_and_data(
    version: int,
    ec_level: int,
    mask: int,
    codewords: list[int],
) -> list[list[bool]]:
    size = 17 + 4 * version
    grid, reserved = _build_base_matrix(version)

    fmt = _format_bch(ec_level, mask)
    tl_coords = (
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    )
    split_coords = (
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    )
    for i in range(15):
        bit = bool((fmt >> (14 - i)) & 1)
        r1, c1 = tl_coords[i]
        r2, c2 = split_coords[i]
        grid[r1][c1] = bit
        grid[r2][c2] = bit

    stream = [(cw >> shift) & 1 for cw in codewords for shift in range(7, -1, -1)]
    bit_idx = 0
    direction = -1
    col = size - 1
    row = size - 1

    while col > 0:
        if col == 6:
            col -= 1
        while 0 <= row < size:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    val = bool(stream[bit_idx]) if bit_idx < len(stream) else False
                    bit_idx += 1
                    if _mask_predicate(mask, row, c):
                        val = not val
                    grid[row][c] = val
            row += direction
        direction = -direction
        row += direction
        col -= 2

    return [[bool(cell) for cell in line] for line in grid]


def _penalty_score(matrix: list[list[bool]]) -> int:
    size = len(matrix)
    score = 0

    def eval_line(line: list[bool]) -> int:
        pts = 0
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    pts += 3 + (run - 5)
                run = 1
        if run >= 5:
            pts += 3 + (run - 5)

        finder_a = [True, False, True, True, True, False, True, False, False, False, False]
        finder_b = [False, False, False, False, True, False, True, True, True, False, True]
        for i in range(size - 10):
            window = line[i : i + 11]
            if window == finder_a or window == finder_b:
                pts += 40
        return pts

    for r in range(size):
        score += eval_line(matrix[r])
    for c in range(size):
        score += eval_line([matrix[r][c] for r in range(size)])

    for r in range(size - 1):
        for c in range(size - 1):
            v = matrix[r][c]
            if matrix[r][c + 1] == v and matrix[r + 1][c] == v and matrix[r + 1][c + 1] == v:
                score += 3

    dark = sum(1 for row in matrix for cell in row if cell)
    ratio = abs(100.0 * dark / (size * size) - 50.0)
    score += int(ratio // 5) * 10
    return score


def generate_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a boolean QR module matrix (True = dark module)."""
    payload = text.encode("utf-8")
    version, ec_level = _select_version_and_ec(len(payload))
    codewords = _encode_codewords(payload, version, ec_level)

    best_matrix: list[list[bool]] | None = None
    best_penalty: int | None = None
    for mask in range(8):
        candidate = _apply_format_and_data(version, ec_level, mask, codewords)
        penalty = _penalty_score(candidate)
        if best_penalty is None or penalty < best_penalty:
            best_penalty = penalty
            best_matrix = candidate
    return best_matrix  # type: ignore[return-value]


def generate_qr_svg(text: str, size: int = 180, margin: int = 4) -> str:
    """Encode text into an ISO/IEC 18004 QR code SVG string with zero external dependencies."""
    matrix = generate_qr_matrix(text)
    dim = len(matrix) + 2 * margin
    rects = [
        f'<rect x="{c + margin}" y="{r + margin}" width="1" height="1" fill="#000000"/>'
        for r, row in enumerate(matrix)
        for c, is_dark in enumerate(row)
        if is_dark
    ]
    svg_body = "\n".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{size}" height="{size}" style="border-radius: 6px; display: block; shape-rendering: crispEdges;">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
        f'{svg_body}'
        f'</svg>'
    )
