"""Test yardımcıları: şablondan sentetik form görüntüsü üretimi."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from edesisomr.template import CORNER_KEYS, load_template

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "aa46cbce0ba7.json"


@pytest.fixture(scope="session")
def tpl():
    return load_template(TEMPLATE)


def synth_page(tpl, marks=None, size=(1240, 1754), angle=0.0, shift=(0, 0), drop=()):
    """Şablona göre sentetik sayfa çizer.

    marks: {blok_adı: [(satır, sütun), ...]} doldurulacak baloncuklar.
    drop: [(blok_adı, köşe_anahtarı)] çizilmeyecek köşe kareleri.
    Dönüş: (gri görüntü, {blok: (4,2) gerçek köşe merkezleri})
    """
    w, h = size
    img = np.full((h, w), 250, np.uint8)
    pxmm = w / tpl.page_size_mm[0]
    half = tpl.corner_square_mm * pxmm / 2
    marks = marks or {}
    truth = {}
    for b in tpl.blocks:
        pts = np.array([b.expected_corner(k) for k in CORNER_KEYS]) * [w, h]
        truth[b.name] = pts
        for k, (x, y) in zip(CORNER_KEYS, pts):
            if (b.name, k) in drop:
                continue
            cv2.rectangle(img, (round(x - half), round(y - half)), (round(x + half), round(y + half)), 30, -1)
        # baloncuklar: köşe dörtgeni içinde bilineer konum
        tl, tr, br, bl = pts
        r = b.bubble_radius_mm * pxmm
        filled = set(marks.get(b.name, []))
        for i, fy in enumerate(b.row_y):
            for j, fx in enumerate(b.col_x):
                top = tl + (tr - tl) * fx
                bot = bl + (br - bl) * fx
                c = top + (bot - top) * fy
                cc = (round(c[0]), round(c[1]))
                cv2.circle(img, cc, round(r), 150, 1, cv2.LINE_AA)
                if (i, j) in filled:
                    cv2.circle(img, cc, round(r * 0.9), 90, -1, cv2.LINE_AA)
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    M[:, 2] += shift
    out = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=250)
    moved = {}
    for n, pts in truth.items():
        moved[n] = (np.hstack([pts, np.ones((4, 1))]) @ M.T)
    return out, moved
