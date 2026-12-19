"""Opsiyonel başlık OCR'ı (yalnızca blok başlıkları için).

Sıra: sistemde `tesseract` (ve `tur` dili) varsa o; yoksa pip ile kurulan
`rapidocr_onnxruntime` (yalnızca tanıma modeli, ~15 MB, torch yok); hiçbiri yoksa OCR yok.
`EDESISOMR_OCR=none|tesseract|rapidocr` ile zorlanabilir.
OCR olmadan da otomatik tespit çalışır; ders blokları `ders_1`, `ders_2`... adlarını alır.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache

import cv2
import numpy as np


@lru_cache(maxsize=1)
def _tesseract_lang() -> str | None:
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    langs = {ln.strip() for ln in out.splitlines()}
    return "tur" if "tur" in langs else ("eng" if "eng" in langs else None)


_RAPID = None


def _rapid():
    global _RAPID
    if _RAPID is None:
        import logging

        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        logging.getLogger("RapidOCR").setLevel(logging.ERROR)
        _RAPID = RapidOCR()
    return _RAPID


@lru_cache(maxsize=1)
def backend() -> str | None:
    """Kullanılabilir OCR arka ucu: 'tesseract' | 'rapidocr' | None."""
    forced = os.environ.get("EDESISOMR_OCR", "").strip().lower()
    if forced == "none":
        return None
    if forced in ("", "tesseract") and _tesseract_lang():
        return "tesseract"
    if forced in ("", "rapidocr"):
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except Exception:  # noqa: BLE001 - kurulu değil / bozuk
            return None
        return "rapidocr"
    return None


def describe() -> str:
    b = backend()
    if b == "tesseract":
        return f"tesseract ({_tesseract_lang()})"
    if b == "rapidocr":
        return "rapidocr (onnxruntime)"
    return "yok"


def read_line(img: np.ndarray) -> str:
    """Tek satırlık başlık görüntüsünden metin; OCR yoksa veya hata olursa ''."""
    b = backend()
    if b is None or img is None or img.size == 0:
        return ""
    try:
        if b == "tesseract":
            ok, png = cv2.imencode(".png", img)
            r = subprocess.run(["tesseract", "stdin", "stdout", "-l", _tesseract_lang() or "eng", "--psm", "7"],
                               input=png.tobytes(), capture_output=True, timeout=20)
            return r.stdout.decode("utf-8", "replace").strip()
        res, _ = _rapid()(img, use_det=False, use_cls=False)
        if not res:
            return ""
        text, score = res[0][0], float(res[0][1])
        return text.strip() if score >= 0.4 else ""
    except Exception:  # noqa: BLE001 - OCR opsiyoneldir, hata akışı durdurmaz
        return ""
