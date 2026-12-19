"""Otomatik şablon seçimi: QR -> çoğunluk -> köşe eşleşmesi -> hata."""

import json
from pathlib import Path

import cv2
import pymupdf as fitz
import pytest

from edesisomr import pipeline
from edesisomr.pipeline import process_pages
from edesisomr.render import render_page

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "SC45426121909570.pdf"
TPL_ID = "aa46cbce0ba7"

pytestmark = pytest.mark.skipif(not SAMPLE.exists(), reason="ornek PDF yok")


def _mask_qr(gray):
    pts = cv2.QRCodeDetector().detect(gray)[1]
    assert pts is not None, "QR bulunamadi"
    x0, y0 = pts.reshape(-1, 2).min(axis=0)
    x1, y1 = pts.reshape(-1, 2).max(axis=0)
    out = gray.copy()
    out[max(0, int(y0) - 10):int(y1) + 10, max(0, int(x0) - 10):int(x1) + 10] = 255
    return out


def _make_pdf(path, masked, n=3):
    """Örnek PDF'in ilk n sayfası; masked listesindeki sayfaların QR'ı beyazlanır."""
    doc = fitz.open()
    for i in range(n):
        g = render_page(str(SAMPLE), i, 150)
        if i in masked:
            g = _mask_qr(g)
        h, w = g.shape
        page = doc.new_page(width=w * 72 / 150, height=h * 72 / 150)
        ok, png = cv2.imencode(".png", g)
        page.insert_image(page.rect, stream=png.tobytes())
    doc.save(path)
    return str(path)


def _templates_dir(tmp_path, with_decoy):
    d = tmp_path / "templates"
    d.mkdir()
    data = json.loads((ROOT / "templates" / f"{TPL_ID}.json").read_text(encoding="utf-8"))
    (d / f"{TPL_ID}.json").write_text(json.dumps(data), encoding="utf-8")
    if with_decoy:
        dec = json.loads(json.dumps(data))
        dec["id"] = "decoy"
        for b in dec["blocks"]:
            for k, (x0, y0, x1, y1) in b["search_regions"].items():
                b["search_regions"][k] = [x0 * 0.5, y0 * 0.5, x1 * 0.5, y1 * 0.5]
        (d / "decoy.json").write_text(json.dumps(dec), encoding="utf-8")
    return str(d)


def test_qrsiz_sayfa_cogunluk(tmp_path):
    pdf = _make_pdf(tmp_path / "a.pdf", masked={1})
    recs = process_pages(pdf, [0, 1, 2], templates_dir=_templates_dir(tmp_path, True))
    assert [r["sablon"] for r in recs] == [TPL_ID] * 3
    assert recs[1]["qr"] == "" and "qr:okunamadi→cogunluk" in recs[1]["uyarilar"]
    assert not any("qr:" in w for w in recs[0]["uyarilar"] + recs[2]["uyarilar"])
    assert [r["sayfa"] for r in recs] == [1, 2, 3]


def test_cogunluk_paralel(tmp_path):
    pdf = _make_pdf(tmp_path / "a.pdf", masked={0, 2})
    seen = []
    recs = process_pages(pdf, [0, 1, 2], workers=2, templates_dir=_templates_dir(tmp_path, True),
                         progress=lambda d, t: seen.append((d, t)))
    assert [r["sablon"] for r in recs] == [TPL_ID] * 3
    assert "qr:okunamadi→cogunluk" in recs[0]["uyarilar"]
    assert seen[-1] == (3, 3) and len(seen) == 3


def test_hic_qr_yok_kose_eslesmesi(tmp_path):
    pdf = _make_pdf(tmp_path / "a.pdf", masked={0, 1}, n=2)
    recs = process_pages(pdf, [0, 1], templates_dir=_templates_dir(tmp_path, True))
    assert [r["sablon"] for r in recs] == [TPL_ID] * 2
    assert all("qr:okunamadi→kose_eslesme" in r["uyarilar"] for r in recs)


def test_tek_sablon_dogrudan(tmp_path):
    pdf = _make_pdf(tmp_path / "a.pdf", masked={0}, n=1)
    recs = process_pages(pdf, [0], templates_dir=_templates_dir(tmp_path, False))
    assert recs[0]["sablon"] == TPL_ID and "qr:okunamadi→kose_eslesme" in recs[0]["uyarilar"]


def test_bilinmeyen_qr_kimligi(tmp_path, monkeypatch):
    pdf = _make_pdf(tmp_path / "a.pdf", masked=set())
    n = {"i": 0}

    def fake_qr(gray):
        n["i"] += 1
        return "zzzz" if n["i"] == 2 else pipeline_read_qr(gray)

    pipeline_read_qr = pipeline.read_qr
    monkeypatch.setattr(pipeline, "read_qr", fake_qr)
    recs = process_pages(pdf, [0, 1, 2], templates_dir=_templates_dir(tmp_path, True), auto=False)
    # QR okundu ama tanımsız: çoğunluk/köşe eşleşmesiyle tahmin edilmez, sayfa okunmaz (#8)
    assert [r["sablon"] for r in recs] == [TPL_ID, "", TPL_ID]
    assert recs[1]["qr"] == "zzzz" and recs[1]["okundu"] is False
    assert recs[1]["uyarilar"] == ["sablon bulunamadi (qr: zzzz); sayfa okunmadi"]
    assert recs[1]["cevaplar"] == {} and recs[1]["tc"] == ""


def test_hicbiri_olmazsa_sayfa_isaretlenir(tmp_path):
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    pdf = tmp_path / "bos.pdf"
    doc.save(pdf)
    recs = process_pages(str(pdf), [0], templates_dir=_templates_dir(tmp_path, True))
    assert recs[0]["sablon"] == ""
    assert "sablon bulunamadi (qr: okunamadi); sayfa okunmadi" in recs[0]["uyarilar"]


def test_template_zorlama(tmp_path):
    pdf = _make_pdf(tmp_path / "a.pdf", masked={0}, n=1)
    recs = process_pages(pdf, [0], template_path=str(ROOT / "templates" / f"{TPL_ID}.json"),
                         templates_dir=_templates_dir(tmp_path, True))
    assert recs[0]["sablon"] == TPL_ID
    assert not any(w.startswith("qr:") for w in recs[0]["uyarilar"])
