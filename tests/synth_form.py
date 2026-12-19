"""Sentetik optik form çizimi (şablondan bağımsız): otomatik tespit testleri için.

Blok: 4 köşesinde dolu kare, ince çerçeve, üstte başlık, baloncuk ızgarası.
digits: üstte elle yazma kutuları + 10 satır (0-9). choices: solda soru numarası + A-E.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

PITCH_X = 4.3  # mm
PITCH_Y = 4.25
R_MM = 1.6
SQ_MM = 4.0


@dataclass
class SBlock:
    type: str  # digits | choices
    rows: int
    cols: int
    x: float  # sol üst köşe karesi merkezi (mm)
    y: float
    title: str = ""
    q0: int = 1  # choices: basılı ilk soru numarası
    marks: dict = field(default_factory=dict)  # grup -> seçenek indeksi

    def margins(self) -> tuple[float, float, float, float]:
        """(sol, üst, sağ, alt) köşe merkezinden ilk/son baloncuk merkezine (mm)."""
        if self.type == "digits":
            return 5.0, 9.6, 5.0, 5.0
        return 10.5, 5.0, 5.0, 5.0

    def size(self) -> tuple[float, float]:
        l, t, r, b = self.margins()
        return l + (self.cols - 1) * PITCH_X + r, t + (self.rows - 1) * PITCH_Y + b

    def centers(self) -> np.ndarray:
        """(rows, cols, 2) baloncuk merkezleri (mm, sayfa)."""
        l, t, _, _ = self.margins()
        xs = self.x + l + np.arange(self.cols) * PITCH_X
        ys = self.y + t + np.arange(self.rows) * PITCH_Y
        gx, gy = np.meshgrid(xs, ys)
        return np.stack([gx, gy], axis=-1)

    def corners(self) -> np.ndarray:
        w, h = self.size()
        return np.array([[self.x, self.y], [self.x + w, self.y], [self.x + w, self.y + h], [self.x, self.y + h]])


def draw_form(blocks: list[SBlock], size=(1240, 1754), qr_text: str | None = None,
              angle: float = 0.0, shift=(0, 0), noise: float = 0.0, contrast: float = 1.0,
              seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Gri sayfa ve uygulanan 2x3 dönüşüm (mm*ppm -> piksel) döner."""
    w, h = size
    ppm = w / 210.0
    img = np.full((h, w), 248, np.uint8)

    def P(pt):
        return (round(pt[0] * ppm), round(pt[1] * ppm))

    for b in blocks:
        c = b.corners()
        half = SQ_MM / 2
        for x, y in c:
            cv2.rectangle(img, P((x - half, y - half)), P((x + half, y + half)), 35, -1)
        # çerçeve (köşe karelerinin içinde)
        l, t, r, bt = b.margins()
        fx0, fy0 = b.x + l - 2.5, b.y + (t - 7.0 if b.type == "digits" else 2.6)
        fx1, fy1 = c[2][0] - r + 2.5, c[2][1] - bt + 2.5
        if b.type == "choices":
            fx0 = b.x + 2.6
        cv2.rectangle(img, P((fx0, fy0)), P((fx1, fy1)), 90, 1)
        if b.title:
            tx = b.x + 4.0
            cv2.putText(img, b.title, P((tx, b.y + 1.2)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, 40, 1, cv2.LINE_AA)
        cen = b.centers()
        if b.type == "digits":
            for j in range(b.cols):  # elle yazma kutuları
                x = cen[0, j, 0]
                cv2.rectangle(img, P((x - 1.9, b.y + 3.4)), P((x + 1.9, b.y + 7.4)), 170, 1)
        else:
            for i in range(b.rows):
                y = cen[i, 0, 1]
                cv2.putText(img, str(b.q0 + i), P((b.x + 3.2, y + 1.0)), cv2.FONT_HERSHEY_PLAIN, 0.8, 110, 1)
        rr = round(R_MM * ppm)
        for i in range(b.rows):
            for j in range(b.cols):
                x, y = cen[i, j]
                cv2.circle(img, P((x, y)), rr, 120, 1, cv2.LINE_AA)
                lab = str(i) if b.type == "digits" else "ABCDE"[j]
                cv2.putText(img, lab, P((x - 0.7, y + 0.8)), cv2.FONT_HERSHEY_PLAIN, 0.55, 170, 1)
        for g, k in b.marks.items():
            i, j = (k, g) if b.type == "digits" else (g, k)
            x, y = cen[i, j]
            cv2.circle(img, P((x, y)), round(1.35 * ppm), 70, -1, cv2.LINE_AA)
    if qr_text:
        qr = cv2.QRCodeEncoder.create().encode(qr_text)
        s = round(30 * ppm)
        qr = cv2.resize(qr, (s, s), interpolation=cv2.INTER_NEAREST)
        x0, y0 = round(90 * ppm), round(12 * ppm)
        img[y0:y0 + s, x0:x0 + s] = np.where(qr > 0, 248, 25).astype(np.uint8)
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    M[:, 2] += shift
    out = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=248).astype(np.float32)
    out = 255 - (255 - out) * contrast
    if noise:
        out += np.random.default_rng(seed).normal(0, noise, out.shape)
    return np.clip(out, 0, 255).astype(np.uint8), M


def standard_form(answers: dict[int, int] | None = None, tc: str = "10000000146",
                  no: str = "00000000744", n1: int = 30, n2: int = 12, n3: int = 0) -> list[SBlock]:
    """TC (sol) + Öğrenci No (sağ) + ders blokları (n1, n2, n3 soru)."""
    answers = answers or {}
    blocks = [
        SBlock("digits", 10, 11, 18, 18, "TC Kimlik No", marks={j: int(d) for j, d in enumerate(tc)}),
        SBlock("digits", 10, len(no), 130, 18, "Ogrenci No", marks={j: int(d) for j, d in enumerate(no)}),
    ]
    x, q = 10.0, 1
    for n in (n1, n2, n3):
        if not n:
            continue
        marks = {i: answers[q + i] for i in range(n) if q + i in answers}
        blocks.append(SBlock("choices", n, 5, x, 90, "Ders", q0=q, marks=marks))
        x += 45
        q += n
    return blocks
