"""Small dependency-free QR Code SVG encoder for short local pairing payloads.

Implements QR version 3, error correction level L, byte mode, mask pattern 0. It is used only for locally generated pairing invitations; no external service is contacted and no image asset leaves the machine.
"""

from __future__ import annotations

QR_VERSION = 3
QR_SIZE = 17 + 4 * QR_VERSION  # 29 modules
QR_DATA_CODEWORDS = 55
QR_ECC_CODEWORDS = 15


def _gf_tables():
    exp = [0] * 512
    log = [0] * 256
    value = 1
    for index in range(255):
        exp[index] = value
        log[value] = index
        value <<= 1
        if value & 0x100:
            value ^= 0x11D
    for index in range(255, 512):
        exp[index] = exp[index - 255]
    return exp, log


_GF_EXP, _GF_LOG = _gf_tables()


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        new_poly = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            new_poly[j] ^= coeff
            new_poly[j + 1] ^= _gf_mul(coeff, root)
        poly = new_poly
    return poly


def _rs_ecc(data, degree):
    generator = _rs_generator(degree)
    remainder = list(data) + [0] * degree
    for i in range(len(data)):
        factor = remainder[i]
        if factor:
            for j in range(1, len(generator)):
                remainder[i + j] ^= _gf_mul(generator[j], factor)
    return remainder[len(data):]


def _format_bits(ecc_bits, mask):
    data = (ecc_bits << 3) | mask
    rem = data << 10
    for _ in range(5):
        if rem.bit_length() >= 11:
            rem ^= 0x537 << (rem.bit_length() - 11)
    value = ((data << 10) | rem) ^ 0x5412
    return value & 0x7FFF


def encode_matrix(text):
    """Return a 29x29 boolean QR matrix (True = dark) for UTF-8 text up to 53 bytes."""

    data_bytes = text.encode("utf-8")
    if len(data_bytes) > 53:
        raise ValueError("pairing QR payload exceeds version 3-L byte capacity")
    bits = []

    def put(value, length):
        for shift in range(length - 1, -1, -1):
            bits.append((value >> shift) & 1)

    put(0b0100, 4)
    put(len(data_bytes), 8)
    for byte in data_bytes:
        put(byte, 8)
    capacity_bits = QR_DATA_CODEWORDS * 8
    if len(bits) > capacity_bits:
        raise ValueError("pairing QR payload too long")
    put(0, min(4, capacity_bits - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        value = 0
        for bit in bits[i:i + 8]:
            value = (value << 1) | bit
        codewords.append(value)
    pad_index = 0
    while len(codewords) < QR_DATA_CODEWORDS:
        codewords.append(0xEC if pad_index % 2 == 0 else 0x11)
        pad_index += 1
    ecc = _rs_ecc(codewords, QR_ECC_CODEWORDS)
    stream = []
    for byte in codewords + ecc:
        for shift in range(7, -1, -1):
            stream.append((byte >> shift) & 1)

    size = QR_SIZE
    matrix = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_module(row, col, dark):
        if 0 <= row < size and 0 <= col < size:
            matrix[row][col] = bool(dark)
            reserved[row][col] = True

    def reserve(row, col):
        if 0 <= row < size and 0 <= col < size:
            reserved[row][col] = True

    def finder(top, left):
        for r in range(-1, 8):
            for c in range(-1, 8):
                reserve(top + r, left + c)
        for r in range(7):
            for c in range(7):
                dark = r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4)
                set_module(top + r, left + c, dark)

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)

    for i in range(8, size - 8):
        set_module(6, i, i % 2 == 0)
        set_module(i, 6, i % 2 == 0)

    center = 22
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            dist = max(abs(dr), abs(dc))
            set_module(center + dr, center + dc, dist in (0, 2))

    set_module(4 * QR_VERSION + 9, 8, True)

    fmt = _format_bits(0b01, 0)
    for i in range(15):
        bit = ((fmt >> i) & 1) == 1
        if i < 6:
            set_module(i, 8, bit)
        elif i < 8:
            set_module(i + 1, 8, bit)
        else:
            set_module(size - 15 + i, 8, bit)
        if i < 8:
            set_module(8, size - i - 1, bit)
        elif i < 9:
            set_module(8, 15 - i - 1 + 1, bit)
        else:
            set_module(8, 15 - i - 1, bit)

    bit_index = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for c in (col, col - 1):
                if reserved[row][c]:
                    continue
                bit = stream[bit_index] if bit_index < len(stream) else 0
                bit_index += 1
                if (row + c) % 2 == 0:
                    bit ^= 1
                matrix[row][c] = bit == 1
        col -= 2
        upward = not upward
    return matrix


def matrix_to_svg(matrix, border=4, module_px=4):
    """Render a quiet-zone QR SVG with no scripts, external references or active content."""

    size = len(matrix)
    total = size + border * 2
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" width="{px}" height="{px}" role="img" aria-label="Local pairing QR code">'.format(
            total=total, px=total * module_px
        ),
        '<rect width="{0}" height="{0}" fill="#ffffff"/>'.format(total),
        '<path fill="#13201D" d="',
    ]
    for row in range(size):
        col = 0
        while col < size:
            if not matrix[row][col]:
                col += 1
                continue
            start = col
            while col < size and matrix[row][col]:
                col += 1
            parts.append("M{r},{c}h{w}v1h-{w}z".format(r=row + border, c=start + border, w=col - start))
    parts.append('"/></svg>')
    return "".join(parts)


def qr_svg(text):
    return matrix_to_svg(encode_matrix(text))
