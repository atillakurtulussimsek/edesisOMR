"""Şablonsuz otomatik blok tespiti (#9): birim testleri + sentetik formlar + örnek PDF'ler."""

import json
from pathlib import Path

import cv2
import numpy as np
import pymupdf as fitz
import pytest

from synth_form import SBlock, draw_form, standard_form
from edesisomr import autodetect as ad
from edesisomr.analyze import analyze_page
from edesisomr.pipeline import process_pages
from edesisomr.render import render_page
from edesisomr.template import auto_templates_dir, find_template, template_from_dict

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "SC45426121909570.pdf"
TARAMA = ROOT / "samples" / "tarama_047336.pdf"
PPM = 1240 / 210


@pytest.fixture(autouse=True)
def _no_ocr(monkeypatch):
    """Testler OCR kurulu olsun olmasın aynı sonucu versin."""
    monkeypatch.setenv("EDESISOMR_OCR", "none")
    from edesisomr import ocr

    ocr.backend.cache_clear()
    yield
    ocr.backend.cache_clear()


def _answers(n, seed=3):
    rng = np.random.default_rng(seed)
    return {q: int(rng.integers(0, 5)) for q in range(1, n + 1)}


def _read(img, tpl_dict):
    res = analyze_page(img, template_from_dict(tpl_dict))
    got = {q: ("ABCDE".index(v) if v and v in "ABCDE" else None) for q, v in res.answers.items()}
    return res, got


# ---- 1) kareler ---------------------------------------------------------------------

def test_kareler_qr_haric():
    img, _ = draw_form(standard_form(), qr_text="https://ornek/abc123")
    sq = ad.find_squares(img, PPM, ad.qr_box(img))
    assert len(sq) == 16  # 4 blok x 4 köşe; QR bulucu desenleri ve dolu baloncuklar yok
    assert all(abs(s.side / PPM - 4.0) < 0.6 for s in sq)


def test_kareler_qr_kutusu_olmadan_da_bulucu_desen_elenir():
    img, _ = draw_form(standard_form(), qr_text="abc")
    assert len(ad.find_squares(img, PPM, exclude=None)) == 16


# ---- 2) dikdörtgen gruplama ---------------------------------------------------------------

def _sq(pts):
    return [ad.Sq(x * PPM, y * PPM, 4 * PPM) for x, y in pts]


def test_gruplama_icinde_kare_olan_dikdortgen_aday_olmaz():
    # İki yan yana blok: A (10..60) ve B (80..130). A_tl + B_tr dikdörtgeni A_tr'yi içerir.
    pts = [(10, 10), (60, 10), (60, 60), (10, 60), (80, 10), (130, 10), (130, 60), (80, 60)]
    quads = ad.group_rectangles(_sq(pts), PPM)
    assert (0, 1, 2, 3) in quads and (4, 5, 6, 7) in quads
    assert all(not (q[0] == 0 and q[1] == 5) for q in quads)
    # Aradaki boşluk dikdörtgeni (A_tr, B_tl, B_bl, A_br) adaydır; ızgara doğrulaması eler.
    assert (1, 4, 7, 2) in quads


def test_gruplama_donuk_sayfa():
    pts = np.array([(10, 10), (60, 10), (60, 60), (10, 60)], float)
    th = np.deg2rad(3)
    R = np.array([[np.cos(th), -np.sin(th)], [np.sin(th), np.cos(th)]])
    quads = ad.group_rectangles(_sq((pts - 35) @ R.T + 100), PPM)
    assert quads == [(0, 1, 2, 3)]


# ---- 3) ızgara ----------------------------------------------------------------------------

def test_kafes_eksik_ve_zayif_uc():
    cen = np.array([5.0, 20.0, 30.0, 40.0, 60.0, 70.0])  # 50 eksik, 5 ve 20 farklı aralıkta
    sup = np.array([1.0, 2.0, 10, 10, 10, 10])
    start, pitch, n = ad.fit_lattice(cen, sup, min_pitch=5)
    assert abs(pitch - 10) < 1e-6 and abs(start - 30) < 1e-6 and n == 5  # 20 zayıf uç: atılır


def test_izgara_fit_alt_piksel():
    k = 6.0
    xs = 20.3 + np.arange(5) * 25.8
    ys = 14.7 + np.arange(12) * 25.5
    gx, gy = np.meshgrid(xs, ys)
    rng = np.random.default_rng(0)
    c = np.column_stack([gx.ravel() + rng.normal(0, .3, gx.size), gy.ravel() + rng.normal(0, .3, gx.size),
                         np.full(gx.size, 9.6), np.ones(gx.size)])
    c = np.vstack([c, [[3, 200, 9.6, 0.4]]])  # soru numarası gibi tek aykırı nokta
    g = ad.fit_grid(c.astype(np.float32), (160, 330), k)
    assert (g.rows, g.cols) == (12, 5)
    assert np.allclose(np.array(g.col_x) * 159, xs, atol=0.2)
    assert np.allclose(np.array(g.row_y) * 329, ys, atol=0.2)
    assert g.coverage == 1.0


@pytest.mark.parametrize("rows, cols, left, top, exp", [
    (10, 11, 0.09, 0.18, "digits"), (20, 5, 0.32, 0.05, "choices"), (7, 4, 0.3, 0.1, "choices"),
    (10, 5, 0.32, 0.05, "choices"), (10, 5, 0.09, 0.18, "digits"), (3, 3, 0.1, 0.1, None),
])
def test_blok_turu(rows, cols, left, top, exp):
    g = ad.Grid(rows, cols, [left], [top], 1.6, 1.0, 0.05, (4.3, 4.25))
    assert ad.classify(g, (5 + (cols - 1) * 4.3 + 5, 5 + (rows - 1) * 4.25 + 5)) == exp


# ---- 4) adlandırma ------------------------------------------------------------------------

def _blk(t, x, cols=11, rows=10):
    return ad.Block(np.array([[x, 0], [x + 50, 0], [x + 50, 50], [x, 50]], np.float32), (50, 50),
                    ad.Grid(rows, cols, [0.1], [0.1], 1.6, 1, 0, (4, 4)), t, 1.0)


def test_adlandirma_ocr_yok():
    bl = [_blk("digits", 500), _blk("digits", 10), _blk("choices", 10, 5, 20), _blk("choices", 100, 5, 7)]
    w = ad.name_blocks(bl)
    assert [b.name for b in bl] == ["ogrenci_no", "tc", "ders_1", "ders_2"]
    assert any("konuma gore" in x for x in w)


def test_adlandirma_baslikli_ve_bolunmus_ders():
    bl = [_blk("digits", 10), _blk("digits", 500), _blk("choices", 10, 5, 46), _blk("choices", 100, 5, 7),
          _blk("choices", 200, 5, 20)]
    ad.name_blocks(bl, ["Ogrenci No.", "TC Kimlik  No", "Fen iimleri", "Fen Bilimleri", "Tirkge"])
    assert [b.name for b in bl] == ["ogrenci_no", "tc", "fen_bilimleri_1", "fen_bilimleri_2", "turkce"]
    assert bl[4].display == "Türkçe" and bl[2].display == "Fen Bilimleri"


def test_tek_hane_blogu_uyari():
    bl = [_blk("digits", 10, cols=11), _blk("choices", 10, 5, 5)]
    w = ad.name_blocks(bl)
    assert bl[0].name == "tc" and any("tek hane" in x for x in w)


def test_slug_ve_eslesme():
    assert ad.slugify("Din Kültürü ve Ahlak Bilgisi") == "din_kulturu_ve_ahlak_bilgisi"
    assert ad.slugify("İngilizce") == "ingilizce"
    assert ad.match_title("Matematk", ad.KNOWN_SUBJECTS)[0] == "Matematik"
    assert ad.match_title("xq", ad.KNOWN_SUBJECTS)[0] is None
    assert ad.title_kind("Ogrenci No") == "ogrenci_no" and ad.title_kind("T Kimli No") == "tc"


# ---- 5) şablon üretimi ve sentetik formlar ---------------------------------------------------

def test_sablon_uretimi_sema_uyumlu():
    ans = _answers(42)
    img, _ = draw_form(standard_form(ans), qr_text="form42")
    r = ad.detect_template([img], "form42")
    assert r.ok, r.reason
    t = r.template
    assert t["status"] == "auto" and t["id"] == "form42" and t["question_count"] == 42
    assert [(b["name"], b["type"], b["rows"], b["cols"]) for b in t["blocks"]] == [
        ("tc", "digits", 10, 11), ("ogrenci_no", "digits", 10, 11),
        ("ders_1", "choices", 30, 5), ("ders_2", "choices", 12, 5)]
    assert [b.get("question_start") for b in t["blocks"]] == [None, None, 1, 31]
    assert t["txt_format"]["fields"] == [{"field": "ogrenci_no", "width": 11}, {"field": "tc", "width": 11},
                                         {"field": "cevaplar", "first": 1, "last": 42}]
    tpl = template_from_dict(json.loads(json.dumps(t)))  # JSON'a yazılıp okunabilir
    assert tpl.status == "auto" and len(tpl.blocks) == 4
    # Izgara gerçeğe 0.1 mm'den yakın
    blocks = standard_form(ans)
    for sb, b in zip(blocks, t["blocks"]):
        w, h = sb.size()
        exp = sb.centers()
        gx = np.array(b["grid"]["col_x"]) * w + sb.x
        gy = np.array(b["grid"]["row_y"]) * h + sb.y
        assert np.abs(gx - exp[0, :, 0]).max() < 0.15, b["name"]
        assert np.abs(gy - exp[:, 0, 1]).max() < 0.15, b["name"]


@pytest.mark.parametrize("layout", [
    dict(n1=20, n2=0), dict(n1=40, n2=15), dict(n1=25, n2=25, n3=10), dict(n1=8, n2=0),
])
def test_sentetik_farkli_yerlesimler_okunur(layout):
    n = sum(layout.values())
    ans = _answers(n, seed=n)
    blocks = standard_form(ans, **layout)
    img, _ = draw_form(blocks, qr_text="x")
    r = ad.detect_template([img], "x")
    assert r.ok, r.reason
    assert r.template["question_count"] == n
    res, got = _read(img, r.template)
    assert got == ans
    assert res.tc == "10000000146" and res.tc_valid and res.student_no == "00000000744"


def test_sentetik_dort_sutun_ve_kisa_ogrenci_no():
    ans = {q: q % 4 for q in range(1, 16)}
    blocks = [
        SBlock("digits", 10, 6, 130, 18, "Ogrenci No", marks={j: d for j, d in enumerate([0, 0, 1, 2, 3, 4])}),
        SBlock("digits", 10, 11, 18, 18, "TC", marks={j: int(d) for j, d in enumerate("10000000146")}),
        SBlock("choices", 15, 4, 20, 100, "Ders", marks={i: ans[i + 1] for i in range(15)}),
    ]
    img, _ = draw_form(blocks)
    r = ad.detect_template([img], "x")
    assert r.ok
    names = [(b["name"], b["cols"]) for b in r.template["blocks"]]
    assert names == [("tc", 11), ("ogrenci_no", 6), ("ders_1", 4)]
    assert r.template["blocks"][2]["labels"] == ["A", "B", "C", "D"]
    res, got = _read(img, r.template)
    assert got == ans and res.student_no == "001234"


@pytest.mark.parametrize("kw", [
    dict(angle=2.5), dict(angle=-1.5, shift=(30, -20)), dict(contrast=0.45),
    dict(noise=18), dict(angle=1.0, contrast=0.6, noise=10),
])
def test_dayaniklilik_ayni_bloklar(kw):
    ans = _answers(42, seed=1)
    ref, _ = draw_form(standard_form(ans), qr_text="q")
    img, _ = draw_form(standard_form(ans), qr_text="q", **kw)
    a, b = ad.detect_page(ref), ad.detect_page(img)
    assert ad._signature(b) == ad._signature(a)
    r = ad.detect_template([img], "q")
    assert r.ok, r.reason
    _, got = _read(img, r.template)
    assert got == ans


def test_cok_sayfa_tutarsiz_sayfa_atilir():
    ans = _answers(42)
    p1, _ = draw_form(standard_form(ans), qr_text="q")
    p2, _ = draw_form(standard_form(ans), qr_text="q", angle=1.0)
    bad = np.full_like(p1, 248)  # boş sayfa
    r = ad.detect_template([p1, bad, p2], "q")
    assert r.ok and r.detection.pages_used == 2 and r.detection.page_indices == [0, 2]
    assert any("3 sayfanin 2" in w for w in r.warnings)


def test_bos_sayfa_basarisiz():
    r = ad.detect_template([np.full((1754, 1240), 248, np.uint8)] * 2, "q")
    assert not r.ok and r.template is None and r.reason


def test_tc_kontrolu_ile_yer_degistirme():
    # TC sağda, öğrenci no solda (ikisi de 11 hane): konum kuralı yanılır, TC algoritması düzeltir.
    blocks = standard_form(_answers(30), tc="00000000744", no="10000000146", n1=30, n2=0)
    imgs = [draw_form(blocks)[0], draw_form(blocks, angle=0.5)[0]]
    r = ad.detect_template(imgs, "x")
    names = [b["name"] for b in r.template["blocks"][:2]]
    assert names == ["ogrenci_no", "tc"]
    assert any("TC kontrol" in w for w in r.warnings)
    res, _ = _read(imgs[0], r.template)
    assert res.tc == "10000000146" and res.student_no == "00000000744"


def test_ocr_basliklari(monkeypatch):
    blocks = standard_form(_answers(42))
    img, _ = draw_form(blocks)
    seq = iter(["TC Kimlik No", "Ogrenci No", "Fen Bilimleri", "Fen Bilimleri"])
    r = ad.detect_template([img], "x", ocr=lambda im: next(seq))
    assert [b["name"] for b in r.template["blocks"]] == ["tc", "ogrenci_no", "fen_bilimleri_1", "fen_bilimleri_2"]
    assert r.template["subjects"] == [{"ad": "Fen Bilimleri", "ilk": 1, "son": 42}]


# ---- 6) akış (pipeline) -------------------------------------------------------------------

def _synth_pdf(path, pages):
    doc = fitz.open()
    for g in pages:
        h, w = g.shape
        page = doc.new_page(width=w * 72 / 150, height=h * 72 / 150)
        page.insert_image(page.rect, stream=cv2.imencode(".png", g)[1].tobytes())
    doc.save(path)
    return str(path)


def test_akis_qr_ile_otomatik_sablon_kaydedilir_ve_tekrar_kullanilir(tmp_path):
    ans = _answers(42)
    pages = [draw_form(standard_form(ans), qr_text="yeniform1", angle=a)[0] for a in (0, 0.7, -0.5, 1.2)]
    pdf = _synth_pdf(tmp_path / "s.pdf", pages)
    tdir = tmp_path / "tpl"
    tdir.mkdir()
    infos = []
    recs = process_pages(pdf, [0, 1, 2, 3], templates_dir=str(tdir), auto_info=infos)
    assert len(infos) == 1 and infos[0]["ok"] and infos[0]["sayfalar"] == [0, 1, 2]
    saved = auto_templates_dir(tdir) / "yeniform1.json"
    assert saved.is_file() and json.loads(saved.read_text())["status"] == "auto"
    assert all(r["sablon"] == "yeniform1" and r["okundu"] and r["sablon_durumu"] == "auto" for r in recs)
    assert all(r["cevaplar"] == {str(q): "ABCDE"[v] for q, v in ans.items()} for r in recs)
    # ikinci yükleme: kayıtlı şablon kullanılır, yeniden tespit yok
    infos2 = []
    recs2 = process_pages(pdf, [0, 3], templates_dir=str(tdir), auto_info=infos2, workers=2)
    assert infos2 == [] and [r["sablon"] for r in recs2] == ["yeniform1"] * 2


def test_akis_qrsiz_parmak_izi(tmp_path):
    ans = _answers(42)
    pages = [draw_form(standard_form(ans), angle=a)[0] for a in (0, 0.6)]
    pdf = _synth_pdf(tmp_path / "s.pdf", pages)
    infos = []
    recs = process_pages(pdf, [0, 1], templates_dir=str(tmp_path), auto_info=infos)
    assert infos[0]["ok"] and infos[0]["id"].startswith("auto-")
    assert all(r["okundu"] and r["sablon"] == infos[0]["id"] for r in recs)
    assert all("qr:okunamadi→otomatik" in r["uyarilar"] for r in recs)


def test_akis_dusuk_guven_okunmaz(tmp_path, monkeypatch):
    monkeypatch.setattr(ad, "MIN_CONFIDENCE", 0.99)
    pages = [draw_form(standard_form(), qr_text="dusuk")[0]]
    pdf = _synth_pdf(tmp_path / "s.pdf", pages)
    infos = []
    recs = process_pages(pdf, [0], templates_dir=str(tmp_path), auto_info=infos)
    assert not infos[0]["ok"] and "güven" in infos[0]["neden"]
    assert not recs[0]["okundu"] and any("otomatik tespit basarisiz" in w for w in recs[0]["uyarilar"])
    assert not (auto_templates_dir(tmp_path) / "dusuk.json").exists()


def test_akis_auto_kapali(tmp_path):
    pdf = _synth_pdf(tmp_path / "s.pdf", [draw_form(standard_form(), qr_text="kapali")[0]])
    recs = process_pages(pdf, [0], templates_dir=str(tmp_path), auto=False)
    assert not recs[0]["okundu"] and recs[0]["uyarilar"] == ["sablon bulunamadi (qr: kapali); sayfa okunmadi"]


def test_elle_sablon_oncelikli(tmp_path):
    # aynı kimlikte hem elle hem otomatik şablon: elle yazılmış kullanılır
    (tmp_path / "auto").mkdir()
    man = json.loads((ROOT / "templates" / "aa46cbce0ba7.json").read_text(encoding="utf-8"))
    (tmp_path / "aa46cbce0ba7.json").write_text(json.dumps(man), encoding="utf-8")
    other = dict(man, name="otomatik kopya", status="auto")
    (tmp_path / "auto" / "aa46cbce0ba7.json").write_text(json.dumps(other), encoding="utf-8")
    t = find_template("aa46cbce0ba7", tmp_path)
    assert t.status is None and t.name == man["name"]


# ---- 7) örnek PDF'ler: otomatik tespit = elle şablon ------------------------------------------

def _compare_with_manual(tmp_path, pdf, manual_id, pages):
    tdir = tmp_path / "bos"
    tdir.mkdir()
    infos = []
    auto = process_pages(str(pdf), pages, templates_dir=str(tdir), auto_info=infos)
    assert infos and infos[0]["ok"] and infos[0]["id"] == manual_id
    man = process_pages(str(pdf), pages)  # elle yazılmış şablonlar
    keys = ("tc", "tc_gecerli", "ogrenci_no", "cevaplar", "uyarilar", "okundu")
    for a, m in zip(auto, man):
        assert {k: a[k] for k in keys} == {k: m[k] for k in keys}, a["sayfa"]
    return infos[0]


@pytest.mark.skipif(not TARAMA.exists(), reason="ornek PDF yok")
def test_ornek_tarama_otomatik_elle_ayni(tmp_path):
    info = _compare_with_manual(tmp_path, TARAMA, "55a29978272e", list(range(9)))
    assert info["blok"] == 3 and info["soru"] == 20


@pytest.mark.skipif(not SAMPLE.exists(), reason="ornek PDF yok")
def test_ornek_fen_otomatik_elle_ayni(tmp_path):
    info = _compare_with_manual(tmp_path, SAMPLE, "aa46cbce0ba7", list(range(12)))
    assert info["blok"] == 4 and info["soru"] == 53


@pytest.mark.skipif(not SAMPLE.exists(), reason="ornek PDF yok")
def test_ornek_izgara_elle_sablona_yakin(tmp_path):
    pages = [render_page(str(SAMPLE), i, 150) for i in range(3)]
    r = ad.detect_template(pages, "aa46cbce0ba7")
    man = json.loads((ROOT / "templates" / "aa46cbce0ba7.json").read_text(encoding="utf-8"))
    for a, m in zip(r.template["blocks"], man["blocks"]):
        assert (a["rows"], a["cols"], a["type"]) == (m["rows"], m["cols"], m["type"])
        dx = np.abs(np.array(a["grid"]["col_x"]) - m["grid"]["col_x"]).max() * m["size_mm"][0]
        dy = np.abs(np.array(a["grid"]["row_y"]) - m["grid"]["row_y"]).max() * m["size_mm"][1]
        assert dx < 0.2 and dy < 0.2, (m["name"], dx, dy)
