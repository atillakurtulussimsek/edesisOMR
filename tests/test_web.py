"""Web arayüzü testleri (FastAPI TestClient)."""

import time
from pathlib import Path

import pymupdf as fitz
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from edesisomr.pipeline import process_pages, resolve_txt_format  # noqa: E402
from edesisomr.export import write_txt  # noqa: E402
from edesisomr.web.app import Settings, create_app, safe_stem  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "SC45426121909570.pdf"
TPL_ID = "aa46cbce0ba7"


def blank_pdf(n=2) -> bytes:
    doc = fitz.open()
    for _ in range(n):
        doc.new_page(width=595, height=842)
    return doc.tobytes()


def sample_pdf(pages=2) -> bytes:
    src = fitz.open(SAMPLE)
    src.select(list(range(pages)))
    return src.tobytes()


def make_client(tmp_path, **kw):
    kw.setdefault("workers", 1)
    kw.setdefault("tmp_root", tmp_path)
    return TestClient(create_app(Settings(**kw)))


def wait_done(c, jid, auth=None, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/jobs/{jid}", auth=auth).json()
        if j["durum"] in ("done", "error"):
            return j
        time.sleep(0.1)
    raise AssertionError("zaman asimi")


def upload(c, data, name="deneme.pdf", **kw):
    return c.post("/api/jobs", params={"ad": name}, content=data,
                  headers={"content-type": "application/pdf"}, **kw)


def test_safe_stem():
    assert safe_stem("SC45426121909570.pdf") == "SC45426121909570"
    assert safe_stem("../../etc/pass wd.PDF") == "pass_wd"
    assert safe_stem("C:\\x\\y.pdf") == "y"
    assert safe_stem(".pdf") == "sonuc"


def test_sablon_parametresi_yok_sayilir(tmp_path):
    with make_client(tmp_path) as c:
        r = c.post("/api/jobs", params={"ad": "x.pdf", "sablon": "yok"}, content=blank_pdf(1),
                   headers={"content-type": "application/pdf"})
        assert r.status_code == 202
        assert wait_done(c, r.json()["id"])["durum"] == "done"


def test_akis_sentetik_pdf(tmp_path):
    with make_client(tmp_path) as c:
        assert "Web" not in c.get("/").text and "edesisOMR" in c.get("/").text
        assert "sablonlar" not in c.get("/api/config").json()
        assert 'id="tpl"' not in c.get("/").text  # sablon secimi yok
        r = upload(c, blank_pdf(2), "Ornek Form.pdf")
        assert r.status_code == 202
        jid = r.json()["id"]
        assert len(jid) >= 32
        j = wait_done(c, jid)
        assert j["durum"] == "done", j
        assert j["ozet"]["sayfa_sayisi"] == 2
        assert j["ozet"]["uyarili_sayfa"] == 2  # bos sayfa: qr/kose uyarilari
        assert len(j["ozet"]["tablo"]) == 2
        assert j["dosyalar"]["txt"] == "Ornek_Form.txt"
        assert j["dosyalar"]["txt_listesi"] == [{"sablon": "", "ad": "Ornek_Form.txt",
                                                 "yol": f"/api/jobs/{jid}/indir/txt"}]
        assert j["ozet"]["okunmayan_sayfa"] == 2
        assert j["ozet"]["mesajlar"][0].startswith("QR okunamadı ve form tanımlı hiçbir şablona uymadı")
        assert "otomatik tanıma da başarısız" in j["ozet"]["mesajlar"][0]
        assert j["otomatik"] == []
        t = c.get(f"/api/jobs/{jid}/indir/txt")
        assert t.status_code == 200
        assert "Ornek_Form.txt" in t.headers["content-disposition"]
        lines = t.content.split(b"\r\n")
        assert len(lines) == 3 and lines[2] == b"" and all(len(x) == 75 for x in lines[:2])
        assert c.get(f"/api/jobs/{jid}/indir/csv").content.startswith(b"\xef\xbb\xbfsayfa")
        assert c.get(f"/api/jobs/{jid}/indir/xlsx").content[:2] == b"PK"
        assert c.get(f"/api/jobs/{jid}/indir/exe").status_code == 404
        assert c.delete(f"/api/jobs/{jid}").status_code == 200
        assert c.get(f"/api/jobs/{jid}").status_code == 404


@pytest.mark.skipif(not SAMPLE.exists(), reason="ornek PDF yok")
def test_txt_cli_ile_ayni(tmp_path):
    data = sample_pdf(2)
    pdf = tmp_path / "ilk2.pdf"
    pdf.write_bytes(data)
    recs = process_pages(str(pdf), [0, 1])
    ref = tmp_path / "ref.txt"
    write_txt(recs, ref, resolve_txt_format(recs))
    with make_client(tmp_path) as c:
        jid = upload(c, data, "ilk2.pdf").json()["id"]
        j = wait_done(c, jid)
        assert j["durum"] == "done"
        assert j["ozet"]["sayfa_sayisi"] == 2
        assert c.get(f"/api/jobs/{jid}/indir/txt").content == ref.read_bytes()


TARAMA = ROOT / "samples" / "tarama_047336.pdf"


def _pages(parts) -> bytes:
    doc = fitz.open()
    for src, i in parts:
        with fitz.open(src) as s:
            doc.insert_pdf(s, from_page=i, to_page=i)
    return doc.tobytes()


@pytest.mark.skipif(not TARAMA.exists(), reason="ornek PDF yok")
def test_tanimsiz_sablon_mesaji(tmp_path):
    import shutil

    tdir = tmp_path / "tpl"
    tdir.mkdir()
    shutil.copy(ROOT / "templates" / f"{TPL_ID}.json", tdir)
    with make_client(tmp_path, templates_dir=tdir, auto=False) as c:
        jid = upload(c, _pages([(TARAMA, 0), (TARAMA, 1)]), "t.pdf").json()["id"]
        j = wait_done(c, jid)
        o = j["ozet"]
        assert o["okunmayan_sayfa"] == 2
        assert o["mesajlar"] == ["Bu formun şablonu tanımlı değil (QR: 55a29978272e). 2 sayfa okunmadı (sayfa 1–2)."]
        assert all(r["okundu"] is False for r in o["tablo"])
        assert not any("kose" in w for u in o["uyarilar"] for w in u["uyarilar"])


@pytest.mark.skipif(not TARAMA.exists(), reason="ornek PDF yok")
def test_otomatik_sablon_bilgi_ve_onizleme(tmp_path, monkeypatch):
    monkeypatch.setenv("EDESISOMR_OCR", "none")
    from edesisomr import ocr

    ocr.backend.cache_clear()
    tdir = tmp_path / "tpl"
    tdir.mkdir()
    pdf = _pages([(TARAMA, 0), (TARAMA, 1), (TARAMA, 2)])
    with make_client(tmp_path, templates_dir=tdir) as c:
        jid = upload(c, pdf, "t.pdf").json()["id"]
        j = wait_done(c, jid)
        assert j["durum"] == "done"
        assert j["ozet"]["okunmayan_sayfa"] == 0
        (a,) = j["otomatik"]
        assert a["id"] == "55a29978272e" and a["blok"] == 3 and a["soru"] == 20
        assert a["dersler"] == [{"ad": "Ders 1", "ilk": 1, "son": 20}]
        r = c.get(a["onizleme"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
        assert c.get(f"/api/jobs/{jid}/onizleme/5").status_code == 404
        assert (tdir / "auto" / "55a29978272e.json").is_file()
        # ikinci yükleme: kayıtlı (onaylanmamış) otomatik şablon kullanılır, bilgi mesajı çıkar
        jid2 = upload(c, pdf, "t2.pdf").json()["id"]
        j2 = wait_done(c, jid2)
        assert j2["otomatik"] == []
        assert any("onaylanmamış şablon" in m for m in j2["ozet"]["mesajlar"])
    ocr.backend.cache_clear()


@pytest.mark.skipif(not (TARAMA.exists() and SAMPLE.exists()), reason="ornek PDF yok")
def test_karisik_sablon_iki_txt(tmp_path):
    with make_client(tmp_path) as c:
        jid = upload(c, _pages([(SAMPLE, 0), (TARAMA, 1)]), "k.pdf").json()["id"]
        j = wait_done(c, jid)
        assert j["durum"] == "done"
        lst = j["dosyalar"]["txt_listesi"]
        assert [t["ad"] for t in lst] == [f"k_{TPL_ID}.txt", "k_55a29978272e.txt"]
        assert j["dosyalar"]["txt"] is None
        assert any("2 farklı form şablonu" in m for m in j["ozet"]["mesajlar"])
        assert len(c.get(lst[0]["yol"]).content) == 77 and len(c.get(lst[1]["yol"]).content) == 44
        assert c.get(f"/api/jobs/{jid}/indir/txt").status_code == 404
        assert c.get(f"/api/jobs/{jid}/indir/txt/..%2Fx").status_code == 404
        assert c.get(f"/api/jobs/{jid}/indir/txt/yok").status_code == 404


def test_pdf_olmayan_reddedilir(tmp_path):
    with make_client(tmp_path) as c:
        assert upload(c, blank_pdf(), "form.txt").status_code == 400  # uzanti
        assert upload(c, b"MZ\x90\x00 bu pdf degil", "form.pdf").status_code == 400  # imza
        assert upload(c, b"", "form.pdf").status_code == 400
        assert c.get("/api/jobs/yok").status_code == 404
        assert not any(p.is_dir() and any(p.iterdir()) for p in tmp_path.glob("edesisomr-web-*/*"))


def test_bozuk_pdf_hata_durumu(tmp_path):
    with make_client(tmp_path) as c:
        r = upload(c, b"%PDF-1.4\nbozuk icerik", "bozuk.pdf")
        assert r.status_code == 202
        j = wait_done(c, r.json()["id"])
        assert j["durum"] == "error" and "hata" in j
        assert c.get(f"/api/jobs/{r.json()['id']}/indir/txt").status_code == 409


def test_boyut_siniri(tmp_path):
    big = blank_pdf(1) + b"0" * (1024 * 1024 + 10)
    with make_client(tmp_path, max_upload_mb=1) as c:
        assert upload(c, big).status_code == 413
        assert upload(c, blank_pdf(1)).status_code == 202


def test_parola(tmp_path):
    with make_client(tmp_path, password="gizli") as c:
        assert c.get("/").status_code == 401
        assert c.get("/api/config").status_code == 401
        assert upload(c, blank_pdf(1)).status_code == 401
        assert c.get("/api/config", auth=("x", "yanlis")).status_code == 401
        assert c.get("/api/config", auth=("x", "gizli")).status_code == 200
        r = upload(c, blank_pdf(1), auth=("x", "gizli"))
        assert r.status_code == 202
        jid = r.json()["id"]
        assert c.get(f"/api/jobs/{jid}").status_code == 401
        assert wait_done(c, jid, auth=("x", "gizli"))["durum"] == "done"


def test_sure_dolunca_silinir(tmp_path):
    with make_client(tmp_path, ttl_minutes=1) as c:
        jid = upload(c, blank_pdf(1)).json()["id"]
        wait_done(c, jid)
        mgr = c.app.state.mgr
        d = mgr.jobs[jid].dir
        assert d.exists()
        mgr.cleanup()
        assert d.exists()  # sure dolmadi
        mgr.jobs[jid].finished -= 61
        mgr.cleanup()
        assert not d.exists()
        assert c.get(f"/api/jobs/{jid}").status_code == 404


def test_bekleyen_is_siniri(tmp_path):
    with make_client(tmp_path, max_pending=0) as c:
        assert upload(c, blank_pdf(1)).status_code == 503
