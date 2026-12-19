"""Blok köşe karelerini bulma ve perspektif düzeltme.

Saf algoritma: girdi gri uint8 numpy dizisi + şablon, çıktı sade veri yapıları.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .template import CORNER_KEYS, Block, Template


@dataclass
class Square:
    x: float
    y: float
    side: float
    fill: float


@dataclass
class BlockAlignment:
    name: str
    corners: np.ndarray  # (4, 2) float32; sıra tl, tr, br, bl (kare merkezleri, sayfa px)
    found: list[bool]
    method: str  # "corners" | "global"


@dataclass
class PageAlignment:
    blocks: dict[str, BlockAlignment]
    transform: np.ndarray  # 2x3 şablon->sayfa (piksel) dönüşümü
    inliers: int
    candidates: list[Square] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def find_square_candidates(
    gray: np.ndarray, px_per_mm: float, square_mm: float = 4.0
) -> list[Square]:
    """Dolu siyah kare adaylarını bulur (eşik + kontur + boyut/kare/doluluk filtresi)."""
    otsu, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = min(float(otsu), 110.0)
    _, bw = cv2.threshold(gray, thr, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    side_exp = square_mm * px_per_mm
    out: list[Square] = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if not (0.7 * side_exp <= max(w, h) <= 1.5 * side_exp):
            continue
        (cx, cy), (rw, rh), _ = cv2.minAreaRect(c)
        if rw <= 0 or rh <= 0:
            continue
        side = (rw + rh) / 2.0
        if not (0.7 * side_exp <= side <= 1.35 * side_exp):
            continue
        if not (0.75 <= rw / rh <= 1.33):
            continue
        fill = cv2.contourArea(c) / (rw * rh)
        if fill < 0.85:  # daire ~0.785
            continue
        patch = gray[y : y + h, x : x + w]
        if patch.size == 0 or patch.mean() > 120:
            continue
        out.append(Square(float(cx), float(cy), float(side), float(fill)))
    return out


def _expected_points(tpl: Template, w: int, h: int) -> list[tuple[str, str, np.ndarray, tuple]]:
    pts = []
    for b in tpl.blocks:
        for k in CORNER_KEYS:
            ex, ey = b.expected_corner(k)
            x0, y0, x1, y1 = b.search_regions[k]
            pts.append((b.name, k, np.array([ex * w, ey * h]), (x0 * w, y0 * h, x1 * w, y1 * h)))
    return pts


def _nearest(cands: np.ndarray, p: np.ndarray) -> tuple[int, float]:
    if len(cands) == 0:
        return -1, float("inf")
    d = np.hypot(cands[:, 0] - p[0], cands[:, 1] - p[1])
    i = int(np.argmin(d))
    return i, float(d[i])


def align_page(gray: np.ndarray, tpl: Template) -> PageAlignment:
    """Tüm blokların köşe karelerini bulur.

    1) Sayfadaki kare adayları bulunur.
    2) Şablondaki beklenen köşelerle eşleştirilerek sayfa geneli benzerlik
       dönüşümü (öteleme+dönme+ölçek) kestirilir (kaba hizalama).
    3) Her köşe, kaba hizalamanın öngördüğü noktaya en yakın adayla eşlenir.
       Bulunamayan köşe için öngörülen nokta kullanılır ve uyarı yazılır.
    """
    h, w = gray.shape[:2]
    px_per_mm = w / tpl.page_size_mm[0]
    squares = find_square_candidates(gray, px_per_mm, tpl.corner_square_mm)
    cands = np.array([[s.x, s.y] for s in squares], dtype=np.float64).reshape(-1, 2)
    exp = _expected_points(tpl, w, h)
    tol = 2.0 * px_per_mm
    warnings: list[str] = []

    # Kaba hizalama: arama bölgesindeki her (aday, beklenen) çifti bir öteleme hipotezi.
    best_t, best_n = np.zeros(2), -1
    for _, _, e, (x0, y0, x1, y1) in exp:
        for c in cands:
            if not (x0 <= c[0] <= x1 and y0 <= c[1] <= y1):
                continue
            t = c - e
            n = sum(1 for _, _, e2, _ in exp if _nearest(cands, e2 + t)[1] <= tol)
            if n > best_n:
                best_n, best_t = n, t
    src, dst = [], []
    if best_n > 0:
        for _, _, e, _ in exp:
            i, d = _nearest(cands, e + best_t)
            if d <= tol:
                src.append(e)
                dst.append(cands[i])
    M = np.array([[1.0, 0.0, best_t[0]], [0.0, 1.0, best_t[1]]])
    if len(src) >= 3:
        est, _ = cv2.estimateAffinePartial2D(
            np.array(src, np.float32), np.array(dst, np.float32), method=cv2.LMEDS
        )
        if est is not None:
            M = est
    inliers = len(src)
    if inliers < 3:
        warnings.append(f"sayfa geneli hizalama zayif ({inliers} kose eslesti)")

    blocks: dict[str, BlockAlignment] = {}
    for b in tpl.blocks:
        corners = np.zeros((4, 2), np.float32)
        found = []
        for j, k in enumerate(CORNER_KEYS):
            ex, ey = b.expected_corner(k)
            pred = M @ np.array([ex * w, ey * h, 1.0])
            i, d = _nearest(cands, pred)
            if d <= tol:
                corners[j] = cands[i]
                found.append(True)
            else:
                corners[j] = pred
                found.append(False)
        method = "corners" if all(found) else "global"
        if not all(found):
            missing = [k for k, f in zip(CORNER_KEYS, found) if not f]
            warnings.append(f"{b.name}: kose bulunamadi {','.join(missing)}; sayfa geneli hizalama")
        blocks[b.name] = BlockAlignment(b.name, corners, found, method)
    return PageAlignment(blocks, M, inliers, squares, warnings)


@dataclass
class TemplateFit:
    found: int  # bulunan köşe sayısı
    total: int  # şablondaki köşe sayısı
    error: float  # bulunan köşelerin tahmine ortalama uzaklığı (px)
    block_found: dict[str, int]  # blok -> bulunan köşe (0..4)

    def ratio(self) -> float:
        return self.found / self.total if self.total else 0.0

    def accepted(self, min_ratio: float = 0.9, min_block: int = 3) -> bool:
        """Şablon sayfaya oturuyor mu: köşelerin çok büyük kısmı ve her blokta en az min_block köşe."""
        return (self.total > 0 and self.ratio() >= min_ratio
                and all(n >= min_block for n in self.block_found.values()))


def corner_fit(gray: np.ndarray, tpl: Template) -> TemplateFit:
    """Şablonun köşe karelerinin sayfaya oturma ölçüsü (blok bazında ayrıntılı)."""
    align = align_page(gray, tpl)
    h, w = gray.shape[:2]
    found = total = 0
    errs: list[float] = []
    per_block: dict[str, int] = {}
    for b in tpl.blocks:
        ba = align.blocks[b.name]
        per_block[b.name] = sum(ba.found)
        for j, k in enumerate(CORNER_KEYS):
            total += 1
            if ba.found[j]:
                found += 1
                ex, ey = b.expected_corner(k)
                pred = align.transform @ np.array([ex * w, ey * h, 1.0])
                errs.append(float(np.hypot(*(ba.corners[j] - pred))))
    return TemplateFit(found, total, (sum(errs) / len(errs) if errs else float("inf")), per_block)


def template_fit(gray: np.ndarray, tpl: Template) -> tuple[int, int, float]:
    """Şablonun köşe karelerinin sayfaya oturma ölçüsü: (bulunan, toplam, ortalama hata px)."""
    f = corner_fit(gray, tpl)
    return f.found, f.total, f.error


def warp_block(gray: np.ndarray, corners: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Köşe merkezlerini (tl,tr,br,bl) size=(W,H) kanonik dikdörtgene çevirir."""
    W, H = size
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], np.float32)
    P = cv2.getPerspectiveTransform(np.asarray(corners, np.float32), dst)
    return cv2.warpPerspective(gray, P, (W, H), flags=cv2.INTER_LINEAR, borderValue=255)


def block_to_page(corners: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Kanonik (W,H) -> sayfa perspektif matrisi (çizim için)."""
    W, H = size
    src = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], np.float32)
    return cv2.getPerspectiveTransform(src, np.asarray(corners, np.float32))
