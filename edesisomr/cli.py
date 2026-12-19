"""Komut satırı arayüzü: edesisomr read | calibrate | score."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2


def _parse_pages(spec: str | None, n: int) -> list[int]:
    """'1-5,8' -> [0,1,2,3,4,7] (0 tabanlı)."""
    if not spec:
        return list(range(n))
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a) - 1, min(int(b), n)))
        elif part:
            out.append(int(part) - 1)
    return [p for p in out if 0 <= p < n]


def cmd_calibrate(args: argparse.Namespace) -> int:
    from .bubbles import score_block
    from .debug import draw_block_closeup, draw_page, resize_width
    from .qr import read_qr
    from .register import align_page, warp_block
    from .render import page_count, render_page
    from .template import load_template

    tpl = load_template(args.template)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    for p in _parse_pages(args.page, page_count(args.pdf)):
        gray = render_page(args.pdf, p, args.dpi)
        qr = read_qr(gray)
        align = align_page(gray, tpl)
        title = f"sayfa {p + 1} qr={qr} sablon={tpl.id}"
        img = draw_page(gray, tpl, align, title=title)
        f = out / f"calib_p{p + 1:02d}.png"
        cv2.imwrite(str(f), resize_width(img, args.width))
        print(f"{f}  qr={qr}  kose_eslesme={align.inliers}  uyarilar={align.warnings}")
        px_per_mm = tpl.canonical_px_per_mm
        for b in tpl.blocks:
            size = b.canonical_size(px_per_mm)
            canon = warp_block(gray, align.blocks[b.name].corners, size)
            scores = score_block(canon, b, px_per_mm)
            close = draw_block_closeup(canon, b, px_per_mm, scores=scores)
            cf = out / f"calib_p{p + 1:02d}_{b.name}.png"
            cv2.imwrite(str(cf), close)
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    from .pipeline import read_pdf

    formats = [f.strip().lower() for f in args.format.split(",") if f.strip()]
    return read_pdf(
        args.pdf,
        out_dir=args.output,
        formats=formats,
        dpi=args.dpi,
        debug=args.debug,
        debug_all=args.debug_all,
        template_path=args.template,
        workers=args.workers,
        pages=args.pages,
        templates_dir=args.templates_dir,
        auto=not args.no_auto,
    )


def cmd_autodetect(args: argparse.Namespace) -> int:
    """Şablonsuz otomatik blok tespiti: şablon JSON'u + önizleme PNG'si yazar."""
    import json

    from .pipeline import auto_template, draw_auto_preview, print_auto_info
    from .qr import read_qr
    from .render import page_count, render_page

    n = page_count(args.pdf)
    idx = _parse_pages(args.page, n) if args.page else list(range(n))
    qr = read_qr(render_page(args.pdf, idx[0], args.dpi)) if idx else None
    info = auto_template(args.pdf, idx, args.dpi, qr, save=False, sample_pages=args.sample)
    print_auto_info(info)
    tpl = info.get("sablon")
    if tpl is None:
        return 1
    out = Path(args.output) if args.output else Path(f"{tpl['id']}.json")
    if out.suffix.lower() != ".json":
        out = out / f"{tpl['id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(tpl, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"  yazildi: {out}")
    img = draw_auto_preview(args.pdf, info, args.dpi)
    if img is not None:
        png = out.with_suffix(".png")
        cv2.imwrite(str(png), img)
        print(f"  onizleme: {png}")
    return 0 if info["ok"] else 1


def cmd_web(args: argparse.Namespace) -> int:
    try:
        import uvicorn

        from .web.app import Settings, create_app
    except ImportError:
        print("Web arayüzü için: pip install -e .[web]", file=sys.stderr)
        return 1
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = Settings()
    if args.workers:
        settings.workers = args.workers
    if args.templates_dir:
        settings.templates_dir = Path(args.templates_dir)
    if args.host not in ("127.0.0.1", "localhost", "::1") and not settings.password:
        print("UYARI: sunucu dış arayüze açık ve EDESISOMR_WEB_PASSWORD tanımlı değil.", file=sys.stderr)
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="info")
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    print("score komutu henuz uygulanmadi (sonraki asama).", file=sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="edesisomr", description="Optik form okuma (OMR)")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("read", help="PDF formlarını oku")
    r.add_argument("pdf")
    r.add_argument("-o", "--output", default="out")
    r.add_argument("--format", default="csv,json", help="csv,json,xlsx,txt")
    r.add_argument("--dpi", type=int, default=150)
    r.add_argument("--debug", action="store_true", help="uyarılı sayfalar için debug PNG")
    r.add_argument("--debug-all", action="store_true", help="tüm sayfalar için debug PNG")
    r.add_argument("--template", help="şablon JSON'unu tüm sayfalarda zorla (verilmezse otomatik tespit)")
    r.add_argument("--workers", type=int, default=1)
    r.add_argument("--pages", help="ör. 1-5,8 (varsayılan: tümü)")
    r.add_argument("--templates-dir", help="şablon klasörü (varsayılan: templates/; otomatikler <klasör>/auto)")
    r.add_argument("--no-auto", action="store_true", help="şablonu olmayan formda otomatik tespit yapma")
    r.set_defaults(func=cmd_read)

    a = sub.add_parser("autodetect", help="şablonsuz otomatik blok tespiti -> şablon JSON")
    a.add_argument("pdf")
    a.add_argument("--page", help="incelenecek sayfalar, ör. 1 veya 1-3 (varsayılan: ilk 3)")
    a.add_argument("--sample", type=int, default=3, help="en fazla incelenecek sayfa sayısı")
    a.add_argument("-o", "--output", help="çıktı JSON yolu veya klasör (varsayılan: <id>.json)")
    a.add_argument("--dpi", type=int, default=150)
    a.set_defaults(func=cmd_autodetect)

    c = sub.add_parser("calibrate", help="şablon ızgarasını görüntü üstüne çiz")
    c.add_argument("pdf")
    c.add_argument("--page", default="1", help="ör. 1 veya 1-3,10")
    c.add_argument("--template", required=True)
    c.add_argument("-o", "--output", default="out/calibrate")
    c.add_argument("--dpi", type=int, default=150)
    c.add_argument("--width", type=int, default=1400)
    c.set_defaults(func=cmd_calibrate)

    w = sub.add_parser("web", help="web arayüzünü başlat (pip install -e .[web])")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8090)
    w.add_argument("--workers", type=int, help="iş başına okuma süreci sayısı (varsayılan: CPU/2)")
    w.add_argument("--templates-dir", help="şablon klasörü (varsayılan: templates/; otomatikler <klasör>/auto)")
    w.set_defaults(func=cmd_web)

    s = sub.add_parser("score", help="cevap anahtarı ile puanla (sonraki aşama)")
    s.add_argument("--answers", required=True)
    s.add_argument("results")
    s.add_argument("-o", "--output")
    s.set_defaults(func=cmd_score)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
