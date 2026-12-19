"""Sonuç kayıtlarını CSV / JSON / XLSX olarak yazma."""

from __future__ import annotations

import csv
import json
import warnings
from pathlib import Path

CHOICE_FLAGS = {"*": "coklu", "?": "supheli"}


def question_numbers(records: list[dict]) -> list[int]:
    qs: set[int] = set()
    for r in records:
        qs.update(int(q) for q in r.get("cevaplar", {}))
    return sorted(qs)


def table_rows(records: list[dict]) -> tuple[list[str], list[list]]:
    """Sayfa başına tek satırlık tablo: sayfa, dosya, qr, tc, tc_gecerli, ogrenci_no, s1..sN, uyarilar."""
    qs = question_numbers(records)
    header = ["sayfa", "dosya", "qr", "tc", "tc_gecerli", "ogrenci_no"] + [f"s{q}" for q in qs] + ["uyarilar"]
    rows = []
    for r in records:
        ans = r.get("cevaplar", {})
        rows.append(
            [r["sayfa"], r["dosya"], r["qr"], r["tc"], "evet" if r["tc_gecerli"] else "hayir", r["ogrenci_no"]]
            + [ans.get(str(q), "") for q in qs]
            + ["; ".join(r["uyarilar"])]
        )
    return header, rows


def write_csv(records: list[dict], path: Path) -> Path:
    header, rows = table_rows(records)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def write_json(records: list[dict], path: Path) -> Path:
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"sayfalar": records}, f, ensure_ascii=False, indent=1)
    return path


def write_xlsx(records: list[dict], path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill

    fills = {
        "?": PatternFill("solid", fgColor="FFD966"),  # şüpheli: sarı
        "*": PatternFill("solid", fgColor="F4B6C2"),  # çoklu: pembe
        "bad": PatternFill("solid", fgColor="F8CBAD"),  # geçersiz TC / uyarı
    }
    header, rows = table_rows(records)
    wb = Workbook()
    ws = wb.active
    ws.title = "sonuc"
    ws.append(header)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "G2"
    col = {h: i + 1 for i, h in enumerate(header)}
    for ri, row in enumerate(rows, start=2):
        for h, v in zip(header, row):
            c = ws.cell(row=ri, column=col[h])
            if h in ("tc", "ogrenci_no"):
                c.number_format = "@"
                if "?" in str(v) or "*" in str(v):
                    c.fill = fills["?"]
            elif h.startswith("s") and h[1:].isdigit() and v in fills:
                c.fill = fills[v]
            elif h == "tc_gecerli" and v != "evet":
                c.fill = fills["bad"]
    wb.save(path)
    return path


DEFAULT_TXT_FORMAT = {
    "encoding": "ascii",
    "line_ending": "\r\n",
    "blank": " ",
    "multiple": "*",
    "doubtful": "?",
    "fields": [
        {"field": "ogrenci_no", "width": 11},
        {"field": "tc", "width": 11},
        {"field": "cevaplar", "first": 1, "last": 53},
    ],
}

_LINE_ENDINGS = {"\r\n": "\r\n", "\n": "\n", "crlf": "\r\n", "lf": "\n"}


def default_txt_format(tpl=None) -> dict:
    """Varsayılan TXT düzeni.

    Şablon varsa: hane alanlarının genişliği şablondaki sütun sayısı, cevap aralığı
    şablondaki choices bloklarının ilk..son sorusudur (soru sayısına göre genel).
    """
    fmt = json.loads(json.dumps(DEFAULT_TXT_FORMAT))
    if tpl is not None:
        qs = []
        for b in tpl.blocks:
            if b.type == "choices":
                start = b.question_start or 1
                qs.extend(range(start, start + b.rows))
            for f in fmt["fields"]:
                if f["field"] == b.name:
                    f["width"] = b.cols
        if qs:
            for f in fmt["fields"]:
                if f["field"] == "cevaplar":
                    f["first"], f["last"] = min(qs), max(qs)
    return fmt


def _fit(text: str, width: int, pad: str, align: str, what: str, page) -> str:
    if len(text) > width:
        warnings.warn(f"txt: sayfa {page}: {what} değeri {len(text)} karakter, genişlik {width}; kesildi", stacklevel=3)
        return text[:width]
    return text.rjust(width, pad) if align == "right" else text.ljust(width, pad)


def txt_line(rec: dict, fmt: dict) -> str:
    blank = fmt.get("blank", " ")
    mark = {"": blank, "*": fmt.get("multiple", "*"), "?": fmt.get("doubtful", "?")}
    page = rec.get("sayfa")
    parts = []
    for f in fmt["fields"]:
        kind = f["field"]
        pad = f.get("pad", blank)
        if kind == "cevaplar":
            w = int(f.get("width", 1))
            ans = rec.get("cevaplar", {})
            for q in range(int(f["first"]), int(f["last"]) + 1):
                v = ans.get(str(q), "")
                parts.append(_fit(mark.get(v, v), w, pad, f.get("align", "left"), f"s{q}", page))
        elif kind == "sabit":
            text = str(f["text"])
            parts.append(_fit(text, int(f.get("width", len(text))), pad, f.get("align", "left"), "sabit", page))
        elif kind == "sayfa":
            parts.append(_fit(str(page), int(f["width"]), f.get("pad", "0"), f.get("align", "right"), "sayfa", page))
        else:
            groups = rec.get("bloklar", {}).get(kind)
            if groups:  # hane konumları korunur (boş haneler gerçek yerinde kalır)
                val = "".join(mark.get(g["deger"].strip(), g["deger"]) for g in groups)
            else:
                val = str(rec.get(kind, ""))
            parts.append(_fit(val, int(f["width"]), pad, f.get("align", "left"), kind, page))
    return "".join(parts)


def txt_line_width(fmt: dict) -> int:
    n = 0
    for f in fmt["fields"]:
        if f["field"] == "cevaplar":
            n += (int(f["last"]) - int(f["first"]) + 1) * int(f.get("width", 1))
        elif f["field"] == "sabit":
            n += int(f.get("width", len(str(f["text"]))))
        else:
            n += int(f["width"])
    return n


def write_txt(records: list[dict], path: Path, fmt: dict | None = None) -> Path:
    """Sabit genişlikli TXT: sayfa başına bir satır, ayraç/başlık yok, sondaki boşluklar korunur."""
    fmt = fmt or default_txt_format()
    eol = _LINE_ENDINGS.get(fmt.get("line_ending", "\r\n"))
    if eol is None:
        raise ValueError(f"txt_format.line_ending geçersiz: {fmt['line_ending']!r}")
    width = txt_line_width(fmt)
    lines = [txt_line(r, fmt) for r in records]
    for i, ln in enumerate(lines):
        assert len(ln) == width, f"satır {i + 1}: uzunluk {len(ln)} != {width}"
    data = "".join(ln + eol for ln in lines).encode(fmt.get("encoding", "ascii"), errors="replace")
    with open(path, "wb") as f:
        f.write(data)
    return path


def txt_file_name(stem: str, sablon: str, n_groups: int) -> str:
    """Tek şablonda <stem>.txt; karışık şablonlu PDF'te şablon başına <stem>_<sablon>.txt."""
    return f"{stem}.txt" if n_groups <= 1 else f"{stem}_{sablon}.txt"


def write_outputs(records: list[dict], out_dir: Path, formats: list[str], stem: str = "sonuc",
                  txt_format: dict | None = None, txt_groups: list[dict] | None = None) -> list[Path]:
    """txt_groups (pipeline.txt_groups) verilirse TXT grup başına yazılır; yoksa tek dosya, txt_format."""
    out = []
    for fmt in formats:
        p = Path(out_dir) / f"{stem}.{fmt}"
        if fmt == "csv":
            out.append(write_csv(records, p))
        elif fmt == "json":
            out.append(write_json(records, p))
        elif fmt == "txt" and txt_groups:
            for g in txt_groups:
                gp = Path(out_dir) / txt_file_name(stem, g["sablon"], len(txt_groups))
                out.append(write_txt(g["kayitlar"], gp, g["format"]))
        elif fmt == "txt":
            out.append(write_txt(records, p, txt_format))
        elif fmt == "xlsx":
            out.append(write_xlsx(records, p))
        else:
            raise ValueError(f"bilinmeyen format: {fmt}")
    return out
