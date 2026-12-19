"""PDF okuma akışı: render -> QR -> şablon -> analiz -> çıktı (I/O katmanı)."""

from __future__ import annotations

import os
import sys
import time
from multiprocessing import get_context
from collections import Counter
from functools import lru_cache
from pathlib import Path

import cv2

from .analyze import PageResult, analyze_page
from .debug import draw_block_closeup, draw_page, resize_width
from .qr import read_qr
from .register import template_fit, warp_block
from .render import page_count, render_page
from .template import DEFAULT_TEMPLATES_DIR, Template, find_template, load_template

DEBUG_WIDTH = 1400


MIN_FIT = 0.5  # köşe eşleşmesiyle şablon seçmek için bulunan/toplam köşe alt sınırı


@lru_cache(maxsize=32)
def _tpl(template_id: str, templates_dir: str | None) -> Template | None:
    return find_template(template_id, templates_dir)


def _template_ids(templates_dir: str | None) -> list[str]:
    d = Path(templates_dir or DEFAULT_TEMPLATES_DIR)
    return sorted(p.stem for p in d.glob("*.json"))


def _qr_problem(qr: str | None) -> str:
    return f"qr:tanimsiz({qr})" if qr else "qr:okunamadi"


def _best_fit(gray, templates_dir: str | None) -> Template | None:
    """Her şablon için köşe karelerini dener; en iyi oturanı döndürür (yoksa None)."""
    best, best_key = None, None
    ids = _template_ids(templates_dir)
    for tid in ids:
        t = _tpl(tid, templates_dir)
        if t is None:
            continue
        found, total, err = template_fit(gray, t)
        if len(ids) > 1 and (total == 0 or found < MIN_FIT * total):
            continue
        key = (found, -err)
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
    }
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


# ---- işçi süreç ----------------------------------------------------------------

_W: dict = {}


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
        warnings.append("sablon bulunamadi; sayfa okunmadi")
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
    tpl = _tpl(qr, _W["templates_dir"]) if qr else None
    if tpl is None:
        return {"_bekle": True, "index": index, "qr": qr}
    return _finish(gray, index, qr, tpl, [], t0)


def _pass2(job: tuple[int, str | None, str | None]) -> dict:
    """2. geçiş: QR'dan şablon çıkmayan sayfa; çoğunluk, sonra köşe eşleşmesi."""
    index, qr, majority = job
    t0 = time.perf_counter()
    gray = render_page(_W["pdf"], index, _W["dpi"])
    warnings: list[str] = []
    problem = _qr_problem(qr)
    tpl = _tpl(majority, _W["templates_dir"]) if majority else None
    if tpl is not None:
        warnings.append(f"{problem}→cogunluk")
    else:
        tpl = _best_fit(gray, _W["templates_dir"])
        if tpl is not None:
            warnings.append(f"{problem}→kose_eslesme")
    return _finish(gray, index, qr, tpl, warnings, t0)


def process_pages(pdf: str, pages: list[int], dpi: int = 150, template_path: str | None = None,
                  workers: int = 1, debug_dir: str | None = None, debug_all: bool = False,
                  progress=None, templates_dir: str | None = None) -> list[dict]:
    """Sayfaları işler. progress(biten, toplam) verilirse her sayfadan sonra çağrılır.

    Şablon seçimi sayfa başına: QR -> aynı PDF'in çoğunluk şablonu -> köşe eşleşmesi.
    template_path verilirse tüm sayfalarda o şablon kullanılır (elle zorlama).
    """
    initargs = (pdf, dpi, template_path, debug_dir, debug_all, templates_dir)
    total = len(pages)
    done = 0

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
        majority = Counter(r["sablon"] for r in first if not r.get("_bekle") and r["sablon"])
        top = sorted(majority.items(), key=lambda kv: (-kv[1], kv[0]))
        top_id = top[0][0] if top else None
        second = {}
        jobs = [(r["index"], r["qr"], top_id) for r in waiting]
        for job, rec in zip(jobs, run(pool, _pass2, jobs)):
            second[job[0]] = rec
            tick()
        return [second[r["index"]] if r.get("_bekle") else r for r in first]

    if workers <= 1:
        _init_worker(*initargs)
        return go(None)
    ctx = get_context("spawn" if sys.platform == "win32" else "fork")
    with ctx.Pool(workers, initializer=_init_worker, initargs=initargs) as pool:
        return go(pool)


def resolve_txt_format(records: list[dict], template_path: str | None = None,
                       templates_dir: str | None = None) -> dict:
    """TXT düzeni: ilk şablonlu sayfanın şablonundaki txt_format, yoksa varsayılan."""
    from .export import default_txt_format

    tpl = None
    for r in records:  # ilk şablonlu sayfanın şablonu TXT düzenini belirler
        tpl = find_template(r["sablon"], templates_dir) if r["sablon"] else None
        if tpl is not None:
            break
    if tpl is None and template_path:
        tpl = load_template(template_path)
    return (tpl.txt_format if tpl and tpl.txt_format else None) or default_txt_format(tpl)


def read_pdf(pdf: str, out_dir: str = "out", formats: list[str] | None = None, dpi: int = 150,
             debug: bool = False, debug_all: bool = False, template_path: str | None = None,
             workers: int = 1, pages: str | None = None) -> int:
    from .cli import _parse_pages
    from .export import write_outputs

    formats = formats or ["csv", "json"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    idx = _parse_pages(pages, page_count(pdf))
    t0 = time.perf_counter()
    dbg = str(out / "debug") if (debug or debug_all) else None
    records = process_pages(pdf, idx, dpi, template_path, workers, dbg, debug_all)
    elapsed = time.perf_counter() - t0
    txt_format = resolve_txt_format(records, template_path) if "txt" in formats else None
    written = write_outputs(records, out, formats, stem="sonuc", txt_format=txt_format)
    n_warn = sum(1 for r in records if r["uyarilar"])
    print(f"{len(records)} sayfa {elapsed:.2f} sn ({workers} isci); uyarili sayfa: {n_warn}")
    for f in written:
        print(f"  {f}")
    return 0
