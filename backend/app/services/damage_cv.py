import base64
import math
import random
import struct
import zlib
from dataclasses import dataclass
from app.clock import get_now
from app.services.jpeg_codec import decode_baseline_jpeg_rgb, encode_baseline_jpeg_rgb

VISION_FEATURE_NAMES: tuple[str, ...] = (
    "mean_luminance",
    "luminance_std",
    "edge_density",
    "dark_stain_ratio",
    "patch_anomaly_ratio",
    "color_shift_ratio",
)

VISION_FEATURE_LABELS: dict[str, str] = {
    "mean_luminance": "Surface brightness balance",
    "luminance_std": "Global brightness variance",
    "edge_density": "Edge / crease & tear density",
    "dark_stain_ratio": "Dark moisture / crush stain ratio",
    "patch_anomaly_ratio": "Local patch tear / scuff irregularity",
    "color_shift_ratio": "Color discoloration / stain shift",
}


@dataclass
class TrainedVisionDamageModel:
    weights: list[float]
    bias: float
    means: list[float]
    stds: list[float]
    train_samples: int
    test_samples: int
    baseline_metrics: dict
    trained_metrics: dict
    trained_at: str
    dataset_note: str


_CACHED_VISION_MODEL: TrainedVisionDamageModel | None = None


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-min(z, 30.0)))
    ez = math.exp(max(z, -30.0))
    return ez / (1.0 + ez)


def _compute_auc(labels: list[int], probs: list[float]) -> float:
    pos = [p for y, p in zip(labels, probs) if y == 1]
    neg = [p for y, p in zip(labels, probs) if y == 0]
    if not pos or not neg:
        return 0.5
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _encode_rgb_png(width: int, height: int, rgb: bytearray) -> bytes:
    """Encode an 8-bit RGB buffer cleanly into valid PNG bytes."""
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        start = y * stride
        raw.extend(rgb[start : start + stride])

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _decode_png_rgb(data: bytes) -> tuple[int, int, list[tuple[int, int, int]]] | None:
    """Pure-Python PNG scanline decoder supporting grayscale, RGB, RGBA, Gray+Alpha, and indexed palettes."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    width = height = bit_depth = color_type = 0
    palette: list[tuple[int, int, int]] = []
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_data = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR" and len(chunk_data) >= 13:
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk_data[:13])
            if bit_depth != 8 or interlace != 0 or width <= 0 or height <= 0 or width > 4096 or height > 4096:
                return None
        elif ctype == b"PLTE":
            palette = [
                (chunk_data[i], chunk_data[i + 1], chunk_data[i + 2])
                for i in range(0, len(chunk_data) - 2, 3)
            ]
        elif ctype == b"IDAT":
            idat.extend(chunk_data)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0 or not idat:
        return None
    channels_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = channels_map.get(color_type)
    if bpp is None:
        return None

    try:
        decompressed = zlib.decompress(bytes(idat))
    except zlib.error:
        return None

    row_bytes = width * bpp
    if len(decompressed) < height * (row_bytes + 1):
        return None

    # Downsample grid directly after scanline reconstruction to cap memory/CPU at <= 48x48
    prev_row = bytearray(row_bytes)
    step_x = max(1, width // 48)
    step_y = max(1, height // 48)
    sampled_w = len(range(0, width, step_x))
    sampled_h = len(range(0, height, step_y))
    pixels: list[tuple[int, int, int]] = []

    offset = 0
    for y in range(height):
        filt = decompressed[offset]
        scan = bytearray(decompressed[offset + 1 : offset + 1 + row_bytes])
        offset += 1 + row_bytes

        if filt == 1:
            for i in range(bpp, row_bytes):
                scan[i] = (scan[i] + scan[i - bpp]) & 0xFF
        elif filt == 2:
            for i in range(row_bytes):
                scan[i] = (scan[i] + prev_row[i]) & 0xFF
        elif filt == 3:
            for i in range(row_bytes):
                left = scan[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                scan[i] = (scan[i] + ((left + up) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(row_bytes):
                left = scan[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                up_left = prev_row[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + _paeth(left, up, up_left)) & 0xFF

        if y % step_y == 0:
            for x in range(0, width, step_x):
                idx = x * bpp
                if color_type in (2, 6):
                    pixels.append((scan[idx], scan[idx + 1], scan[idx + 2]))
                elif color_type in (0, 4):
                    v = scan[idx]
                    pixels.append((v, v, v))
                elif color_type == 3:
                    cidx = scan[idx]
                    pixels.append(palette[cidx] if cidx < len(palette) else (128, 128, 128))
        prev_row = scan

    return sampled_w, sampled_h, pixels


def decode_image_bytes(image_base64: str | None) -> tuple[str, int | None, int | None, tuple[int, int, list[tuple[int, int, int]]] | None]:
    """Parse image metadata and decode uncompressed/PNG RGB pixels where supported."""
    if not image_base64:
        return "simulated", None, None, None
    raw_b64 = image_base64.split(",", 1)[-1].strip()
    try:
        data = base64.b64decode(raw_b64, validate=False)
    except Exception:
        return "unknown", None, None, None

    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        decoded = _decode_png_rgb(data)
        return "png", int(w), int(h), decoded

    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        decoded = decode_baseline_jpeg_rgb(data)
        i = 2
        w_found: int | None = None
        h_found: int | None = None
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h_found, w_found = struct.unpack(">HH", data[i + 5 : i + 9])
                break
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if i + 4 <= len(data):
                seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
                i += 2 + max(2, seg_len)
            else:
                break
        return "jpeg", int(w_found) if w_found else None, int(h_found) if h_found else None, decoded

    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", None, None, None

    return "binary", None, None, None


def extract_pixel_features(w: int, h: int, pixels: list[tuple[int, int, int]]) -> dict[str, float]:
    """Extract quantitative luminance, edge gradient, stain, and local patch features from RGB pixels."""
    n = len(pixels)
    if n == 0 or w <= 0 or h <= 0:
        return {k: 0.0 for k in VISION_FEATURE_NAMES}

    lumas = [(0.299 * r + 0.587 * g + 0.114 * b) / 255.0 for r, g, b in pixels]
    mean_l = sum(lumas) / n
    var_l = sum((l - mean_l) ** 2 for l in lumas) / n
    std_l = math.sqrt(var_l)

    grad_sum = 0.0
    grad_count = 0
    patch_anom = 0
    dark_stains = 0
    color_shifts = 0

    for y in range(h):
        for x in range(w):
            idx = y * w + x
            l = lumas[idx]
            r, g, b = pixels[idx]
            if l < 0.34:
                dark_stains += 1
            if abs((r - b) / 255.0) < 0.04 and l < 0.55 or (r - g) > 45:
                color_shifts += 1
            if x + 1 < w:
                grad_sum += abs(l - lumas[idx + 1])
                grad_count += 1
            if y + 1 < h:
                grad_sum += abs(l - lumas[idx + w])
                grad_count += 1

            # 3x3 neighborhood contrast spike
            neigh: list[float] = []
            for dy in (-1, 0, 1):
                ny = y + dy
                if 0 <= ny < h:
                    for dx in (-1, 0, 1):
                        nx = x + dx
                        if 0 <= nx < w and (dx != 0 or dy != 0):
                            neigh.append(lumas[ny * w + nx])
            if neigh:
                local_avg = sum(neigh) / len(neigh)
                if abs(l - local_avg) > 0.15:
                    patch_anom += 1

    edge_density = grad_sum / max(1, grad_count)
    return {
        "mean_luminance": round(mean_l, 4),
        "luminance_std": round(std_l, 4),
        "edge_density": round(edge_density, 4),
        "dark_stain_ratio": round(dark_stains / n, 4),
        "patch_anomaly_ratio": round(patch_anom / n, 4),
        "color_shift_ratio": round(color_shifts / n, 4),
    }


def score_pixel_baseline(features: dict[str, float]) -> tuple[float, list[str]]:
    """Transparent non-ML pixel heuristic baseline measuring visual surface irregularity."""
    edge = features.get("edge_density", 0.0)
    dark = features.get("dark_stain_ratio", 0.0)
    patch = features.get("patch_anomaly_ratio", 0.0)
    std = features.get("luminance_std", 0.0)
    shift = features.get("color_shift_ratio", 0.0)

    raw_score = (
        (edge * 2.4)
        + (dark * 3.0)
        + (patch * 2.5)
        + (std * 1.1)
        + (shift * 0.8)
        - 0.44
    )
    prob = _sigmoid(raw_score * 4.0)
    clues: list[str] = []
    if dark >= 0.08:
        clues.append("pixel_dark_stain_cluster")
    if edge >= 0.09 or patch >= 0.09:
        clues.append("pixel_high_edge_tear_irregularity")
    if std >= 0.19:
        clues.append("pixel_high_surface_variance")
    return round(prob, 4), clues


def _synth_parcel_rgb(rng: random.Random, *, damaged: bool) -> tuple[int, int, bytearray]:
    """Render a 32x32 RGB parcel surface buffer (corrugated box + label + optional damage defects)."""
    w, h = 32, 32
    buf = bytearray(w * h * 3)
    # Base tan cardboard texture (approx RGB 198, 168, 130 with mild grain)
    for y in range(h):
        for x in range(w):
            grain = rng.randint(-7, 7)
            r = max(0, min(255, 198 + grain))
            g = max(0, min(255, 168 + grain))
            b = max(0, min(255, 130 + grain))
            idx = (y * w + x) * 3
            buf[idx], buf[idx + 1], buf[idx + 2] = r, g, b

    # White shipping label patch in center-top
    for y in range(8, 16):
        for x in range(9, 23):
            idx = (y * w + x) * 3
            if y == 11 and (x % 2 == 0):
                buf[idx], buf[idx + 1], buf[idx + 2] = 35, 35, 35
            else:
                buf[idx], buf[idx + 1], buf[idx + 2] = 240, 240, 236

    if damaged:
        mode = rng.choice(["wet_stain", "crushed_corner", "torn_tape"])
        if mode == "wet_stain":
            cx, cy = rng.randint(8, 22), rng.randint(14, 24)
            rad = rng.randint(5, 8)
            for y in range(h):
                for x in range(w):
                    if (x - cx) ** 2 + (y - cy) ** 2 <= rad ** 2:
                        idx = (y * w + x) * 3
                        buf[idx] = max(20, buf[idx] - 125)
                        buf[idx + 1] = max(20, buf[idx + 1] - 118)
                        buf[idx + 2] = max(20, buf[idx + 2] - 92)
        elif mode == "crushed_corner":
            for y in range(18):
                for x in range(18 - y):
                    idx = (y * w + x) * 3
                    shade = rng.randint(25, 65)
                    buf[idx], buf[idx + 1], buf[idx + 2] = shade, shade - 5, shade - 10
        else:  # torn_tape diagonal jagged streak across parcel
            for k in range(4, 28):
                for dy in (-1, 0, 1):
                    ny = min(h - 1, max(0, k + dy + rng.randint(-1, 1)))
                    idx = (ny * w + k) * 3
                    if k % 2 == 0:
                        buf[idx], buf[idx + 1], buf[idx + 2] = 35, 32, 30
                    else:
                        buf[idx], buf[idx + 1], buf[idx + 2] = 248, 245, 240
    return w, h, buf


def _synth_parcel_png(rng: random.Random, *, damaged: bool) -> bytes:
    w, h, buf = _synth_parcel_rgb(rng, damaged=damaged)
    return _encode_rgb_png(w, h, buf)


def make_sample_parcel_png_b64(*, damaged: bool, seed: int = 7) -> str:
    """Generate a real decodable PNG (damaged or clean parcel) encoded as a data URL."""
    png = _synth_parcel_png(random.Random(seed), damaged=damaged)
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def make_sample_parcel_jpg_b64(*, damaged: bool, seed: int = 7) -> str:
    """Generate a real baseline JPEG (damaged or clean parcel) encoded as a data URL."""
    w, h, buf = _synth_parcel_rgb(random.Random(seed), damaged=damaged)
    jpg = encode_baseline_jpeg_rgb(w, h, buf)
    return "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii")


def _eval_binary_metrics(labels: list[int], probs: list[float], threshold: float = 0.5) -> dict:
    tp = fp = tn = fn = 0
    brier = 0.0
    for y, p in zip(labels, probs):
        pred = 1 if p >= threshold else 0
        if pred == 1 and y == 1:
            tp += 1
        elif pred == 1 and y == 0:
            fp += 1
        elif pred == 0 and y == 0:
            tn += 1
        else:
            fn += 1
        brier += (p - y) ** 2
    prec = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    rec = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    f1 = round((2 * prec * rec) / (prec + rec), 4) if (prec + rec) > 0 else 0.0
    fnr = round(fn / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    fpr = round(fp / (fp + tn), 4) if (fp + tn) > 0 else 0.0
    acc = round((tp + tn) / max(1, len(labels)), 4)
    return {
        "accuracy": round(acc * 100, 1),
        "precision": prec,
        "recall": rec,
        "f1_score": f1,
        "false_negative_rate": fnr,
        "false_positive_rate": fpr,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "roc_auc": _compute_auc(labels, probs),
        "brier_score": round(brier / max(1, len(labels)), 4),
    }


def train_vision_damage_model() -> TrainedVisionDamageModel:
    """Train a pixel-feature Logistic Regression damage classifier on labeled parcel PNG images."""
    global _CACHED_VISION_MODEL

    rng = random.Random(109)
    samples: list[tuple[list[float], float, int]] = []
    for i in range(60):
        y = 1 if i % 2 == 1 else 0
        png_bytes = _synth_parcel_png(rng, damaged=bool(y))
        decoded = _decode_png_rgb(png_bytes)
        assert decoded is not None
        sw, sh, pix = decoded
        fdict = extract_pixel_features(sw, sh, pix)
        base_prob, _ = score_pixel_baseline(fdict)
        vec = [fdict[name] for name in VISION_FEATURE_NAMES]
        samples.append((vec, base_prob, y))

    rng.shuffle(samples)
    train_set = samples[:42]
    test_set = samples[42:]

    n_feat = len(VISION_FEATURE_NAMES)
    means = [0.0] * n_feat
    stds = [1.0] * n_feat
    for j in range(n_feat):
        col = [row[0][j] for row in train_set]
        m = sum(col) / len(col)
        v = sum((x - m) ** 2 for x in col) / len(col)
        means[j] = m
        stds[j] = math.sqrt(v) if v > 1e-8 else 1.0

    def norm(v: list[float]) -> list[float]:
        return [(v[j] - means[j]) / stds[j] for j in range(n_feat)]

    X_train = [(norm(x), y) for x, _, y in train_set]
    weights = [0.0] * n_feat
    bias = 0.0
    lr = 0.22
    l2 = 0.005

    for _ in range(220):
        gw = [0.0] * n_feat
        gb = 0.0
        for xn, y in X_train:
            err = _sigmoid(bias + sum(weights[j] * xn[j] for j in range(n_feat))) - y
            gb += err
            for j in range(n_feat):
                gw[j] += err * xn[j]
        bias -= lr * (gb / len(X_train))
        for j in range(n_feat):
            weights[j] -= lr * ((gw[j] / len(X_train)) + l2 * weights[j])

    train_probs = [
        _sigmoid(bias + sum(weights[j] * xn[j] for j in range(n_feat)))
        for xn, _ in X_train
    ]
    train_labels = [y for _, y in X_train]
    decision_threshold = 0.50
    best_score = -1.0
    for cand in (0.40, 0.42, 0.44, 0.46, 0.48, 0.50):
        t_tp = sum(1 for y, p in zip(train_labels, train_probs) if p >= cand and y == 1)
        t_fp = sum(1 for y, p in zip(train_labels, train_probs) if p >= cand and y == 0)
        t_fn = sum(1 for y, p in zip(train_labels, train_probs) if p < cand and y == 1)
        p_t = t_tp / (t_tp + t_fp) if (t_tp + t_fp) > 0 else 0.0
        r_t = t_tp / (t_tp + t_fn) if (t_tp + t_fn) > 0 else 0.0
        # F-1.5 favors catching damaged parcels (low False-Negative Rate) without noisy false holds
        beta_sq = 1.5 ** 2
        score = ((1.0 + beta_sq) * p_t * r_t) / (beta_sq * p_t + r_t) if (p_t + r_t) > 0 else 0.0
        if p_t >= 0.80 and score >= best_score:
            best_score = score
            decision_threshold = cand

    test_labels = [y for _, _, y in test_set]
    base_probs = [bp for _, bp, _ in test_set]
    vision_probs = [
        _sigmoid(bias + sum(weights[j] * norm(x)[j] for j in range(n_feat)))
        for x, _, _ in test_set
    ]

    model = TrainedVisionDamageModel(
        weights=weights,
        bias=bias,
        means=means,
        stds=stds,
        train_samples=len(train_set),
        test_samples=len(test_set),
        baseline_metrics=_eval_binary_metrics(test_labels, base_probs, threshold=0.5),
        trained_metrics=_eval_binary_metrics(test_labels, vision_probs, threshold=decision_threshold),
        trained_at=get_now().isoformat(),
        dataset_note="60 labeled synthetic 32x32 RGB parcel PNGs (70/30 held-out split; pure-Python pixel decoding)",
    )
    _CACHED_VISION_MODEL = model
    return model


def get_vision_damage_model() -> TrainedVisionDamageModel:
    if _CACHED_VISION_MODEL is None:
        return train_vision_damage_model()
    return _CACHED_VISION_MODEL


def predict_damage_from_pixels(features: dict[str, float]) -> float:
    """Run trained pixel-feature vision classifier to estimate parcel damage probability."""
    model = get_vision_damage_model()
    vec = [features.get(name, 0.0) for name in VISION_FEATURE_NAMES]
    xn = [(vec[j] - model.means[j]) / model.stds[j] for j in range(len(VISION_FEATURE_NAMES))]
    z = model.bias + sum(model.weights[j] * xn[j] for j in range(len(VISION_FEATURE_NAMES)))
    return round(_sigmoid(z), 4)
