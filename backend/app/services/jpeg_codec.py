import math
import struct

_ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10,
    17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63,
)

# Precomputed orthonormal 8x8 IDCT basis matrix C[u][x]
_IDCT_COS: list[list[float]] = [
    [
        (1.0 / math.sqrt(8.0) if u == 0 else 0.5) * math.cos(((2 * x + 1) * u * math.pi) / 16.0)
        for x in range(8)
    ]
    for u in range(8)
]

# Standard Annex K Luminance & Chrominance quantization + Huffman tables for self-contained JPEG encoding
_STD_LUM_QT = [
    8, 6, 6, 7, 6, 5, 8, 7,
    7, 7, 9, 9, 8, 10, 12, 20,
    13, 12, 11, 11, 12, 25, 18, 19,
    15, 20, 29, 26, 31, 30, 29, 26,
    28, 28, 32, 36, 46, 39, 32, 34,
    44, 35, 28, 28, 40, 55, 41, 44,
    48, 49, 52, 52, 52, 31, 39, 57,
    61, 56, 50, 60, 46, 51, 52, 50,
]
_STD_CHR_QT = [
    9, 9, 9, 12, 11, 12, 24, 13,
    13, 24, 50, 33, 28, 33, 50, 50,
    50, 50, 50, 50, 50, 50, 50, 50,
    50, 50, 50, 50, 50, 50, 50, 50,
    50, 50, 50, 50, 50, 50, 50, 50,
    50, 50, 50, 50, 50, 50, 50, 50,
    50, 50, 50, 50, 50, 50, 50, 50,
    50, 50, 50, 50, 50, 50, 50, 50,
]

_DC_LUM_BITS = [0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
_DC_LUM_VALS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
_DC_CHR_BITS = [0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0]
_DC_CHR_VALS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]

_AC_LUM_BITS = [0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D]
_AC_LUM_VALS = [
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12,
    0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07,
    0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xA1, 0x08,
    0x23, 0x42, 0xB1, 0xC1, 0x15, 0x52, 0xD1, 0xF0,
    0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0A, 0x16,
    0x17, 0x18, 0x19, 0x1A, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2A, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39,
    0x3A, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49,
    0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59,
    0x5A, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69,
    0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79,
    0x7A, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8A, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98,
    0x99, 0x9A, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7,
    0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6,
    0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3, 0xC4, 0xC5,
    0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xD2, 0xD3, 0xD4,
    0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA, 0xE1, 0xE2,
    0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8, 0xE9, 0xEA,
    0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8,
    0xF9, 0xFA,
]

_AC_CHR_BITS = [0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77]
_AC_CHR_VALS = [
    0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21,
    0x31, 0x06, 0x12, 0x41, 0x51, 0x07, 0x61, 0x71,
    0x13, 0x22, 0x32, 0x81, 0x08, 0x14, 0x42, 0x91,
    0xA1, 0xB1, 0xC1, 0x09, 0x23, 0x33, 0x52, 0xF0,
    0x15, 0x62, 0x72, 0xD1, 0x0A, 0x16, 0x24, 0x34,
    0xE1, 0x25, 0xF1, 0x17, 0x18, 0x19, 0x1A, 0x26,
    0x27, 0x28, 0x29, 0x2A, 0x35, 0x36, 0x37, 0x38,
    0x39, 0x3A, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48,
    0x49, 0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58,
    0x59, 0x5A, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68,
    0x69, 0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78,
    0x79, 0x7A, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87,
    0x88, 0x89, 0x8A, 0x92, 0x93, 0x94, 0x95, 0x96,
    0x97, 0x98, 0x99, 0x9A, 0xA2, 0xA3, 0xA4, 0xA5,
    0xA6, 0xA7, 0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4,
    0xB5, 0xB6, 0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3,
    0xC4, 0xC5, 0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xD2,
    0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA,
    0xE2, 0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8, 0xE9,
    0xEA, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8,
    0xF9, 0xFA,
]


def _clamp_u8(val: float) -> int:
    if val <= 0:
        return 0
    if val >= 255:
        return 255
    return int(round(val))


def _build_huff_decode_table(counts: list[int], vals: list[int]) -> dict[tuple[int, int], int]:
    table: dict[tuple[int, int], int] = {}
    code = 0
    v_idx = 0
    for bit_len in range(1, 17):
        cnt = counts[bit_len - 1]
        for _ in range(cnt):
            if v_idx < len(vals):
                table[(bit_len, code)] = vals[v_idx]
                v_idx += 1
            code += 1
        code <<= 1
    return table


def _build_huff_encode_table(counts: list[int], vals: list[int]) -> dict[int, tuple[int, int]]:
    table: dict[int, tuple[int, int]] = {}
    code = 0
    v_idx = 0
    for bit_len in range(1, 17):
        for _ in range(counts[bit_len - 1]):
            if v_idx < len(vals):
                table[vals[v_idx]] = (code, bit_len)
                v_idx += 1
            code += 1
        code <<= 1
    return table


class _JpegBitReader:
    def __init__(self, data: bytes, pos: int):
        self.data = data
        self.pos = pos
        self.buf = 0
        self.bits_left = 0

    def align_byte(self) -> None:
        self.buf = 0
        self.bits_left = 0

    def next_bit(self) -> int:
        if self.bits_left == 0:
            if self.pos >= len(self.data):
                raise ValueError("Unexpected end of JPEG entropy stream")
            b = self.data[self.pos]
            self.pos += 1
            if b == 0xFF:
                if self.pos >= len(self.data):
                    raise ValueError("Truncated JPEG marker")
                nxt = self.data[self.pos]
                while nxt == 0xFF and self.pos + 1 < len(self.data):
                    self.pos += 1
                    nxt = self.data[self.pos]
                if nxt == 0x00:
                    self.pos += 1
                elif 0xD0 <= nxt <= 0xD7:
                    # Restart marker reached inside stream — caller restarts on MCU boundary
                    self.pos += 1
                    b = self.data[self.pos] if self.pos < len(self.data) else 0
                    self.pos += 1
                else:
                    self.pos -= 1
                    return 0
            self.buf = b
            self.bits_left = 8
        self.bits_left -= 1
        return (self.buf >> self.bits_left) & 1

    def read_bits(self, count: int) -> int:
        val = 0
        for _ in range(count):
            val = (val << 1) | self.next_bit()
        return val

    def decode_huff(self, table: dict[tuple[int, int], int]) -> int:
        code = 0
        for bit_len in range(1, 17):
            code = (code << 1) | self.next_bit()
            sym = table.get((bit_len, code))
            if sym is not None:
                return sym
        raise ValueError("Invalid Huffman code in JPEG stream")

    def receive_extend(self, ssss: int) -> int:
        if ssss == 0:
            return 0
        val = self.read_bits(ssss)
        if val < (1 << (ssss - 1)):
            val -= (1 << ssss) - 1
        return val


def _idct_8x8(block: list[float], full: bool) -> list[float]:
    if not full:
        # Fast 2x2 low-frequency approximation when image is heavily downsampled (>160px)
        dc = block[0] * _IDCT_COS[0][0] * _IDCT_COS[0][0] + 128.0
        c01 = block[1] * _IDCT_COS[0][0]
        c10 = block[8] * _IDCT_COS[0][0]
        out = [0.0] * 64
        for y in range(8):
            cy = c10 * _IDCT_COS[1][y]
            row_off = y * 8
            for x in range(8):
                out[row_off + x] = dc + cy + c01 * _IDCT_COS[1][x]
        return out

    tmp = [0.0] * 64
    for y in range(8):
        row_off = y * 8
        for x in range(8):
            s = 0.0
            for u in range(8):
                v_coef = block[row_off + u]
                if v_coef:
                    s += v_coef * _IDCT_COS[u][x]
            tmp[row_off + x] = s

    out = [0.0] * 64
    for x in range(8):
        for y in range(8):
            s = 128.0
            for v in range(8):
                t_val = tmp[v * 8 + x]
                if t_val:
                    s += t_val * _IDCT_COS[v][y]
            out[y * 8 + x] = s
    return out


def decode_baseline_jpeg_rgb(data: bytes) -> tuple[int, int, list[tuple[int, int, int]]] | None:
    """Decode baseline sequential JPEG (SOF0) into <=48x48 sampled RGB grid."""
    if len(data) < 20 or data[:2] != b"\xff\xd8":
        return None

    qtables: dict[int, list[int]] = {}
    huff_dc: dict[int, dict[tuple[int, int], int]] = {}
    huff_ac: dict[int, dict[tuple[int, int], int]] = {}
    restart_interval = 0
    width = height = 0
    components: list[dict] = []

    i = 2
    n = len(data)
    sos_pos: int | None = None
    scan_comps: list[tuple[int, int, int]] = []

    while i + 1 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i + 1 < n and data[i + 1] == 0xFF:
            i += 1
        if i + 1 >= n:
            break
        marker = data[i + 1]
        i += 2

        if marker in (0xD8, 0x00, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xD9:
            break
        if i + 2 > n:
            return None
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            return None
        seg = data[i + 2 : i + seg_len]
        i += seg_len

        if marker == 0xDB:  # DQT
            sp = 0
            while sp < len(seg):
                info = seg[sp]
                sp += 1
                prec = (info >> 4) & 0x0F
                tid = info & 0x0F
                step = 2 if prec == 1 else 1
                if sp + 64 * step > len(seg):
                    return None
                vals: list[int] = []
                for k in range(64):
                    if prec == 1:
                        vals.append(struct.unpack(">H", seg[sp + 2 * k : sp + 2 * k + 2])[0])
                    else:
                        vals.append(seg[sp + k])
                sp += 64 * step
                qtables[tid] = vals
        elif marker == 0xC4:  # DHT
            sp = 0
            while sp + 17 <= len(seg):
                tc_th = seg[sp]
                sp += 1
                tc = (tc_th >> 4) & 0x0F
                th = tc_th & 0x0F
                counts = list(seg[sp : sp + 16])
                sp += 16
                total_vals = sum(counts)
                if sp + total_vals > len(seg):
                    return None
                vals = list(seg[sp : sp + total_vals])
                sp += total_vals
                decoded_ht = _build_huff_decode_table(counts, vals)
                if tc == 0:
                    huff_dc[th] = decoded_ht
                else:
                    huff_ac[th] = decoded_ht
        elif marker == 0xDD:  # DRI
            if len(seg) >= 2:
                restart_interval = struct.unpack(">H", seg[:2])[0]
        elif marker == 0xC0:  # SOF0 Baseline DCT
            if len(seg) < 6:
                return None
            precision = seg[0]
            height, width = struct.unpack(">HH", seg[1:5])
            nf = seg[5]
            if precision != 8 or width <= 0 or height <= 0 or width > 4096 or height > 4096 or nf not in (1, 3):
                return None
            if len(seg) < 6 + 3 * nf:
                return None
            components = []
            for k in range(nf):
                cid = seg[6 + 3 * k]
                hv = seg[7 + 3 * k]
                qt_id = seg[8 + 3 * k]
                components.append(
                    {
                        "id": cid,
                        "h": max(1, (hv >> 4) & 0x0F),
                        "v": max(1, hv & 0x0F),
                        "qt": qt_id,
                    }
                )
        elif marker in (0xC1, 0xC2):  # Extended / Progressive unsupported for pixel IDCT
            return None
        elif marker == 0xDA:  # SOS
            if len(seg) < 1:
                return None
            ns = seg[0]
            if len(seg) < 1 + 2 * ns + 3:
                return None
            scan_comps = []
            for k in range(ns):
                cs = seg[1 + 2 * k]
                td_ta = seg[2 + 2 * k]
                scan_comps.append((cs, (td_ta >> 4) & 0x0F, td_ta & 0x0F))
            sos_pos = i
            break

    if not components or sos_pos is None or width <= 0 or height <= 0:
        return None
    if not all(c["qt"] in qtables for c in components):
        return None

    comp_map = {c["id"]: idx for idx, c in enumerate(components)}
    scan_order: list[tuple[int, int, int]] = []
    for cs, td, ta in scan_comps:
        if cs not in comp_map or td not in huff_dc or ta not in huff_ac:
            return None
        scan_order.append((comp_map[cs], td, ta))

    max_h = max(c["h"] for c in components)
    max_v = max(c["v"] for c in components)
    mcu_w = max_h * 8
    mcu_h = max_v * 8
    mcus_x = (width + mcu_w - 1) // mcu_w
    mcus_y = (height + mcu_h - 1) // mcu_h

    step_x = max(1, width // 48)
    step_y = max(1, height // 48)
    sampled_w = len(range(0, width, step_x))
    sampled_h = len(range(0, height, step_y))
    grid: list[tuple[int, int, int]] = [(128, 128, 128)] * (sampled_w * sampled_h)
    full_idct = width <= 160 and height <= 160

    reader = _JpegBitReader(data, sos_pos)
    dc_preds = [0] * len(components)
    mcu_count = 0

    try:
        for my in range(mcus_y):
            y0 = my * mcu_h
            for mx in range(mcus_x):
                x0 = mx * mcu_w
                if restart_interval > 0 and mcu_count > 0 and (mcu_count % restart_interval == 0):
                    reader.align_byte()
                    dc_preds = [0] * len(components)
                    if reader.pos + 1 < len(data) and data[reader.pos] == 0xFF and 0xD0 <= data[reader.pos + 1] <= 0xD7:
                        reader.pos += 2

                comp_blocks: list[list[list[float]]] = [[] for _ in components]
                for c_idx, td, ta in scan_order:
                    c_info = components[c_idx]
                    qt = qtables[c_info["qt"]]
                    dc_tbl = huff_dc[td]
                    ac_tbl = huff_ac[ta]
                    for _bv in range(c_info["v"]):
                        for _bh in range(c_info["h"]):
                            zz = [0.0] * 64
                            ssss = reader.decode_huff(dc_tbl)
                            diff = reader.receive_extend(ssss)
                            dc_preds[c_idx] += diff
                            zz[0] = float(dc_preds[c_idx] * qt[0])

                            k = 1
                            while k < 64:
                                rs = reader.decode_huff(ac_tbl)
                                rrrr = (rs >> 4) & 0x0F
                                ssss = rs & 0x0F
                                if ssss == 0:
                                    if rrrr == 15:
                                        k += 16
                                    else:
                                        break
                                else:
                                    k += rrrr
                                    if k >= 64:
                                        break
                                    val = reader.receive_extend(ssss)
                                    zz[_ZIGZAG[k]] = float(val * qt[k])
                                    k += 1
                            comp_blocks[c_idx].append(_idct_8x8(zz, full=full_idct))

                mcu_count += 1

                # Sample only pixels landing on our downsampled <= 48x48 grid
                gx_start = (x0 + step_x - 1) // step_x
                gx_end = min(sampled_w, (x0 + mcu_w + step_x - 1) // step_x)
                gy_start = (y0 + step_y - 1) // step_y
                gy_end = min(sampled_h, (y0 + mcu_h + step_y - 1) // step_y)
                if gx_start >= gx_end or gy_start >= gy_end:
                    continue

                for gy in range(gy_start, gy_end):
                    py = gy * step_y
                    if py >= height:
                        continue
                    ly = py - y0
                    for gx in range(gx_start, gx_end):
                        px = gx * step_x
                        if px >= width:
                            continue
                        lx = px - x0

                        vals_c: list[float] = []
                        for c_idx, c_info in enumerate(components):
                            sx = (lx * c_info["h"]) // max_h
                            sy = (ly * c_info["v"]) // max_v
                            bx = min(c_info["h"] - 1, sx // 8)
                            by = min(c_info["v"] - 1, sy // 8)
                            blk = comp_blocks[c_idx][by * c_info["h"] + bx]
                            vals_c.append(blk[(sy % 8) * 8 + (sx % 8)])

                        if len(vals_c) == 1:
                            yv = _clamp_u8(vals_c[0])
                            rgb = (yv, yv, yv)
                        else:
                            y_val, cb_val, cr_val = vals_c[0], vals_c[1] - 128.0, vals_c[2] - 128.0
                            r = _clamp_u8(y_val + 1.402 * cr_val)
                            g = _clamp_u8(y_val - 0.344136 * cb_val - 0.714136 * cr_val)
                            b = _clamp_u8(y_val + 1.772 * cb_val)
                            rgb = (r, g, b)
                        grid[gy * sampled_w + gx] = rgb
    except ValueError:
        return None

    return sampled_w, sampled_h, grid


def _fdct_8x8(block: list[float]) -> list[float]:
    tmp = [0.0] * 64
    for y in range(8):
        off = y * 8
        for u in range(8):
            s = 0.0
            for x in range(8):
                s += block[off + x] * _IDCT_COS[u][x]
            tmp[off + u] = s

    out = [0.0] * 64
    for u in range(8):
        for v in range(8):
            s = 0.0
            for y in range(8):
                s += tmp[y * 8 + u] * _IDCT_COS[v][y]
            out[v * 8 + u] = s
    return out


class _JpegBitWriter:
    def __init__(self):
        self.out = bytearray()
        self.buf = 0
        self.bits = 0

    def write_bits(self, code: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bit = (code >> shift) & 1
            self.buf = (self.buf << 1) | bit
            self.bits += 1
            if self.bits == 8:
                self.out.append(self.buf)
                if self.buf == 0xFF:
                    self.out.append(0x00)
                self.buf = 0
                self.bits = 0

    def flush(self) -> bytes:
        if self.bits > 0:
            self.write_bits((1 << (8 - self.bits)) - 1, 8 - self.bits)
        return bytes(self.out)


def _encode_category(val: int) -> tuple[int, int]:
    if val == 0:
        return 0, 0
    mag = abs(val)
    ssss = mag.bit_length()
    bits = val if val > 0 else ((1 << ssss) - 1 + val)
    return ssss, bits


def encode_baseline_jpeg_rgb(width: int, height: int, rgb: bytearray) -> bytes:
    """Encode an 8-bit RGB buffer into a valid baseline sequential JPEG (SOF0 4:4:4)."""
    dc_lum_enc = _build_huff_encode_table(_DC_LUM_BITS, _DC_LUM_VALS)
    dc_chr_enc = _build_huff_encode_table(_DC_CHR_BITS, _DC_CHR_VALS)
    ac_lum_enc = _build_huff_encode_table(_AC_LUM_BITS, _AC_LUM_VALS)
    ac_chr_enc = _build_huff_encode_table(_AC_CHR_BITS, _AC_CHR_VALS)

    out = bytearray(b"\xff\xd8")
    # APP0 JFIF
    out.extend(b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    # DQT Y & C
    out.extend(b"\xff\xdb\x00\x43\x00" + bytes(_STD_LUM_QT))
    out.extend(b"\xff\xdb\x00\x43\x01" + bytes(_STD_CHR_QT))
    # SOF0 (4:4:4)
    out.extend(b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01")

    def write_dht(tc_th: int, bits: list[int], vals: list[int]) -> None:
        seg = bytes([tc_th]) + bytes(bits) + bytes(vals)
        out.extend(b"\xff\xc4" + struct.pack(">H", 2 + len(seg)) + seg)

    write_dht(0x00, _DC_LUM_BITS, _DC_LUM_VALS)
    write_dht(0x10, _AC_LUM_BITS, _AC_LUM_VALS)
    write_dht(0x01, _DC_CHR_BITS, _DC_CHR_VALS)
    write_dht(0x11, _AC_CHR_BITS, _AC_CHR_VALS)

    # SOS
    out.extend(b"\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00")

    bw = _JpegBitWriter()
    dc_prev = [0, 0, 0]

    def encode_block(coeffs: list[float], qt: list[int], c_idx: int, dc_tbl: dict, ac_tbl: dict) -> None:
        dct = _fdct_8x8(coeffs)
        q_zz = [int(round(dct[_ZIGZAG[k]] / qt[k])) for k in range(64)]

        diff = q_zz[0] - dc_prev[c_idx]
        dc_prev[c_idx] = q_zz[0]
        ssss, bits = _encode_category(diff)
        bw.write_bits(*dc_tbl[ssss])
        if ssss > 0:
            bw.write_bits(bits, ssss)

        last_nz = 0
        for k in range(63, 0, -1):
            if q_zz[k] != 0:
                last_nz = k
                break
        zeros = 0
        for k in range(1, last_nz + 1):
            val = q_zz[k]
            if val == 0:
                zeros += 1
                if zeros == 16:
                    bw.write_bits(*ac_tbl[0xF0])
                    zeros = 0
            else:
                s_ac, b_ac = _encode_category(val)
                bw.write_bits(*ac_tbl[(zeros << 4) | s_ac])
                bw.write_bits(b_ac, s_ac)
                zeros = 0
        if last_nz < 63:
            bw.write_bits(*ac_tbl[0x00])

    for by in range(0, height, 8):
        for bx in range(0, width, 8):
            y_blk: list[float] = []
            cb_blk: list[float] = []
            cr_blk: list[float] = []
            for dy in range(8):
                sy = min(height - 1, by + dy)
                for dx in range(8):
                    sx = min(width - 1, bx + dx)
                    idx = (sy * width + sx) * 3
                    r, g, b = rgb[idx], rgb[idx + 1], rgb[idx + 2]
                    y_blk.append((0.299 * r + 0.587 * g + 0.114 * b) - 128.0)
                    cb_blk.append((-0.168736 * r - 0.331264 * g + 0.5 * b))
                    cr_blk.append((0.5 * r - 0.418688 * g - 0.081312 * b))
            encode_block(y_blk, _STD_LUM_QT, 0, dc_lum_enc, ac_lum_enc)
            encode_block(cb_blk, _STD_CHR_QT, 1, dc_chr_enc, ac_chr_enc)
            encode_block(cr_blk, _STD_CHR_QT, 2, dc_chr_enc, ac_chr_enc)

    out.extend(bw.flush())
    out.extend(b"\xff\xd9")
    return bytes(out)
