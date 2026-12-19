"""55a29978272e şablonu (#7), tanımsız şablonda okumama (#8), karışık şablonlu PDF'te TXT."""

import json
import shutil
from pathlib import Path

import cv2
import pymupdf as fitz
import pytest

from edesisomr.export import default_txt_format, txt_line_width, write_outputs
from edesisomr.pipeline import process_pages, txt_groups
from edesisomr.render import render_page
from edesisomr.template import load_template

ROOT = Path(__file__).resolve().parent.parent
TPL_DIR = ROOT / "templates"
NEW_ID = "55a29978272e"
OLD_ID = "aa46cbce0ba7"
TARAMA = ROOT / "samples" / "tarama_047336.pdf"
SC45 = ROOT / "samples" / "SC45426121909570.pdf"

needs_tarama = pytest.mark.skipif(not TARAMA.exists(), reason="tarama_047336.pdf yok")
needs_both = pytest.mark.skipif(not (TARAMA.exists() and SC45.exists()), reason="ornek PDF'ler yok")


def _tdir(tmp_path, ids):
    d = tmp_path / "templates"
    d.mkdir(exist_ok=True)
    for i in ids:
        shutil.copy(TPL_DIR / f"{i}.json", d / f"{i}.json")
    return str(d)


def _pdf(path, parts):
    """parts: [(kaynak_pdf, sayfa_index)] -> tek PDF (görüntüler aynen kopyalanır)."""
    doc = fitz.open()
    for src, i in parts:
        with fitz.open(src) as s:
            doc.insert_pdf(s, from_page=i, to_page=i)
    doc.save(path)
    return str(path)


def _pdf_masked_qr(path, src, i):
    """Sayfanın QR'ı beyazlanmış 150 dpi kopyası."""
    g = render_page(str(src), i, 150).copy()
    pts = cv2.QRCodeDetector().detect(g)[1]
    assert pts is not None
    (x0, y0), (x1, y1) = pts.reshape(-1, 2).min(axis=0), pts.reshape(-1, 2).max(axis=0)
    g[max(0, int(y0) - 10):int(y1) + 10, max(0, int(x0) - 10):int(x1) + 10] = 255
    doc = fitz.open()
    h, w = g.shape
    page = doc.new_page(width=w * 72 / 150, height=h * 72 / 150)
    page.insert_image(page.rect, stream=cv2.imencode(".png", g)[1].tobytes())
    doc.save(path)
    return str(path)


# ---- şablon yükleme ----------------------------------------------------------------

def test_yeni_sablon_yuklenir():
    t = load_template(TPL_DIR / f"{NEW_ID}.json")
    assert t.id == NEW_ID
    assert [b.name for b in t.blocks] == ["tc", "ogrenci_no", "turkce"]
    tc, no, tr = t.blocks
    assert (tc.rows, tc.cols, no.rows, no.cols) == (10, 11, 10, 11)
    assert (tr.type, tr.rows, tr.cols, tr.question_start, tr.labels) == ("choices", 20, 5, 1, list("ABCDE"))
    assert txt_line_width(t.txt_format) == 42
    assert t.txt_format["line_ending"] == "\r\n" and t.txt_format["encoding"] == "ascii"


def test_varsayilan_txt_soru_sayisina_gore():
    t = load_template(TPL_DIR / f"{NEW_ID}.json")
    t.txt_format = None
    f = default_txt_format(t)
    assert [x for x in f["fields"] if x["field"] == "cevaplar"][0]["last"] == 20
    assert txt_line_width(f) == 42
    assert txt_line_width(default_txt_format(load_template(TPL_DIR / f"{OLD_ID}.json"))) == 75
    assert txt_line_width(default_txt_format()) == 75


# ---- gerçek okuma --------------------------------------------------------------------

@needs_tarama
def test_tarama_okunur(tmp_path):
    recs = process_pages(str(TARAMA), [0, 1], templates_dir=_tdir(tmp_path, [OLD_ID, NEW_ID]))
    assert [r["sablon"] for r in recs] == [NEW_ID, NEW_ID]
    p1, p2 = recs
    # sayfa 1: elle "200" yazılmış ama 9. sütunda "2" işaretlenmemiş
    assert p1["ogrenci_no"] == "00000000?00" and p1["tc"] == ""
    assert "".join(p1["cevaplar"][str(q)] or "." for q in range(1, 21)) == "DDEAAAECBD.ECABADEEB"
    assert p2["ogrenci_no"] == "912" and p2["tc"] == "14105762534" and p2["tc_gecerli"]
    assert "".join(p2["cevaplar"][str(q)] or "." for q in range(1, 21)) == "DDEAA.EC.C.C.ADADEE."
    assert not any("kose" in w or "qr:" in w for r in recs for w in r["uyarilar"])


# ---- tanımsız şablon: sayfa okunmaz (#8) ---------------------------------------------

@needs_tarama
def test_tanimsiz_qr_sayfa_okunmaz(tmp_path):
    recs = process_pages(str(TARAMA), [0, 1], templates_dir=_tdir(tmp_path, [OLD_ID]), auto=False)
    for r in recs:
        assert r["qr"] == NEW_ID and r["sablon"] == "" and r["okundu"] is False
        assert r["uyarilar"] == [f"sablon bulunamadi (qr: {NEW_ID}); sayfa okunmadi"]
        assert r["cevaplar"] == {} and r["ogrenci_no"] == ""


@needs_tarama
def test_qr_okunamaz_tek_yanlis_sablon_kabul_edilmez(tmp_path):
    pdf = _pdf_masked_qr(tmp_path / "m.pdf", TARAMA, 1)
    rec = process_pages(pdf, [0], templates_dir=_tdir(tmp_path, [OLD_ID]), auto=False)[0]
    assert rec["sablon"] == "" and rec["okundu"] is False
    assert rec["uyarilar"] == ["sablon bulunamadi (qr: okunamadi); sayfa okunmadi"]


@needs_tarama
def test_qr_okunamaz_dogru_sablon_kose_eslesmesiyle(tmp_path):
    pdf = _pdf_masked_qr(tmp_path / "m.pdf", TARAMA, 1)
    rec = process_pages(pdf, [0], templates_dir=_tdir(tmp_path, [OLD_ID, NEW_ID]))[0]
    assert rec["sablon"] == NEW_ID
    assert "qr:okunamadi→kose_eslesme" in rec["uyarilar"]
    assert rec["ogrenci_no"] == "912"


# ---- karışık şablonlu PDF: şablon başına TXT -----------------------------------------

@needs_both
def test_karisik_pdf_sablon_basina_txt(tmp_path):
    pdf = _pdf(tmp_path / "k.pdf", [(SC45, 0), (TARAMA, 1), (SC45, 1)])
    recs = process_pages(pdf, [0, 1, 2], templates_dir=_tdir(tmp_path, [OLD_ID, NEW_ID]))
    assert [r["sablon"] for r in recs] == [OLD_ID, NEW_ID, OLD_ID]
    groups = txt_groups(recs, None, _tdir(tmp_path, [OLD_ID, NEW_ID]))
    assert [(g["sablon"], [r["sayfa"] for r in g["kayitlar"]]) for g in groups] == [
        (OLD_ID, [1, 3]), (NEW_ID, [2])]
    out = write_outputs(recs, tmp_path, ["txt", "csv"], stem="k", txt_groups=groups)
    names = sorted(p.name for p in out)
    assert names == ["k.csv", f"k_{NEW_ID}.txt", f"k_{OLD_ID}.txt"]
    old = (tmp_path / f"k_{OLD_ID}.txt").read_bytes().split(b"\r\n")
    new = (tmp_path / f"k_{NEW_ID}.txt").read_bytes().split(b"\r\n")
    assert [len(x) for x in old] == [75, 75, 0] and [len(x) for x in new] == [42, 0]
    assert new[0].startswith(b"912        14105762534")
    assert not (tmp_path / "k.txt").exists()


@needs_tarama
def test_tek_sablon_tek_txt(tmp_path):
    recs = process_pages(str(TARAMA), [0, 1], templates_dir=_tdir(tmp_path, [OLD_ID, NEW_ID]))
    groups = txt_groups(recs, None, _tdir(tmp_path, [OLD_ID, NEW_ID]))
    out = write_outputs(recs, tmp_path, ["txt"], stem="t", txt_groups=groups)
    assert [p.name for p in out] == ["t.txt"]
    assert [len(x) for x in out[0].read_bytes().split(b"\r\n")] == [42, 42, 0]


def test_txt_groups_okunmayan_sayfa():
    """Tek şablon + okunmayan sayfa: tek dosya (eski davranış), okunmayan sayfa boş satır."""
    recs = [{"sayfa": 1, "sablon": OLD_ID}, {"sayfa": 2, "sablon": ""}]
    g = txt_groups(recs, None, str(TPL_DIR))
    assert len(g) == 1 and g[0]["sablon"] == OLD_ID and len(g[0]["kayitlar"]) == 2
    recs.append({"sayfa": 3, "sablon": NEW_ID})
    g = txt_groups(recs, None, str(TPL_DIR))
    assert [x["sablon"] for x in g] == [OLD_ID, NEW_ID]
    assert sum(len(x["kayitlar"]) for x in g) == 2  # okunmayan sayfa TXT'ye girmez
    assert json.dumps(g[1]["format"]["fields"][-1]) == json.dumps({"field": "cevaplar", "first": 1, "last": 20})
