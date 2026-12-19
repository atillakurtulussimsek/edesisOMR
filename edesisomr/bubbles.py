"""Baloncuk skorlama ve karar mantığı (saf algoritma, I/O yok)."""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .template import Block

MASK_RATIO = 0.6  # ölçüm dairesi = baloncuk yarıçapı * 0.6 (kenar çizgisi hariç)


def score_block(canon: np.ndarray, block: Block, px_per_mm: float) -> np.ndarray:
    """Her baloncuk merkezinde dairesel maskede ortalama koyuluk (0=beyaz, 1=siyah).

    Dönüş: (rows, cols) float32.
    """
    H, W = canon.shape[:2]
    r = max(1.0, block.bubble_radius_mm * px_per_mm * MASK_RATIO)
    ri = int(np.ceil(r))
    yy, xx = np.mgrid[-ri : ri + 1, -ri : ri + 1]
    mask = (xx * xx + yy * yy) <= r * r
    dark = 1.0 - canon.astype(np.float32) / 255.0
    pad = cv2.copyMakeBorder(dark, ri, ri, ri, ri, cv2.BORDER_CONSTANT, value=0)
    out = np.zeros((block.rows, block.cols), np.float32)
    for i, fy in enumerate(block.row_y):
        cy = round(fy * (H - 1)) + ri
        for j, fx in enumerate(block.col_x):
            cx = round(fx * (W - 1)) + ri
            patch = pad[cy - ri : cy + ri + 1, cx - ri : cx + ri + 1]
            out[i, j] = float(patch[mask].mean())
    return out


# --------------------------------------------------------------------------
# Karar mantığı
# --------------------------------------------------------------------------

FILLED = "dolu"
EMPTY = "bos"
MULTI = "coklu"
SUSPECT = "supheli"


@dataclass
class DecisionParams:
    """Göreli eşikler. Değerler normalize koyuluk (n) cinsindendir:

    n = (skor - boş_taban) / sayfa_dolu_seviyesi
    """

    weak: float = 0.30  # altı: boş
    fill: float = 0.55  # üstü: işaretli sayılabilir
    gap: float = 0.45  # en koyu ile ikinci arası en az bu kadar olmalı
    multi_ratio: float = 0.7  # ikinci işaret en koyunun en az bu oranıysa çoklu
    min_ink: float = 0.12  # sayfa dolu seviyesi kestiriminde grup maksimumu alt sınırı (ham)
    default_ink: float = 0.40  # yeterli işaret yoksa varsayılan dolu seviyesi (ham)
    min_groups: int = 5
    min_block_groups: int = 3  # blok seviyesi için gereken işaretli grup sayısı
    block_ink_low: float = 0.7  # blok seviyesi sayfa seviyesinin en az bu katı


@dataclass
class GroupDecision:
    state: str  # dolu | bos | coklu | supheli
    index: int | None  # en koyu seçeneğin indeksi (dolu/supheli için tahmin)
    marked: list[int]  # fill eşiğini aşan indeksler
    n1: float
    n2: float


@dataclass
class PageCalibration:
    """Sayfa bazında ölçülen boş taban ve dolu seviyesi."""

    ink: float  # sayfa: tipik dolu işaret - boş taban (ham koyuluk)
    baselines: dict[str, np.ndarray]  # blok adı -> (rows, cols) boş taban
    block_ink: dict[str, float] = field(default_factory=dict)  # blok bazında uyarlanmış seviye


def block_groups(block_type: str, scores: np.ndarray) -> np.ndarray:
    """Grupları satır olarak döndürür: digits -> sütunlar, choices -> satırlar."""
    return scores.T if block_type == "digits" else scores


def estimate_baselines(blocks: dict[str, tuple[str, list[str], np.ndarray]]) -> dict[str, np.ndarray]:
    """Boş baloncuk tabanı.

    digits: her sütunun medyanı (gri şeritli sütunları dengeler).
    choices: aynı etiketli (A..E) tüm sorular boyunca medyan (sayfadaki tüm
    choices blokları birlikte), basılı harf farkını dengeler.
    """
    out: dict[str, np.ndarray] = {}
    label_vals: dict[str, list[np.ndarray]] = {}
    for name, (btype, labels, s) in blocks.items():
        if btype == "choices":
            for j, lab in enumerate(labels):
                label_vals.setdefault(lab, []).append(s[:, j])
    label_base = {k: float(np.median(np.concatenate(v))) for k, v in label_vals.items()}
    for name, (btype, labels, s) in blocks.items():
        if btype == "digits":
            col = np.median(s, axis=0, keepdims=True)
            out[name] = np.broadcast_to(col, s.shape).astype(np.float32)
        else:
            row = np.array([label_base[lab] for lab in labels], np.float32)[None, :]
            out[name] = np.broadcast_to(row, s.shape).astype(np.float32)
    return out


def calibrate_page(
    blocks: dict[str, tuple[str, list[str], np.ndarray]], params: DecisionParams | None = None
) -> PageCalibration:
    """blocks: ad -> (tip, etiketler, skorlar). Sayfa dolu seviyesini kestirir."""
    p = params or DecisionParams()
    base = estimate_baselines(blocks)
    maxima: list[float] = []
    block_strong: dict[str, list[float]] = {}
    for name, (btype, _, s) in blocks.items():
        m = block_groups(btype, s - base[name]).max(axis=1).tolist()
        maxima.extend(m)
        block_strong[name] = [x for x in m if x >= p.min_ink]
    strong = [m for m in maxima if m >= p.min_ink]
    ink = float(np.median(strong)) if len(strong) >= p.min_groups else p.default_ink
    ink = max(ink, p.min_ink * 1.5)
    # Blok bazında uyarlama: aynı öğrenci bir blokta daha açık kalem kullanmış
    # olabilir. Blok seviyesi sayfa seviyesinin [block_ink_low, 1] katı aralığında.
    block_ink = {}
    for name, st in block_strong.items():
        if len(st) >= p.min_block_groups:
            bi = float(np.median(st))
            block_ink[name] = min(ink, max(bi, ink * p.block_ink_low))
        else:
            block_ink[name] = ink
    return PageCalibration(ink=ink, baselines=base, block_ink=block_ink)


def decide_group(n: np.ndarray, params: DecisionParams | None = None) -> GroupDecision:
    """Tek grup (bir soru ya da bir hane) için karar. n: normalize koyuluklar."""
    p = params or DecisionParams()
    order = np.argsort(-n, kind="stable")
    n1 = float(n[order[0]])
    n2 = float(n[order[1]]) if len(n) > 1 else 0.0
    marked = [int(i) for i in order if n[i] >= p.fill]
    top = int(order[0])
    if n1 < p.weak:
        return GroupDecision(EMPTY, None, marked, n1, n2)
    if n1 < p.fill:
        return GroupDecision(SUSPECT, top, marked, n1, n2)
    if n2 >= p.fill:
        # İki belirgin işaret: benzer koyulukta ise çoklu, değilse (ör. iyi
        # silinmemiş eski cevap) şüpheli.
        state = MULTI if n2 >= p.multi_ratio * n1 else SUSPECT
        return GroupDecision(state, top, marked, n1, n2)
    if (n1 - n2) >= p.gap:
        return GroupDecision(FILLED, top, marked, n1, n2)
    return GroupDecision(SUSPECT, top, marked, n1, n2)


def decide_block(
    btype: str, scores: np.ndarray, baseline: np.ndarray, ink: float, params: DecisionParams | None = None
) -> tuple[list[GroupDecision], np.ndarray]:
    """Bloğun tüm grupları için karar ve normalize skor matrisi (rows, cols)."""
    norm = (scores - baseline) / ink
    groups = block_groups(btype, norm)
    return [decide_group(g, params) for g in groups], norm


def cell_states(btype: str, shape: tuple[int, int], decisions: list[GroupDecision]) -> list[list[str]]:
    """Çizim için hücre bazında durum (rows x cols)."""
    rows, cols = shape
    st = [["bos"] * cols for _ in range(rows)]
    for g, d in enumerate(decisions):
        idxs = d.marked if d.state == MULTI else ([d.index] if d.index is not None else [])
        for k in idxs:
            r, c = (k, g) if btype == "digits" else (g, k)
            st[r][c] = d.state
    return st


DIGIT_SYMBOL = {EMPTY: " ", MULTI: "*", SUSPECT: "?"}
CHOICE_SYMBOL = {EMPTY: "", MULTI: "*", SUSPECT: "?"}


def group_value(d: GroupDecision, labels: list[str], btype: str) -> str:
    if d.state == FILLED:
        return labels[d.index]
    return (DIGIT_SYMBOL if btype == "digits" else CHOICE_SYMBOL)[d.state]
