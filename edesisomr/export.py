"""Sonuç kayıtlarını CSV / JSON / XLSX olarak yazma."""

from __future__ import annotations

import csv
import json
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


def write_outputs(records: list[dict], out_dir: Path, formats: list[str], stem: str = "sonuc") -> list[Path]:
    out = []
    for fmt in formats:
        p = Path(out_dir) / f"{stem}.{fmt}"
        if fmt == "csv":
            out.append(write_csv(records, p))
        elif fmt == "json":
            out.append(write_json(records, p))
        elif fmt == "xlsx":
            out.append(write_xlsx(records, p))
        else:
            raise ValueError(f"bilinmeyen format: {fmt}")
    return out
