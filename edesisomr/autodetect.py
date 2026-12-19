"""Şablonsuz otomatik blok tespiti (saf algoritma, I/O yok).

Varsayım: form blokları 4 köşesinde siyah dolu kare olan dikdörtgenlerdir; blok içinde
düzenli bir baloncuk ızgarası vardır.

Adımlar (tek sayfa):
1. Siyah dolu kareler bulunur (QR bölgesi ve içi boş kareler, ör. QR bulucu desenleri hariç).
2. Kareler 4'lü dikdörtgenlere gruplanır (eksenlere yakın hizalı, içinde başka kare yok).
3. Her aday dikdörtgen perspektifle kanonik görüntüye çevrilir; baloncuklar (Hough daire)
   bulunur, x ve y merkezleri kümelenir, düzenli aralıklı satır/sütunlar doğrusal fit ile
   ölçülür. Izgarası düzensiz aday elenir.
4. Blok türü: 10 satır -> digits, 4-5 sütun -> choices (ikisi birden ise kenar boşluğuna göre).

Çok sayfa: `merge_detections` birkaç sayfanın sonucunu birleştirir (medyan) ve tutarlılığı
denetler; `build_template` şema ile uyumlu şablon sözlüğü üretir.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import cv2
import numpy as np

from .register import find_square_candidates, warp_block

PAGE_W_MM = 210.0  # sayfa genişliği varsayımı (A4); ölçek bundan çıkar
CANON_PX_PER_MM = 6.0
SQUARE_MM_RANGE = (2.0, 9.0)
MIN_BLOCK_MM = 12.0  # köşe merkezleri arası en küçük kenar
BUBBLE_R_MM = (1.0, 2.8)
CHOICE_LABELS = ["A", "B", "C", "D", "E"]


@dataclass
class Sq:
    x: float
    y: float
    side: float


@dataclass
class Grid:
    rows: int
    cols: int
    col_x: list[float]  # kanonik görüntüye göre normalize (0..1)
    row_y: list[float]
    radius_mm: float
    coverage: float  # bulunan baloncuk / (rows*cols)
    residual_mm: float  # fit artığı (RMS)
    pitch_mm: tuple[float, float]  # (sütun, satır) aralığı


@dataclass
class Block:
    corners: np.ndarray  # (4,2) tl,tr,br,bl kare merkezleri (sayfa px)
    size_mm: tuple[float, float]
    grid: Grid
    type: str  # digits | choices
    confidence: float
    title: str = ""  # başlık OCR metni (ham)
    name: str = ""
    display: str = ""


@dataclass
class PageDetection:
    width: int
    height: int
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    squares: list[Sq] = field(default_factory=list)
    confidence: float = 0.0


# ---------------------------------------------------------------------------
# 1) Kareler
# ---------------------------------------------------------------------------

def qr_box(gray: np.ndarray, margin: float = 0.12) -> tuple[float, float, float, float] | None:
    """QR kodun (genişletilmiş) sınır kutusu; bulunamazsa None."""
    try:
        ok, pts = cv2.QRCodeDetector().detect(gray)
    except cv2.error:
        return None
    if not ok or pts is None:
        return None
    p = pts.reshape(-1, 2)
    x0, y0 = p.min(axis=0)
    x1, y1 = p.max(axis=0)
    m = margin * max(x1 - x0, y1 - y0)
    return (float(x0 - m), float(y0 - m), float(x1 + m), float(y1 + m))


def find_squares(gray: np.ndarray, px_per_mm: float,
                 exclude: tuple[float, float, float, float] | None = None) -> list[Sq]:
    """Siyah, içi dolu, kareye yakın konturlar; baskın boyut kümesi döner."""
    # Eşik: en koyu mürekkep ile kâğıt arasının ortası (düşük kontrastlı taramaya uyum),
    # Otsu'yu aşmadan. Normal taramada ~110-140.
    g = cv2.medianBlur(gray, 3)
    dark, paper = np.percentile(g, [0.3, 60])
    otsu, _ = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = min(float(otsu), (float(dark) + float(paper)) / 2.0)
    _, bw = cv2.threshold(g, thr, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    lo, hi = SQUARE_MM_RANGE[0] * px_per_mm, SQUARE_MM_RANGE[1] * px_per_mm
    out: list[Sq] = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if not (lo * 0.8 <= max(w, h) <= hi * 1.5):
            continue
        (cx, cy), (rw, rh), _ = cv2.minAreaRect(c)
        if rw <= 0 or rh <= 0 or not (0.75 <= rw / rh <= 1.33):
            continue
        side = (rw + rh) / 2.0
        if not (lo <= side <= hi):
            continue
        area = cv2.contourArea(c)
        if area / (rw * rh) < 0.85:  # daire ~0.785
            continue
        # İçi dolu mu? (QR bulucu deseni gibi halkaları ele)
        mask = np.zeros((h, w), np.uint8)
        cv2.drawContours(mask, [c - [x, y]], -1, 255, -1)
        inside = cv2.countNonZero(cv2.bitwise_and(bw[y:y + h, x:x + w], mask))
        if inside < 0.8 * cv2.countNonZero(mask):
            continue
        if exclude and exclude[0] <= cx <= exclude[2] and exclude[1] <= cy <= exclude[3]:
            continue
        out.append(Sq(float(cx), float(cy), float(side)))
    if not out:
        return out
    # Baskın boyut: köşe kareleri aynı boyuttadır.
    sides = np.array([s.side for s in out])
    best = max(out, key=lambda s: int(np.sum(np.abs(sides - s.side) <= 0.2 * s.side)))
    m = float(np.median([s.side for s in out if abs(s.side - best.side) <= 0.2 * best.side]))
    return [s for s in out if abs(s.side - m) <= 0.15 * m]


def snap_to_reader(gray: np.ndarray, squares: list[Sq], px_per_mm: float) -> list[Sq]:
    """Kare merkezlerini okuma adımının (register.find_square_candidates) bulduğu merkezlere
    oturtur. Izgara köşe merkezlerine göre normalize edildiğinden, tespit ve okuma aynı
    merkez tanımını kullanmalıdır (aksi halde ~0.1 mm sistematik kayma olur)."""
    if not squares:
        return squares
    side_mm = float(np.median([s.side for s in squares])) / px_per_mm
    ref = find_square_candidates(gray, px_per_mm, side_mm)
    if not ref:
        return squares
    rp = np.array([[r.x, r.y] for r in ref])
    out = []
    for s in squares:
        d = np.hypot(rp[:, 0] - s.x, rp[:, 1] - s.y)
        i = int(np.argmin(d))
        out.append(Sq(float(rp[i, 0]), float(rp[i, 1]), s.side) if d[i] <= 1.0 * px_per_mm else s)
    return out


# ---------------------------------------------------------------------------
# 2) Dikdörtgen gruplama
# ---------------------------------------------------------------------------

def estimate_rotation(squares: list[Sq], px_per_mm: float) -> float:
    """Sayfa dönmesi (radyan): yatay komşu kare çiftlerinin açılarının medyanı."""
    pts = np.array([[s.x, s.y] for s in squares])
    angles = []
    for i, p in enumerate(pts):
        d = pts - p
        ok = (d[:, 0] > MIN_BLOCK_MM * px_per_mm) & (np.abs(d[:, 1]) < 0.1 * d[:, 0])
        if ok.any():
            j = np.flatnonzero(ok)[np.argmin(d[ok, 0])]
            angles.append(np.arctan2(d[j, 1], d[j, 0]))
    return float(np.median(angles)) if angles else 0.0


def group_rectangles(squares: list[Sq], px_per_mm: float) -> list[tuple[int, int, int, int]]:
    """Kareleri (tl, tr, br, bl) indeks dörtlülerine gruplar.

    Aday dikdörtgen: sağında aynı hizada bir kare (tr), altında aynı hizada bir kare (bl) ve
    tr + bl - tl tahmininde bir kare (br) bulunmalı; içinde başka kare olmamalı.
    Çakışan adaylar arasından seçim çağıranın işidir (ızgara doğrulaması ile).
    """
    if len(squares) < 4:
        return []
    th = estimate_rotation(squares, px_per_mm)
    c, s = np.cos(-th), np.sin(-th)
    P = np.array([[q.x, q.y] for q in squares]) @ np.array([[c, s], [-s, c]])  # döndürülmüş
    tol = 2.5 * px_per_mm
    min_side = MIN_BLOCK_MM * px_per_mm
    out = []
    n = len(P)
    for a in range(n):
        ax, ay = P[a]
        rights = [b for b in range(n) if P[b, 0] - ax > min_side and abs(P[b, 1] - ay) < tol + 0.02 * (P[b, 0] - ax)]
        downs = [d for d in range(n) if P[d, 1] - ay > min_side and abs(P[d, 0] - ax) < tol + 0.02 * (P[d, 1] - ay)]
        for b in rights:
            for d in downs:
                pred = P[b] + P[d] - P[a]
                dist = np.hypot(*(P - pred).T)
                k = int(np.argmin(dist))
                if dist[k] > tol or k in (a, b, d):
                    continue
                quad = (a, b, k, d)
                x0 = max(P[a, 0], P[d, 0]) - tol
                x1 = min(P[b, 0], P[k, 0]) + tol
                y0 = max(P[a, 1], P[b, 1]) - tol
                y1 = min(P[d, 1], P[k, 1]) + tol
                inside = [i for i in range(n) if i not in quad and x0 < P[i, 0] < x1 and y0 < P[i, 1] < y1]
                if inside:
                    continue
                out.append(quad)
    return out


# ---------------------------------------------------------------------------
# 3) Izgara
# ---------------------------------------------------------------------------

def _cluster_1d(v: np.ndarray, gap: float) -> list[np.ndarray]:
    """Sıralı değerleri, ardışık fark > gap olan yerlerden böler; indeks listeleri döner."""
    order = np.argsort(v)
    groups, cur = [], [order[0]]
    for i, j in zip(order[:-1], order[1:]):
        if v[j] - v[i] > gap:
            groups.append(np.array(cur))
            cur = []
        cur.append(j)
    groups.append(np.array(cur))
    return groups


def fit_lattice(centers: np.ndarray, support: np.ndarray, min_pitch: float,
                min_support: float = 0.4, tol: float = 0.2) -> tuple[float, float, int] | None:
    """Küme merkezlerine eşit aralıklı kafes oturtur: (başlangıç, aralık, adet).

    Aralık adayları ardışık küme farklarıdır; en çok desteği (baloncuk sayısı) açıklayan
    kafes seçilir. Uçlarda desteği zayıf (< min_support × medyan) konumlar atılır
    (ör. elle yazma satırı, soru numaraları). Ortadaki eksik konum kabul edilir.
    """
    n = len(centers)
    if n == 0:
        return None
    if n == 1:
        return float(centers[0]), 0.0, 1
    diffs = np.diff(centers)
    cands = sorted({float(d) for d in diffs if d >= min_pitch})
    best = None
    for pitch in cands:
        for i0 in range(n):
            idx = (centers - centers[i0]) / pitch
            k = np.round(idx)
            fit = np.abs(idx - k) <= tol
            score = float(support[fit].sum())
            key = (score, -pitch)
            if best is None or key > best[0]:
                best = (key, pitch, i0, fit, k)
    if best is None:
        return None
    _, pitch, i0, fit, k = best
    kk = k[fit].astype(int)
    sup = support[fit]
    cen = centers[fit]
    # İnce ayar: aralık ve başlangıç, kafese oturan kümelerden doğrusal fit
    if len(set(kk.tolist())) >= 2:
        pitch, start = np.polyfit(kk, cen, 1, w=np.sqrt(sup))
    else:
        start = float(cen[0] - kk[0] * pitch)
    lo, hi = int(kk.min()), int(kk.max())
    per = {int(a): float(s) for a, s in zip(kk, sup)}
    ref = float(np.median(sorted(per.values())[len(per) // 2:]))
    while lo < hi and per.get(lo, 0.0) < min_support * ref:
        lo += 1
    while hi > lo and per.get(hi, 0.0) < min_support * ref:
        hi -= 1
    return float(start + lo * pitch), float(pitch), hi - lo + 1


def ring_kernel(r: float, sigma: float = 0.9, bg: float = 2.5) -> np.ndarray:
    """Halka eşleme çekirdeği: r yarıçaplı halka (+), hemen dışındaki şerit (−), içi 0.

    Boş baloncuk (halka) ve dolu baloncuk (disk) ikisi de pozitif yanıt verir.
    """
    R = int(np.ceil(r + bg + 2 * sigma))
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    d = np.hypot(xx, yy)
    ring = np.exp(-((d - r) ** 2) / (2 * sigma * sigma))
    ring[d < r - 2 * sigma] = 0
    outer = ((d > r + 2 * sigma) & (d <= r + 2 * sigma + bg)).astype(np.float64)
    k = ring / ring.sum() - outer / max(outer.sum(), 1)
    return k.astype(np.float32)


def ink_map(canon: np.ndarray, k: float) -> np.ndarray:
    """Mürekkep oranı (0..1): yerel arka plana göre koyuluk, doymuş. Dolu disk ile ince
    halka çizgisinin katkısını dengeler; gri şeritleri bastırır."""
    g = canon.astype(np.float32)
    win = int(4 * k) | 1
    bg = cv2.dilate(g, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (win, win)))  # yerel beyaz
    bg = cv2.GaussianBlur(bg, (0, 0), k)
    dark = np.clip((bg - g) / np.maximum(bg, 1.0), 0, None)
    return np.clip(dark / 0.25, 0, 1)


def bubble_response(ink: np.ndarray, r_px: float) -> np.ndarray:
    return cv2.filter2D(ink, cv2.CV_32F, ring_kernel(r_px), borderType=cv2.BORDER_REPLICATE)


def _peaks(resp: np.ndarray, r_px: float, rel: float = 0.2) -> np.ndarray:
    """Yerel maksimumlar (alt piksel): (N,3) x, y, yanıt."""
    win = max(3, int(2 * r_px * 0.8) | 1)
    mx = cv2.dilate(resp, cv2.getStructuringElement(cv2.MORPH_RECT, (win, win)))
    pos = resp[resp > 0]
    if pos.size == 0:
        return np.zeros((0, 3), np.float32)
    ys, xs = np.nonzero((resp >= mx) & (resp > 0))
    if len(xs) == 0:
        return np.zeros((0, 3), np.float32)
    vals = resp[ys, xs]
    top = np.percentile(vals, 95) if len(vals) > 20 else vals.max()
    keep = vals >= rel * top
    xs, ys, vals = xs[keep], ys[keep], vals[keep]
    H, W = resp.shape
    fx, fy = xs.astype(np.float64), ys.astype(np.float64)
    inner = (xs > 0) & (xs < W - 1) & (ys > 0) & (ys < H - 1)
    for arr, (dx, dy) in ((fx, (1, 0)), (fy, (0, 1))):
        a = resp[ys[inner] - dy, xs[inner] - dx]
        b = resp[ys[inner], xs[inner]]
        c = resp[ys[inner] + dy, xs[inner] + dx]
        den = a - 2 * b + c
        off = np.where(np.abs(den) > 1e-6, 0.5 * (a - c) / np.where(den == 0, 1, den), 0.0)
        arr[inner] += np.clip(off, -0.5, 0.5)
    return np.stack([fx, fy, vals], axis=1).astype(np.float32)


MIN_RING_COMPLETENESS = 0.85


def ring_completeness(ink: np.ndarray, xs: np.ndarray, ys: np.ndarray, r: float,
                      n: int = 36, thr: float = 0.25) -> np.ndarray:
    """Her merkez için r (±1 px) çemberi boyunca mürekkep bulunan açıların oranı."""
    if len(xs) == 0:
        return np.zeros(0)
    H, W = ink.shape
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    best = np.zeros((len(xs), n))
    for dr in (-1.0, 0.0, 1.0):
        px = np.clip(np.round(xs[:, None] + (r + dr) * np.cos(a)[None]).astype(int), 0, W - 1)
        py = np.clip(np.round(ys[:, None] + (r + dr) * np.sin(a)[None]).astype(int), 0, H - 1)
        best = np.maximum(best, ink[py, px])
    return (best >= thr).mean(axis=1)


def find_circles(canon: np.ndarray, k: float) -> np.ndarray:
    """Kanonik blokta baloncuk adayları: (N,4) x, y, r (px), yanıt.

    Yarıçap, BUBBLE_R_MM aralığında halka çekirdeği yanıtı en güçlü olan değerdir.
    """
    ink = ink_map(canon, k)
    # Köşe kareleri kanonik görüntünün köşelerine düşer: bastır.
    H, W = ink.shape
    q = int(3.5 * k)
    for ys, xs in ((slice(0, q), slice(0, q)), (slice(0, q), slice(W - q, W)),
                   (slice(H - q, H), slice(0, q)), (slice(H - q, H), slice(W - q, W))):
        ink[ys, xs] = 0
    best = None
    for r_mm in np.arange(BUBBLE_R_MM[0], BUBBLE_R_MM[1] + 1e-6, 0.1):
        r = r_mm * k
        pk = _peaks(bubble_response(ink, r), r)
        if len(pk) < 4:
            continue
        # Ölçüt: güçlü tepelerin orta kısmı (dolu baloncuklar tek başına belirlemesin)
        v = np.sort(pk[:, 2])[::-1]
        score = float(np.median(v[: max(4, len(v) * 2 // 3)]))
        if best is None or score > best[0]:
            best = (score, r, pk)
    if best is None:
        return np.zeros((0, 4), np.float32)
    score, r, pk = best
    # Zayıf yanıtlar (elle yazı, metin) baloncuk değildir
    pk = pk[pk[:, 2] >= 0.5 * score]
    # Halka bütünlüğü: basılı baloncuğun çevresi r yarıçapında kesintisizdir; elle yazılmış
    # rakam (0, 6, 8) veya kutu kenarı ise ancak kısmen örtüşür.
    comp = ring_completeness(ink, pk[:, 0], pk[:, 1], r)
    pk = pk[comp >= MIN_RING_COMPLETENESS]
    return np.column_stack([pk[:, 0], pk[:, 1], np.full(len(pk), r), pk[:, 2]]).astype(np.float32)


def fit_grid(circles: np.ndarray, size: tuple[int, int], k: float,
             min_support: float = 0.4) -> Grid | None:
    """Daire merkezlerinden düzenli ızgara kestirimi."""
    W, H = size
    if len(circles) < 4:
        return None
    r_med = float(np.median(circles[:, 2]))
    gap = 0.9 * r_med
    xs, ys = circles[:, 0], circles[:, 1]

    def axis(v):
        groups = _cluster_1d(v, gap)
        cen = np.array([float(np.mean(v[g])) for g in groups])
        sup = np.array([float(circles[g, 3].sum()) if circles.shape[1] > 3 else float(len(g)) for g in groups])
        return fit_lattice(cen, sup, min_pitch=1.8 * r_med, min_support=min_support)

    ax, ay = axis(xs), axis(ys)
    if ax is None or ay is None:
        return None
    (x0, px, ncols), (y0, py, nrows) = ax, ay
    if ncols < 2 and nrows < 2:
        return None
    px = px or py
    py = py or px
    # Her daireyi en yakın satır/sütuna ata, ortak doğrusal fit (konum = a + i*aralık)
    ci = np.round((xs - x0) / px).astype(int)
    ri = np.round((ys - y0) / py).astype(int)
    okx = (ci >= 0) & (ci < ncols) & (np.abs(xs - (x0 + ci * px)) < 0.3 * px)
    oky = (ri >= 0) & (ri < nrows) & (np.abs(ys - (y0 + ri * py)) < 0.3 * py)
    ok = okx & oky
    if ok.sum() < 4:
        return None
    if (ncols >= 2 and len(np.unique(ci[ok])) < 2) or (nrows >= 2 and len(np.unique(ri[ok])) < 2):
        return None  # fit için en az iki farklı satır/sütun gerekir
    if ncols >= 2:
        pxf, x0 = np.polyfit(ci[ok], xs[ok], 1)
    if nrows >= 2:
        pyf, y0 = np.polyfit(ri[ok], ys[ok], 1)
    pxf = pxf if ncols >= 2 else 0.0
    pyf = pyf if nrows >= 2 else 0.0
    res = np.hypot(xs[ok] - (x0 + ci[ok] * pxf), ys[ok] - (y0 + ri[ok] * pyf))
    cells = len(set(zip(ci[ok].tolist(), ri[ok].tolist())))
    col_x = [(x0 + i * pxf) / (W - 1) for i in range(ncols)]
    row_y = [(y0 + i * pyf) / (H - 1) for i in range(nrows)]
    return Grid(
        rows=nrows, cols=ncols, col_x=[float(v) for v in col_x], row_y=[float(v) for v in row_y],
        radius_mm=float(np.median(circles[ok, 2])) / k,
        coverage=cells / (ncols * nrows),
        residual_mm=float(np.sqrt(np.mean(res ** 2))) / k,
        pitch_mm=(float(pxf) / k, float(pyf) / k),
    )


def classify(grid: Grid, size_mm: tuple[float, float]) -> str | None:
    """digits (10 satır) | choices (4-5 sütun) | None."""
    is_d = grid.rows == 10 and grid.cols >= 2
    is_c = grid.cols in (4, 5) and grid.rows >= 1
    if is_d and is_c:
        # Kenar boşluğu (aralık cinsinden): digits'te üstte elle yazma satırı, choices'ta solda
        # soru numaraları vardır.
        left = grid.col_x[0] * size_mm[0] / max(grid.pitch_mm[0], 1e-6)
        top = grid.row_y[0] * size_mm[1] / max(grid.pitch_mm[1], 1e-6)
        return "choices" if left > top else "digits"
    if is_d:
        return "digits"
    if is_c:
        return "choices"
    return None


def block_size_mm(corners: np.ndarray, px_per_mm: float) -> tuple[float, float]:
    tl, tr, br, bl = corners
    w = (np.hypot(*(tr - tl)) + np.hypot(*(br - bl))) / 2 / px_per_mm
    h = (np.hypot(*(bl - tl)) + np.hypot(*(br - tr))) / 2 / px_per_mm
    return float(w), float(h)


def analyze_quad(gray: np.ndarray, corners: np.ndarray, px_per_mm: float,
                 k: float = CANON_PX_PER_MM) -> Block | None:
    """Aday dikdörtgende ızgarayı bulur ve doğrular; uygun değilse None."""
    size_mm = block_size_mm(corners, px_per_mm)
    size = (round(size_mm[0] * k), round(size_mm[1] * k))
    canon = warp_block(gray, corners, size)
    circles = find_circles(canon, k)
    grid = fit_grid(circles, size, k)
    if grid is None:
        return None
    if grid.cols not in (4, 5) and grid.rows in (11, 12):
        # Hane bloğu: 10 değer satırı; fazlası üstteki elle yazma satırındaki rakamlardır
        # (ör. elle yazılmış 0 halka gibi görünür).
        drop = grid.rows - 10
        grid.row_y = grid.row_y[drop:]
        grid.rows = 10
    btype = classify(grid, size_mm)
    if btype is None:
        return None
    # Doğrulama: kapsama, artık, aralığın yarıçapa oranı, ızgara blok içinde
    if grid.coverage < 0.6 or grid.residual_mm > 0.45:
        return None
    pitch = [p for p in grid.pitch_mm if p > 0]
    if not pitch or min(pitch) < 2.0 * grid.radius_mm * 0.9:
        return None
    if not (0 < grid.col_x[0] and grid.col_x[-1] < 1 and 0 < grid.row_y[0] and grid.row_y[-1] < 1):
        return None
    conf = float(min(1.0, grid.coverage) * max(0.0, 1.0 - grid.residual_mm / 0.6))
    return Block(corners=np.asarray(corners, np.float32), size_mm=size_mm, grid=grid,
                 type=btype, confidence=conf)


def detect_page(gray: np.ndarray, page_w_mm: float = PAGE_W_MM) -> PageDetection:
    """Tek sayfada blokları ve ızgaralarını bulur (adlandırma yok)."""
    h, w = gray.shape[:2]
    px_per_mm = w / page_w_mm
    det = PageDetection(width=w, height=h)
    squares = snap_to_reader(gray, find_squares(gray, px_per_mm, exclude=qr_box(gray)), px_per_mm)
    det.squares = squares
    quads = group_rectangles(squares, px_per_mm)
    pts = np.array([[s.x, s.y] for s in squares], np.float32)
    cands = []
    for q in quads:
        corners = pts[list(q)]
        b = analyze_quad(gray, corners, px_per_mm)
        if b is not None:
            area = b.size_mm[0] * b.size_mm[1]
            cands.append((area, q, b))
    used: set[int] = set()
    for _, q, b in sorted(cands, key=lambda t: t[0]):
        if used.intersection(q):
            continue
        used.update(q)
        det.blocks.append(b)
    leftover = len(squares) - len(used)
    if leftover:
        det.warnings.append(f"{leftover} kare hicbir bloga ait degil")
    det.blocks = order_blocks(det.blocks, px_per_mm)
    det.confidence = float(min((b.confidence for b in det.blocks), default=0.0))
    if leftover:
        det.confidence *= 0.9
    return det


def order_blocks(blocks: list[Block], px_per_mm: float, band_mm: float = 10.0) -> list[Block]:
    """Okuma sırası: üst kenarı yakın (≤ band_mm) bloklar aynı satır; satırlar yukarıdan
    aşağı, satır içinde soldan sağa."""
    items = sorted(blocks, key=lambda b: float(b.corners[0][1]))
    rows: list[list[Block]] = []
    for b in items:
        if rows and abs(float(b.corners[0][1]) - float(rows[-1][0].corners[0][1])) <= band_mm * px_per_mm:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for r in rows for b in sorted(r, key=lambda b: float(b.corners[0][0]))]


# ---------------------------------------------------------------------------
# 4) Başlık bölgesi (OCR için)
# ---------------------------------------------------------------------------

def header_image(gray: np.ndarray, block: Block, px_per_mm: float, k: float = 12.0) -> np.ndarray:
    """Blok üst köşe kareleri arasındaki başlık şeridi (düzeltilmiş, yüksek çözünürlüklü)."""
    tl, tr, br, bl = block.corners.astype(np.float64)
    down = (bl - tl) / max(np.hypot(*(bl - tl)), 1e-6)
    right = (tr - tl) / max(np.hypot(*(tr - tl)), 1e-6)
    m = px_per_mm
    a = tl + right * 3.5 * m - down * 3.5 * m
    b = tr - right * 3.5 * m - down * 3.5 * m
    c = b + down * 6.0 * m
    d = a + down * 6.0 * m
    W = max(8, round(np.hypot(*(b - a)) / m * k))
    H = round(6.0 * k)
    src = np.array([a, b, c, d], np.float32)
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], np.float32)
    P = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(gray, P, (W, H), flags=cv2.INTER_CUBIC, borderValue=255)


# ---------------------------------------------------------------------------
# 5) Adlandırma
# ---------------------------------------------------------------------------

KNOWN_TITLES = {
    "tc": ["TC Kimlik No", "T.C. Kimlik No", "TC Kimlik Numarası", "Kimlik No"],
    "ogrenci_no": ["Öğrenci No", "Öğrenci Numarası", "Okul No", "Numara"],
}
KNOWN_SUBJECTS = [
    "Türkçe", "Matematik", "Fen Bilimleri", "Sosyal Bilgiler", "İngilizce", "Almanca",
    "Din Kültürü ve Ahlak Bilgisi", "Din Kültürü", "T.C. İnkılap Tarihi ve Atatürkçülük",
    "İnkılap Tarihi", "Fizik", "Kimya", "Biyoloji", "Tarih", "Coğrafya", "Felsefe",
    "Edebiyat", "Türk Dili ve Edebiyatı", "Sosyal Bilimler", "Temel Matematik", "Geometri",
    "Hayat Bilgisi", "Fen ve Teknoloji", "Yabancı Dil", "Arapça", "Fransızca",
]
_TR = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosuCGIOSUaiu")


def ascii_fold(text: str) -> str:
    t = text.translate(_TR)
    t = unicodedata.normalize("NFKD", t)
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", ascii_fold(text).lower()).strip("_")
    return s[:40] or "ders"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", ascii_fold(text).lower())


def match_title(text: str, choices: list[str], min_ratio: float = 0.6) -> tuple[str | None, float]:
    """OCR metnini bilinen başlıklara benzetir (harf/ boşluk hatalarına dayanıklı)."""
    t = _norm(text)
    if len(t) < 2:
        return None, 0.0
    best, br = None, 0.0
    for c in choices:
        r = SequenceMatcher(None, t, _norm(c)).ratio()
        if r > br:
            best, br = c, r
    return (best, br) if br >= min_ratio else (None, br)


def title_kind(text: str) -> str | None:
    """'tc' | 'ogrenci_no' | None (başlık metninden)."""
    best, br = None, 0.0
    for kind, names in KNOWN_TITLES.items():
        m, r = match_title(text, names, 0.6)
        if m and r > br:
            best, br = kind, r
    return best


def name_blocks(blocks: list[Block], titles: list[str] | None = None) -> list[str]:
    """Bloklara ad/görünen ad verir (yerinde). Dönüş: uyarılar.

    digits: başlık TC/Öğrenci No ise ondan; değilse 2 blok -> soldaki tc, sağdaki ogrenci_no;
    tek 11 sütunlu blok -> tc (uyarı), aksi halde ogrenci_no. Fazlası hane_N.
    choices: başlık bilinen ders adına benziyorsa o ders; aynı başlıklı ardışık bloklar
    aynı ders (ad_1, ad_2). Başlık yoksa ders_1, ders_2, ...
    """
    warnings: list[str] = []
    titles = titles or [""] * len(blocks)
    for b, t in zip(blocks, titles):
        b.title = t or ""
    digits = [b for b in blocks if b.type == "digits"]
    kinds = {id(b): title_kind(b.title) for b in digits}
    taken: set[str] = set()
    for b in digits:
        k = kinds[id(b)]
        if k and k not in taken:
            b.name = k
            taken.add(k)
    rest = sorted([b for b in digits if not b.name], key=lambda b: float(b.corners[0][0]))
    free = [n for n in ("tc", "ogrenci_no") if n not in taken]
    if len(rest) == 1 and len(free) == 2:
        b = rest[0]
        b.name = "tc" if b.grid.cols == 11 else "ogrenci_no"
        warnings.append(f"tek hane blogu basliksiz: '{b.name}' varsayildi ({b.grid.cols} sutun)")
    else:
        for b, n in zip(rest, free):
            b.name = n
        if rest and not titles_any(digits):
            warnings.append("hane bloklari konuma gore adlandirildi (sol: tc, sag: ogrenci_no)")
        for i, b in enumerate(rest[len(free):], start=1):
            b.name = f"hane_{i}"
            warnings.append(f"fazladan hane blogu: {b.name}")
    for b in digits:
        b.display = {"tc": "TC Kimlik No", "ogrenci_no": "Öğrenci No"}.get(b.name, b.name)

    # choices
    choices = [b for b in blocks if b.type == "choices"]
    subjects: list[tuple[str, list[Block]]] = []
    unnamed = 0
    for b in choices:
        subj, _ = match_title(b.title, KNOWN_SUBJECTS) if b.title else (None, 0.0)
        if subj is None:
            if b.title.strip():
                warnings.append(f"ders basligi taninmadi: '{b.title.strip()}'")
            unnamed += 1
            subj = f"#ders_{unnamed}"
        if subjects and subjects[-1][0] == subj and not subj.startswith("#"):
            subjects[-1][1].append(b)
        else:
            subjects.append((subj, [b]))
    used_slugs: dict[str, int] = {}
    for subj, bl in subjects:
        if subj.startswith("#"):
            slug, disp = subj[1:], f"Ders {subj.split('_')[-1]}"
        else:
            slug, disp = slugify(subj), subj
        used_slugs[slug] = used_slugs.get(slug, 0) + 1
        if used_slugs[slug] > 1:
            slug = f"{slug}{used_slugs[slug]}"
        for i, b in enumerate(bl, start=1):
            b.name = slug if len(bl) == 1 else f"{slug}_{i}"
            b.display = disp
    return warnings


def titles_any(blocks: list[Block]) -> bool:
    return any(b.title.strip() for b in blocks)


# ---------------------------------------------------------------------------
# 6) Çok sayfa birleştirme ve şablon üretimi
# ---------------------------------------------------------------------------

@dataclass
class Detection:
    """Birleştirilmiş (çok sayfa) tespit."""

    blocks: list[Block]
    confidence: float
    warnings: list[str]
    pages_used: int
    corner_spread_mm: float = 0.0  # sayfalar arası köşe sapması (en büyük, mm)
    page_indices: list[int] = field(default_factory=list)  # dets içinde uyumlu sayfalar
    square_mm: float = 4.0
    width: int = 0
    height: int = 0


def _signature(det: PageDetection) -> list[tuple[str, int, int]]:
    return [(b.type, b.grid.rows, b.grid.cols) for b in det.blocks]


def merge_detections(dets: list[PageDetection], min_pages: int = 1,
                     max_spread_mm: float = 6.0) -> Detection:
    """Sayfa tespitlerini birleştirir; çoğunluk imzasına uymayan sayfalar atılır."""
    warnings: list[str] = []
    good = [d for d in dets if d.blocks]
    if not good:
        return Detection([], 0.0, ["hicbir sayfada blok bulunamadi"], 0)
    sigs = [tuple(_signature(d)) for d in good]
    best = max(set(sigs), key=lambda s: (sigs.count(s), len(s)))
    idx = [i for i, d in enumerate(dets) if d.blocks and tuple(_signature(d)) == best]
    agree = [dets[i] for i in idx]
    if len(agree) < len(dets):
        warnings.append(f"{len(dets)} sayfanin {len(agree)}'i ayni yerlesimi verdi")
    if len(agree) < min_pages:
        return Detection([], 0.0, warnings + ["yeterli tutarli sayfa yok"], len(agree))
    ref = agree[0]
    out: list[Block] = []
    spread = 0.0
    for i, b0 in enumerate(ref.blocks):
        # köşeler: sayfa boyutuna göre normalize, sayfalar arası medyan
        norm = np.array([d.blocks[i].corners / [d.width, d.height] for d in agree])
        med = np.median(norm, axis=0)
        dev = np.abs(norm - med) * np.array([ref.width, ref.height]) / (ref.width / PAGE_W_MM)
        spread = max(spread, float(dev.max()))
        sizes = np.array([d.blocks[i].size_mm for d in agree])
        cols = np.median(np.array([d.blocks[i].grid.col_x for d in agree]), axis=0)
        rows = np.median(np.array([d.blocks[i].grid.row_y for d in agree]), axis=0)
        g = b0.grid
        grid = Grid(rows=g.rows, cols=g.cols, col_x=[float(v) for v in cols], row_y=[float(v) for v in rows],
                    radius_mm=float(np.median([d.blocks[i].grid.radius_mm for d in agree])),
                    coverage=float(np.min([d.blocks[i].grid.coverage for d in agree])),
                    residual_mm=float(np.max([d.blocks[i].grid.residual_mm for d in agree])),
                    pitch_mm=tuple(np.median([d.blocks[i].grid.pitch_mm for d in agree], axis=0).tolist()))
        conf = float(np.min([d.blocks[i].confidence for d in agree]))
        nb = Block(corners=(med * [ref.width, ref.height]).astype(np.float32),
                   size_mm=tuple(float(v) for v in np.median(sizes, axis=0)),
                   grid=grid, type=b0.type, confidence=conf,
                   title=b0.title)
        nb.norm_corners = med  # type: ignore[attr-defined]
        out.append(nb)
    conf = float(min(b.confidence for b in out)) * (len(agree) / len(dets))
    if spread > max_spread_mm:
        warnings.append(f"sayfalar arasi blok konumu {spread:.1f} mm oynuyor")
        conf *= 0.5
    sides = [s.side / (d.width / PAGE_W_MM) for d in agree for s in d.squares]
    square_mm = float(np.median(sides)) if sides else 4.0
    return Detection(out, conf, warnings, len(agree), spread, idx, square_mm, ref.width, ref.height)


def layout_fingerprint(blocks: list[Block], width: int, height: int) -> str:
    """QR'sız formlar için yerleşim kimliği: tür, boyut ve kaba konumların özeti."""
    parts = []
    for b in blocks:
        c = np.asarray(b.corners)[0] / [width, height]
        parts.append(f"{b.type}:{b.grid.rows}x{b.grid.cols}@{round(c[0] * 20)},{round(c[1] * 20)}")
    return "auto-" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]


def _r(v: float, n: int = 4) -> float:
    return round(float(v), n)


def build_template(det: Detection, template_id: str, width: int, height: int,
                   source: str = "", page_size_mm: tuple[float, float] | None = None) -> dict:
    """Mevcut şema ile uyumlu şablon sözlüğü (status: auto)."""
    page_size_mm = page_size_mm or (PAGE_W_MM, PAGE_W_MM * height / width)
    blocks = []
    qstart = 1
    subjects: list[dict] = []
    for b in det.blocks:
        norm = getattr(b, "norm_corners", np.asarray(b.corners) / [width, height])
        regions = {k: [_r(x - 0.035), _r(y - 0.025), _r(x + 0.035), _r(y + 0.025)]
                   for k, (x, y) in zip(("tl", "tr", "br", "bl"), norm)}
        g = b.grid
        d = {
            "name": b.name,
            "title": b.display,
            "type": b.type,
            "rows": g.rows,
            "cols": g.cols,
        }
        if b.type == "digits":
            d.update(labels=[str(i) for i in range(10)], layout="col=digit,row=value")
        else:
            d.update(labels=CHOICE_LABELS[: g.cols], layout="row=question,col=option",
                     question_start=qstart)
            if subjects and subjects[-1]["ad"] == b.display:
                subjects[-1]["son"] = qstart + g.rows - 1
            else:
                subjects.append({"ad": b.display, "ilk": qstart, "son": qstart + g.rows - 1})
            qstart += g.rows
        d.update(
            size_mm=[_r(b.size_mm[0], 2), _r(b.size_mm[1], 2)],
            search_regions=regions,
            grid={"col_x": [_r(v) for v in g.col_x], "row_y": [_r(v) for v in g.row_y],
                  "bubble_radius_mm": _r(round(g.radius_mm * 10) / 10, 1)},
            auto={"guven": _r(b.confidence, 3), "kapsama": _r(g.coverage, 3),
                  "artik_mm": _r(g.residual_mm, 3), "baslik_ocr": b.title},
        )
        blocks.append(d)
    fields = []
    names = [b["name"] for b in blocks]
    widths = {b["name"]: b["cols"] for b in blocks}
    for f in ("ogrenci_no", "tc"):
        if f in names:
            fields.append({"field": f, "width": widths[f]})
    if qstart > 1:
        fields.append({"field": "cevaplar", "first": 1, "last": qstart - 1})
    n_q = qstart - 1
    return {
        "id": template_id,
        "name": "Otomatik: " + ", ".join(f"{s['ad']} {s['ilk']}-{s['son']}" for s in subjects) if subjects
        else "Otomatik form",
        "status": "auto",
        "source": source,
        "confidence": _r(det.confidence, 3),
        "warnings": list(det.warnings),
        "subjects": subjects,
        "question_count": n_q,
        "page_size": {"width_mm": _r(page_size_mm[0], 1), "height_mm": _r(page_size_mm[1], 1)},
        "corner_square_mm": _r(det.square_mm, 1),
        "canonical_px_per_mm": CANON_PX_PER_MM,
        "notes": "Otomatik tespit (edesisomr.autodetect). Kontrol edip 'status' alanini silerek "
                 "templates/ altina tasiyin.",
        "txt_format": {
            "encoding": "ascii", "line_ending": "\r\n", "blank": " ", "multiple": "*", "doubtful": "?",
            "fields": fields,
        },
        "blocks": blocks,
    }


# ---------------------------------------------------------------------------
# 7) Uçtan uca: sayfalar -> şablon
# ---------------------------------------------------------------------------

MIN_CONFIDENCE = 0.5


@dataclass
class AutoResult:
    ok: bool
    template: dict | None
    detection: Detection
    warnings: list[str]
    reason: str = ""  # başarısızlık nedeni (kullanıcıya)
    ocr_used: bool = False

    @property
    def confidence(self) -> float:
        return self.detection.confidence


def _vote_title(texts: list[str]) -> str:
    """Sayfalardan gelen OCR metinlerinden başlık: bilinen ada benzeyenlerin çoğunluğu."""
    names = []
    for t in texts:
        kind = title_kind(t)
        if kind:
            names.append(KNOWN_TITLES[kind][0])
            continue
        m, _ = match_title(t, KNOWN_SUBJECTS)
        if m:
            names.append(m)
    if names:
        return max(set(names), key=names.count)
    raw = [t.strip() for t in texts if t.strip()]
    return max(set(raw), key=raw.count) if raw else ""


def _tc_votes(tpl_dict: dict, pages: list[np.ndarray], names: list[str]) -> dict[str, int]:
    """Her hane bloğunun okunan değerinin kaç sayfada TC kontrol algoritmasını geçtiği."""
    from .analyze import analyze_page
    from .template import template_from_dict
    from .validate import tc_kimlik_gecerli

    tpl = template_from_dict(tpl_dict)
    votes = {n: 0 for n in names}
    for g in pages:
        res = analyze_page(g, tpl)
        for n in names:
            vals = res.blocks[n].values
            if tc_kimlik_gecerli("".join(vals)):
                votes[n] += 1
    return votes


def _rename(tpl_dict: dict, mapping: dict[str, str]) -> None:
    for b in tpl_dict["blocks"]:
        if b["name"] in mapping:
            b["name"] = mapping[b["name"]]
            b["title"] = {"tc": "TC Kimlik No", "ogrenci_no": "Öğrenci No"}.get(b["name"], b["title"])


def detect_template(pages: list[np.ndarray], template_id: str | None = None, ocr=None,
                    source: str = "", min_confidence: float | None = None) -> AutoResult:
    """Birkaç sayfa görüntüsünden şablon sözlüğü üretir.

    ocr: başlık görüntüsü -> metin (opsiyonel). Sonuç ok=False ise şablon kullanılmamalıdır.
    """
    dets = [detect_page(g) for g in pages]
    det = merge_detections(dets, min_pages=1 if len(pages) == 1 else 2)
    warnings = list(det.warnings)
    if not det.blocks:
        return AutoResult(False, None, det, warnings, "form blokları bulunamadı veya sayfalar tutarsız")
    used = [pages[i] for i in det.page_indices]
    titles: list[str] = []
    if ocr is not None:
        for i in range(len(det.blocks)):
            texts = []
            for j in det.page_indices:
                ppm = dets[j].width / PAGE_W_MM
                texts.append(ocr(header_image(pages[j], dets[j].blocks[i], ppm)))
            titles.append(_vote_title(texts))
    else:
        warnings.append("OCR yok: ders bloklari ders_N olarak adlandirildi")
    warnings += name_blocks(det.blocks, titles or None)
    tid = template_id or layout_fingerprint(det.blocks, det.width, det.height)
    tpl = build_template(det, tid, det.width, det.height, source=source)

    # Başlıktan adı belli olmayan 11 sütunlu hane blokları: TC kontrol algoritması ile doğrula.
    unsure = [b.name for b in det.blocks if b.type == "digits" and b.grid.cols == 11
              and b.name in ("tc", "ogrenci_no") and not title_kind(b.title)]
    if unsure and used:
        votes = _tc_votes(tpl, used, unsure)
        half = len(used) / 2
        if len(unsure) == 2:
            cur_tc = "tc"
            other = "ogrenci_no"
            if votes[other] > votes[cur_tc] and votes[other] > half:
                _rename(tpl, {"tc": "ogrenci_no", "ogrenci_no": "tc"})
                warnings.append("tc/ogrenci_no yer degistirdi (TC kontrol algoritmasina gore)")
        elif len(unsure) == 1:
            n = unsure[0]
            want = "tc" if votes[n] > half else "ogrenci_no"
            others = {b["name"] for b in tpl["blocks"]}
            if want != n and want not in others:
                _rename(tpl, {n: want})
                warnings.append(f"tek hane blogu '{want}' olarak adlandirildi (TC kontrol algoritmasina gore)")
        tpl["txt_format"]["fields"] = [f for f in (
            {"field": n, "width": next(b["cols"] for b in tpl["blocks"] if b["name"] == n)}
            for n in ("ogrenci_no", "tc") if any(b["name"] == n for b in tpl["blocks"])
        )] + [f for f in tpl["txt_format"]["fields"] if f["field"] == "cevaplar"]

    if not any(b["type"] == "choices" for b in tpl["blocks"]):
        warnings.append("cevap (ders) blogu bulunamadi")
    tpl["warnings"] = warnings
    min_confidence = MIN_CONFIDENCE if min_confidence is None else min_confidence
    ok = det.confidence >= min_confidence
    reason = "" if ok else f"tespit güveni düşük ({det.confidence:.2f} < {min_confidence})"
    return AutoResult(ok, tpl, det, warnings, reason, ocr_used=ocr is not None)
