"""PDF okuma akışı: render -> QR -> şablon -> analiz -> çıktı (I/O katmanı)."""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from functools import lru_cache
from multiprocessing import get_context
from pathlib import Path

import cv2

from .analyze import PageResult, analyze_page
from .debug import draw_block_closeup, draw_page, resize_width
from .qr import read_qr
from .register import align_page, corner_fit, warp_block
from .render import page_count, render_page
from .template import (
    Template,
    auto_templates_dir,
    find_template,
    load_template,
    safe_id,
    template_from_dict,
    template_ids,
    template_path,
)

DEBUG_WIDTH = 1400

# Otomatik tespit: şablonu olmayan form için en fazla bu kadar sayfa incelenir.
AUTO_SAMPLE_PAGES = 3

# QR'sız sayfada şablon (çoğunluk veya köşe eşleşmesi) ancak köşelerinin bu oranı bulunursa
# ve her blokta en az MIN_BLOCK_CORNERS köşe varsa kabul edilir. Aksi halde sayfa okunmaz.
MIN_FIT = 0.9
MIN_BLOCK_CORNERS = 3


@lru_cache(maxsize=64)
def _tpl_at(path: str, mtime: float) -> Template:
    return load_template(path)


def _tpl(template_id: str | None, templates_dir: str | None) -> Template | None:
    """Şablon (elle yazılmış öncelikli, sonra otomatik). Bulunamama önbelleğe alınmaz:
    aynı iş içinde otomatik şablon sonradan oluşabilir."""
    p = template_path(template_id, templates_dir) if template_id else None
    if p is None:
        return None
    return _tpl_at(str(p), p.stat().st_mtime)


def _template_ids(templates_dir: str | None) -> list[str]:
    return template_ids(templates_dir)


def _qr_problem(qr: str | None) -> str:
    return f"qr:tanimsiz({qr})" if qr else "qr:okunamadi"


def no_template_warning(qr: str | None) -> str:
    """Okunmayan sayfa uyarısı. Web arayüzü bu önekle okunmayan sayfaları tanır."""
    return f"sablon bulunamadi (qr: {qr or 'okunamadi'}); sayfa okunmadi"


def _fits(gray, tpl: Template) -> bool:
    return corner_fit(gray, tpl).accepted(MIN_FIT, MIN_BLOCK_CORNERS)


def _best_fit(gray, templates_dir: str | None) -> Template | None:
    """Her şablonun köşe karelerini dener; köşeleri tam (≈) oturanların en iyisini döndürür.

    Tek şablon olsa bile kontrol yapılır: oturmayan şablonla sayfa okunmaz.
    Elle yazılmış şablon, eşit uyumda otomatik şablona tercih edilir.
    """
    best, best_key = None, None
    for tid in _template_ids(templates_dir):
        t = _tpl(tid, templates_dir)
        if t is None:
            continue
        fit = corner_fit(gray, t)
        if not fit.accepted(MIN_FIT, MIN_BLOCK_CORNERS):
            continue
        key = (fit.ratio(), t.status != "auto", -fit.error)
        if best_key is None or key > best_key:
            best, best_key = t, key
    return best


def page_record(page_no: int, file_name: str, qr: str | None, tpl: Template | None,
                res: PageResult | None, warnings: list[str], seconds: float) -> dict:
    """Bir sayfanın tam kaydı (CSV satırı + JSON ayrıntısı için)."""
    rec: dict = {
        "sayfa": page_no,
        "dosya": file_name,
        "qr": qr or "",
        "sablon": tpl.id if tpl else "",
        "tc": "",
        "tc_gecerli": False,
        "ogrenci_no": "",
        "cevaplar": {},
        "uyarilar": list(warnings),
        "sure_sn": round(seconds, 3),
        "okundu": res is not None,
    }
    if tpl is not None and tpl.status:
        rec["sablon_durumu"] = tpl.status
    if res is None:
        return rec
    rec.update(tc=res.tc, tc_gecerli=res.tc_valid, ogrenci_no=res.student_no,
               cevaplar={str(q): v for q, v in sorted(res.answers.items())})
    rec["uyarilar"] = list(warnings) + res.warnings
    rec["dolu_seviyesi"] = round(res.ink, 4)
    rec["blok_dolu_seviyesi"] = {k: round(v, 4) for k, v in res.block_ink.items()}
    blocks = {}
    for name, b in res.blocks.items():
        groups = []
        for i, d in enumerate(b.decisions):
            raw = b.scores[:, i] if b.type == "digits" else b.scores[i]
            norm = b.norm[:, i] if b.type == "digits" else b.norm[i]
            groups.append({
                "deger": b.values[i],
                "durum": d.state,
                "n1": round(d.n1, 3),
                "n2": round(d.n2, 3),
                "skor": [round(float(x), 3) for x in raw],
                "norm": [round(float(x), 3) for x in norm],
            })
        blocks[name] = groups
    rec["bloklar"] = blocks
    if res.alignment is not None:
        rec["koseler"] = {n: {"bulundu": a.found, "yontem": a.method,
                              "xy": [[round(float(x), 1), round(float(y), 1)] for x, y in a.corners]}
                          for n, a in res.alignment.blocks.items()}
    return rec


def _write_debug(gray, tpl: Template, res: PageResult, rec: dict, debug_dir: Path) -> None:
    debug_dir.mkdir(parents=True, exist_ok=True)
    p = rec["sayfa"]
    states = {n: b.states for n, b in res.blocks.items()}
    title = f"sayfa {p}  tc={rec['tc']}{'' if rec['tc_gecerli'] else '(!)'}  no={rec['ogrenci_no']}"
    img = draw_page(gray, tpl, res.alignment, states=states, title=title, show_candidates=False)
    cv2.imwrite(str(debug_dir / f"sayfa_{p:03d}.png"), resize_width(img, DEBUG_WIDTH))
    k = tpl.canonical_px_per_mm
    for b in tpl.blocks:
        canon = warp_block(gray, res.alignment.blocks[b.name].corners, b.canonical_size(k))
        br = res.blocks[b.name]
        close = draw_block_closeup(canon, b, k, scores=br.scores, states=br.states)
        cv2.imwrite(str(debug_dir / f"sayfa_{p:03d}_{b.name}.png"), close)


# ---- otomatik şablon --------------------------------------------------------------


def _ocr_fn():
    from . import ocr

    return ocr.read_line if ocr.backend() else None


def _save_template(tpl: dict, templates_dir: str | None) -> Path:
    d = auto_templates_dir(templates_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{tpl['id']}.json"
    tmp = p.with_suffix(f".json.tmp{os.getpid()}")
    tmp.write_text(json.dumps(tpl, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)  # eşzamanlı işler yarım dosya görmesin
    return p


def auto_template(pdf: str, indices: list[int], dpi: int = 150, qr: str | None = None,
                  templates_dir: str | None = None, save: bool = True,
                  sample_pages: int = AUTO_SAMPLE_PAGES) -> dict:
    """PDF'in birkaç sayfasından otomatik şablon üretir ve (başarılıysa) kaydeder.

    Dönüş (bilgi sözlüğü): ok, id, qr, yol, neden, blok, soru, dersler, guven, uyarilar,
    sayfalar (0 tabanlı incelenen), onizleme_sayfa (0 tabanlı), ocr.
    """
    from . import autodetect, ocr

    t0 = time.perf_counter()
    sample = indices[:sample_pages]
    pages = [render_page(pdf, i, dpi) for i in sample]
    tid = qr if safe_id(qr) else None
    res = autodetect.detect_template(pages, tid, ocr=_ocr_fn(), source=os.path.basename(pdf))
    info = {
        "ok": res.ok, "qr": qr or "", "id": "", "yol": "", "neden": res.reason,
        "blok": 0, "soru": 0, "dersler": [], "guven": round(res.confidence, 3),
        "uyarilar": res.warnings, "sayfalar": sample,
        "onizleme_sayfa": sample[res.detection.page_indices[0]] if res.detection.page_indices else None,
        "ocr": ocr.describe(), "sure_sn": 0.0,
    }
    if res.template is not None:
        t = res.template
        info.update(id=t["id"], blok=len(t["blocks"]), soru=t["question_count"], dersler=t["subjects"])
        if res.ok and save:
            # Elle yazılmış şablon her zaman önceliklidir: aynı kimlikte varsa üzerine yazılmaz.
            if template_path(t["id"], templates_dir) is None or _tpl(t["id"], templates_dir).status == "auto":
                info["yol"] = str(_save_template(t, templates_dir))
        info["sablon"] = t
    info["sure_sn"] = round(time.perf_counter() - t0, 2)
    return info


def auto_failed_warning(info: dict) -> str:
    return f"otomatik tespit basarisiz: {info.get('neden') or 'bilinmeyen'}"


# ---- işçi süreç ----------------------------------------------------------------

_W: dict = {}


def _mp_context():
    """İşçi süreç bağlamı.

    Linux'ta 'forkserver': işçiler temiz bir sunucu süreçten çatallanır. Ana süreç (ör. web
    sunucusu) otomatik tespitte OpenCV/onnxruntime iş parçacıkları başlattıktan sonra düz
    'fork' ile açılan işçiler kilitlenebiliyordu (futex). Windows'ta 'spawn'.
    """
    if sys.platform == "win32":
        return get_context("spawn")
    ctx = get_context("forkserver")
    try:
        ctx.set_forkserver_preload(["edesisomr.pipeline"])
    except (AttributeError, ValueError):
        pass
    return ctx


def _init_worker(pdf: str, dpi: int, forced_path: str | None, debug_dir: str | None,
                 debug_all: bool, templates_dir: str | None = None) -> None:
    cv2.setNumThreads(1)
    _W.update(pdf=pdf, dpi=dpi, debug_dir=Path(debug_dir) if debug_dir else None,
              debug_all=debug_all, templates_dir=templates_dir,
              forced=load_template(forced_path) if forced_path else None)


def _finish(gray, index: int, qr: str | None, tpl: Template | None, warnings: list[str],
            t0: float) -> dict:
    name = os.path.basename(_W["pdf"])
    if tpl is None:
        warnings.append(no_template_warning(qr))
        return page_record(index + 1, name, qr, None, None, warnings, time.perf_counter() - t0)
    res = analyze_page(gray, tpl)
    rec = page_record(index + 1, name, qr, tpl, res, warnings, time.perf_counter() - t0)
    dd = _W["debug_dir"]
    if dd is not None and (_W["debug_all"] or rec["uyarilar"]):
        _write_debug(gray, tpl, res, rec, dd)
    return rec


def _pass1(index: int) -> dict:
    """1. geçiş: QR'dan şablon bulunan sayfa tam işlenir; olmayan 'bekleyen' döner."""
    t0 = time.perf_counter()
    gray = render_page(_W["pdf"], index, _W["dpi"])
    qr = read_qr(gray)
    forced: Template | None = _W["forced"]
    if forced is not None:  # --template: elle zorlama
        warnings = []
        qt = _tpl(qr, _W["templates_dir"]) if qr else None
        if qt is not None and qt.id != forced.id:
            warnings.append(f"qr sablonu ({qt.id}) --template ({forced.id}) ile farkli; --template kullanildi")
        return _finish(gray, index, qr, forced, warnings, t0)
    if qr:
        tpl = _tpl(qr, _W["templates_dir"])
        if tpl is not None:
            return _finish(gray, index, qr, tpl, [], t0)
    # QR yok ya da şablonu tanımsız: 2. geçişe (otomatik tespit / çoğunluk / köşe eşleşmesi)
    return {"_bekle": True, "index": index, "qr": qr}


def _pass2(job: tuple) -> dict:
    """2. geçiş.

    - QR okundu: yalnız o QR'ın şablonu (otomatik üretilmiş olabilir). Başka şablonla
      tahmin YAPILMAZ; yoksa sayfa okunmaz.
    - QR okunamadı: çoğunluk, sonra köşe eşleşmesi (otomatik şablonlar dahil). İki yolda da
      şablonun köşeleri sayfada (neredeyse) tam bulunmalıdır; yoksa sayfa okunmaz.
    """
    index, qr, majority = job[:3]
    extra = list(job[3]) if len(job) > 3 and job[3] else []
    t0 = time.perf_counter()
    gray = render_page(_W["pdf"], index, _W["dpi"])
    td = _W["templates_dir"]
    if qr:
        return _finish(gray, index, qr, _tpl(qr, td), extra, t0)
    warnings: list[str] = list(extra)
    problem = _qr_problem(qr)
    tpl = _tpl(majority, td) if majority else None
    if tpl is not None and _fits(gray, tpl):
        warnings.append(f"{problem}→cogunluk")
    else:
        tpl = _best_fit(gray, td)
        if tpl is not None:
            warnings.append(f"{problem}→kose_eslesme")
    return _finish(gray, index, qr, tpl, warnings, t0)


def process_pages(pdf: str, pages: list[int], dpi: int = 150, template_path: str | None = None,
                  workers: int = 1, debug_dir: str | None = None, debug_all: bool = False,
                  progress=None, templates_dir: str | None = None, auto: bool = True,
                  auto_info: list | None = None) -> list[dict]:
    """Sayfaları işler. progress(biten, toplam) verilirse her sayfadan sonra çağrılır.

    Şablon seçimi sayfa başına: QR -> aynı PDF'in çoğunluk şablonu -> köşe eşleşmesi.
    Şablon yoksa ve auto=True ise otomatik tespit (PDF başına bir kez, en fazla
    AUTO_SAMPLE_PAGES sayfa) ile şablon üretilir, `<templates>/auto/` altına kaydedilir.
    auto_info listesi verilirse üretilen her otomatik şablonun bilgisi eklenir.
    template_path verilirse tüm sayfalarda o şablon kullanılır (elle zorlama, otomatik yok).
    """
    initargs = (pdf, dpi, template_path, debug_dir, debug_all, templates_dir)
    total = len(pages)
    done = 0
    auto = auto and not template_path
    infos = auto_info if auto_info is not None else []

    def tick() -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done, total)

    def run(pool, fn, items):
        if pool is None:
            for it in items:
                yield fn(it)
            return
        chunk = 1 if progress else max(1, len(items) // (workers * 4))
        yield from pool.imap(fn, items, chunksize=chunk)  # sıra korunur

    def go(pool) -> list[dict]:
        first = []
        for rec in run(pool, _pass1, pages):
            first.append(rec)
            if not rec.get("_bekle"):
                tick()
        waiting = [r for r in first if r.get("_bekle")]
        if not waiting:
            return first

        # QR'ı okunan ama şablonu olmayan formlar: QR başına bir kez otomatik tespit.
        notes: dict[str, list[str]] = {}
        if auto:
            by_qr: dict[str, list[int]] = {}
            for r in waiting:
                if r["qr"] and _tpl(r["qr"], templates_dir) is None:
                    by_qr.setdefault(r["qr"], []).append(r["index"])
            for q, idx in by_qr.items():
                info = auto_template(pdf, idx, dpi, q, templates_dir)
                infos.append(info)
                if not info["ok"] or not info["yol"]:
                    notes[q] = [auto_failed_warning(info)] if not info["ok"] else []

        majority = Counter(r["sablon"] for r in first if not r.get("_bekle") and r["sablon"])
        top = sorted(majority.items(), key=lambda kv: (-kv[1], kv[0]))
        top_id = top[0][0] if top else None
        second = {}
        jobs = [(r["index"], r["qr"], top_id, notes.get(r["qr"] or "", [])) for r in waiting]
        if auto and top_id is None and not any(r["qr"] for r in waiting) and not _template_ids(templates_dir):
            jobs_now, jobs_later = [], jobs  # hiç şablon yok: önce otomatik tespit
        else:
            jobs_now, jobs_later = jobs, []
        for job, rec in zip(jobs_now, run(pool, _pass2, jobs_now)):
            second[job[0]] = rec
            if rec["okundu"] or not auto or job[1]:
                tick()
            else:
                jobs_later.append(job)

        # QR'sız ve hiçbir şablona uymayan sayfalar: yerleşim parmak iziyle otomatik tespit.
        if jobs_later:
            info = auto_template(pdf, [j[0] for j in jobs_later], dpi, None, templates_dir)
            infos.append(info)
            note = [] if info["ok"] else [auto_failed_warning(info)]
            jobs2 = [(j[0], j[1], info["id"] if info["ok"] else None, note) for j in jobs_later]
            for job, rec in zip(jobs2, run(pool, _pass2, jobs2)):
                if info["ok"] and rec["okundu"] and rec["sablon"] == info["id"]:
                    rec["uyarilar"] = [w.replace("→cogunluk", "→otomatik") for w in rec["uyarilar"]]
                second[job[0]] = rec
                tick()
        return [second[r["index"]] if r.get("_bekle") else r for r in first]

    if workers <= 1:
        _init_worker(*initargs)
        return go(None)
    ctx = _mp_context()
    with ctx.Pool(workers, initializer=_init_worker, initargs=initargs) as pool:
        return go(pool)


def _txt_format_of(tpl: Template | None) -> dict:
    from .export import default_txt_format

    return (tpl.txt_format if tpl and tpl.txt_format else None) or default_txt_format(tpl)


def txt_groups(records: list[dict], template_path: str | None = None,
               templates_dir: str | None = None) -> list[dict]:
    """TXT dosya grupları: [{"sablon": id, "kayitlar": [...], "format": {...}}].

    - En fazla bir şablon kullanıldıysa tek grup: tüm sayfalar, o şablonun düzeni
      (okunmayan sayfa boş satır olur; önceki davranış). Dosya: <ad>.txt
    - Birden fazla şablon varsa şablon başına bir grup, yalnız o şablonun sayfaları
      (her şablonun satır uzunluğu farklı olabilir). Okunmayan sayfalar TXT'ye girmez;
      CSV/XLSX/JSON'da uyarıyla yer alır. Dosya: <ad>_<sablon>.txt
    """
    forced = load_template(template_path) if template_path else None
    tpls: dict[str, Template | None] = {}
    for r in records:
        sid = r["sablon"]
        if sid and sid not in tpls:
            tpls[sid] = forced if forced and forced.id == sid else find_template(sid, templates_dir)
    if len(tpls) <= 1:
        tpl = next(iter(tpls.values()), None) or forced
        return [{"sablon": tpl.id if tpl else "", "kayitlar": list(records), "format": _txt_format_of(tpl)}]
    return [{"sablon": sid, "kayitlar": [r for r in records if r["sablon"] == sid],
             "format": _txt_format_of(t)} for sid, t in tpls.items()]


def resolve_txt_format(records: list[dict], template_path: str | None = None,
                       templates_dir: str | None = None) -> dict:
    """Tek TXT düzeni (ilk şablonlu sayfanın şablonu). Karışık PDF için txt_groups kullanın."""
    return txt_groups(records, template_path, templates_dir)[0]["format"]


def draw_auto_preview(pdf: str, info: dict, dpi: int = 150, width: int = DEBUG_WIDTH):
    """Otomatik şablonun ızgarasını incelenen ilk sayfa üstüne çizer (BGR görüntü) veya None."""
    tpl_d = info.get("sablon")
    page = info.get("onizleme_sayfa")
    if not tpl_d or page is None:
        return None
    tpl = template_from_dict(tpl_d)
    gray = render_page(pdf, page, dpi)
    align = align_page(gray, tpl)
    subj = ", ".join(f"{s['ad']} {s['ilk']}-{s['son']}" for s in info.get("dersler", []))
    title = f"otomatik: {len(tpl.blocks)} blok, {info.get('soru', 0)} soru  {subj}"
    img = draw_page(gray, tpl, align, title=title, show_candidates=False)
    return resize_width(img, width)


def print_auto_info(info: dict) -> None:
    if info["ok"]:
        subj = ", ".join(f"{s['ad']} {s['ilk']}-{s['son']}" for s in info["dersler"]) or "-"
        print(f"Yeni form tanindi: {info['blok']} blok, {info['soru']} soru (dersler: {subj}); "
              f"guven {info['guven']:.2f}; OCR: {info['ocr']}; {info['sure_sn']} sn")
        if info["yol"]:
            print(f"  sablon: {info['yol']}  (status: auto; lutfen izgarayi kontrol edin)")
    else:
        print(f"Otomatik tespit basarisiz (qr: {info['qr'] or 'yok'}): {info['neden']}")
    for w in info["uyarilar"]:
        print(f"  uyari: {w}")


def read_pdf(pdf: str, out_dir: str = "out", formats: list[str] | None = None, dpi: int = 150,
             debug: bool = False, debug_all: bool = False, template_path: str | None = None,
             workers: int = 1, pages: str | None = None, templates_dir: str | None = None,
             auto: bool = True) -> int:
    from .cli import _parse_pages
    from .export import write_outputs

    formats = formats or ["csv", "json"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    idx = _parse_pages(pages, page_count(pdf))
    t0 = time.perf_counter()
    dbg = str(out / "debug") if (debug or debug_all) else None
    infos: list[dict] = []
    records = process_pages(pdf, idx, dpi, template_path, workers, dbg, debug_all,
                            templates_dir=templates_dir, auto=auto, auto_info=infos)
    elapsed = time.perf_counter() - t0
    for info in infos:
        print_auto_info(info)
        img = draw_auto_preview(pdf, info, dpi)
        if img is not None:
            f = out / f"otomatik_{info['id']}.png"
            cv2.imwrite(str(f), img)
            print(f"  onizleme: {f}")
    groups = txt_groups(records, template_path, templates_dir) if "txt" in formats else None
    written = write_outputs(records, out, formats, stem="sonuc", txt_groups=groups)
    n_warn = sum(1 for r in records if r["uyarilar"])
    print(f"{len(records)} sayfa {elapsed:.2f} sn ({workers} isci); uyarili sayfa: {n_warn}")
    for f in written:
        print(f"  {f}")
    return 0
