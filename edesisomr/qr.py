"""QR kod okuma (OpenCV QRCodeDetector)."""

from __future__ import annotations

import cv2
import numpy as np


def read_qr(gray: np.ndarray) -> str | None:
    """Sayfadaki QR metnini döndürür; okunamazsa None.

    Önce tüm sayfa, sonra üst bölge ve eşiklenmiş sürüm denenir.
    """
    det = cv2.QRCodeDetector()
    h = gray.shape[0]
    tries = [gray, gray[: h // 3]]
    _, bw = cv2.threshold(gray[: h // 3], 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    tries.append(bw)
    for img in tries:
        try:
            text, _, _ = det.detectAndDecode(img)
        except cv2.error:
            text = ""
        if text:
            return text.strip()
    return None
