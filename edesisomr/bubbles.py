"""Baloncuk skorlama ve karar mantığı (saf algoritma, I/O yok)."""

from __future__ import annotations

from dataclasses import dataclass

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
