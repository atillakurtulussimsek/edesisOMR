"""Debug ve kalibrasyon çizimleri (yalnızca görselleştirme)."""

from __future__ import annotations

import cv2
import numpy as np

from .register import PageAlignment, block_to_page
from .template import Template

GREEN = (0, 170, 0)
RED = (0, 0, 230)
BLUE = (220, 120, 0)
ORANGE = (0, 140, 255)
MAGENTA = (200, 0, 200)
YELLOW = (0, 200, 230)
GRAY = (150, 150, 150)

STATE_COLORS = {
    "dolu": GREEN,
    "bos": GRAY,
    "coklu": MAGENTA,
    "supheli": ORANGE,
}


def to_bgr(gray: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR) if gray.ndim == 2 else gray.copy()


def resize_width(img: np.ndarray, width: int) -> np.ndarray:
    h, w = img.shape[:2]
    if w == width:
        return img
    s = width / w
    interp = cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC
    return cv2.resize(img, (width, round(h * s)), interpolation=interp)


def canonical_centers(col_x, row_y, size) -> np.ndarray:
    """(rows, cols, 2) kanonik piksel merkezleri."""
    W, H = size
    xs = np.asarray(col_x, np.float32) * (W - 1)
    ys = np.asarray(row_y, np.float32) * (H - 1)
    gx, gy = np.meshgrid(xs, ys)
    return np.stack([gx, gy], axis=-1)


def page_centers(block, size, corners) -> np.ndarray:
    c = canonical_centers(block.col_x, block.row_y, size)
    P = block_to_page(corners, size)
    pts = cv2.perspectiveTransform(c.reshape(-1, 1, 2).astype(np.float32), P)
    return pts.reshape(c.shape)


def draw_page(
    gray: np.ndarray,
    tpl: Template,
    align: PageAlignment,
    states: dict[str, list[list[str]]] | None = None,
    title: str | None = None,
    show_candidates: bool = True,
) -> np.ndarray:
    """Sayfa üstüne: arama bölgeleri, kare adayları, köşeler, blok dörtgeni, ızgara."""
    img = to_bgr(gray)
    h, w = gray.shape[:2]
    px_per_mm = w / tpl.page_size_mm[0]
    if show_candidates:
        for s in align.candidates:
            cv2.circle(img, (round(s.x), round(s.y)), 3, YELLOW, -1)
    for b in tpl.blocks:
        ba = align.blocks[b.name]
        for (x0, y0, x1, y1) in b.search_regions.values():
            cv2.rectangle(img, (round(x0 * w), round(y0 * h)), (round(x1 * w), round(y1 * h)), YELLOW, 1)
        quad = ba.corners.astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(img, [quad], True, BLUE, 1, cv2.LINE_AA)
        for (x, y), f in zip(ba.corners, ba.found):
            cv2.drawMarker(img, (round(x), round(y)), GREEN if f else RED, cv2.MARKER_CROSS, 18, 2)
        size = b.canonical_size(tpl.canonical_px_per_mm)
        pc = page_centers(b, size, ba.corners)
        r = max(2, round(b.bubble_radius_mm * px_per_mm))
        st = states.get(b.name) if states else None
        for i in range(b.rows):
            for j in range(b.cols):
                x, y = pc[i, j]
                color = STATE_COLORS.get(st[i][j], RED) if st else RED
                thick = 2 if (st and st[i][j] != "bos") else 1
                cv2.circle(img, (round(x), round(y)), r, color, thick, cv2.LINE_AA)
        cv2.putText(img, b.name, (round(ba.corners[0][0]) + 16, round(ba.corners[0][1]) - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, BLUE, 1, cv2.LINE_AA)
    if title:
        cv2.putText(img, title, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2, cv2.LINE_AA)
    return img


def draw_block_closeup(
    canon: np.ndarray,
    block,
    px_per_mm: float,
    scores: np.ndarray | None = None,
    states: list[list[str]] | None = None,
    scale: float = 2.0,
) -> np.ndarray:
    """Kanonik blok görüntüsü üstüne ızgara, ölçüm maskesi ve skorlar."""
    img = to_bgr(canon)
    img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    H, W = canon.shape[:2]
    c = canonical_centers(block.col_x, block.row_y, (W, H)) * scale
    r = block.bubble_radius_mm * px_per_mm * scale
    for i in range(block.rows):
        for j in range(block.cols):
            x, y = c[i, j]
            st = states[i][j] if states else None
            color = STATE_COLORS.get(st, RED) if st else RED
            cv2.circle(img, (round(x), round(y)), round(r), color, 2 if st and st != "bos" else 1, cv2.LINE_AA)
            cv2.circle(img, (round(x), round(y)), max(1, round(r * 0.6)), BLUE, 1, cv2.LINE_AA)
            if scores is not None:
                cv2.putText(img, f"{min(99, round(scores[i, j] * 100)):02d}", (round(x - r), round(y + r + 9)),
                            cv2.FONT_HERSHEY_PLAIN, 0.75, color if st and st != "bos" else (90, 90, 90), 1)
    return img
