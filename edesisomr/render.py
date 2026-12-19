"""PDF sayfalarını gri (uint8) görüntüye çevirme. Tek I/O katmanı burasıdır."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pymupdf


def page_count(pdf_path: str) -> int:
    with pymupdf.open(pdf_path) as doc:
        return doc.page_count


def _pix_to_gray(pix: "pymupdf.Pixmap") -> np.ndarray:
    arr = np.frombuffer(pix.samples, dtype=np.uint8)
    arr = arr.reshape(pix.h, pix.stride)[:, : pix.w * pix.n]
    if pix.n != 1:
        arr = arr.reshape(pix.h, pix.w, pix.n).mean(axis=2).astype(np.uint8)
    return np.ascontiguousarray(arr)


def render_page(pdf_path: str, index: int, dpi: int = 150) -> np.ndarray:
    """Tek sayfayı (0 tabanlı index) gri uint8 dizi olarak döndürür."""
    with pymupdf.open(pdf_path) as doc:
        pix = doc[index].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        return _pix_to_gray(pix)


def render_pages(
    pdf_path: str, dpi: int = 150, pages: list[int] | None = None
) -> Iterator[tuple[int, np.ndarray]]:
    """(0 tabanlı index, gri görüntü) çiftleri üretir."""
    with pymupdf.open(pdf_path) as doc:
        idx = pages if pages is not None else range(doc.page_count)
        for i in idx:
            pix = doc[i].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
            yield i, _pix_to_gray(pix)


def embedded_image_info(pdf_path: str, index: int = 0) -> list[dict]:
    """Sayfadaki gömülü görüntülerin piksel boyutu ve etkin dpi bilgisi."""
    out = []
    with pymupdf.open(pdf_path) as doc:
        page = doc[index]
        for info in page.get_image_info(xrefs=True):
            x0, y0, x1, y1 = info["bbox"]
            w_in = (x1 - x0) / 72.0
            out.append(
                {
                    "width": info["width"],
                    "height": info["height"],
                    "dpi": round(info["width"] / w_in) if w_in else None,
                    "colorspace": info.get("colorspace"),
                }
            )
    return out
