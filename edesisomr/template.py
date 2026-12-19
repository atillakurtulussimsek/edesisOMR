"""Form şablonu (JSON) veri modeli ve yükleme."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

CORNER_KEYS = ("tl", "tr", "br", "bl")
DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


@dataclass
class Block:
    name: str
    type: str  # "digits" | "choices"
    rows: int
    cols: int
    labels: list[str]
    layout: str  # "col=digit,row=value" | "row=question,col=option"
    size_mm: tuple[float, float]  # köşe kare merkezleri arası (genişlik, yükseklik)
    search_regions: dict[str, tuple[float, float, float, float]]  # normalize sayfa koordinatı
    col_x: list[float]  # köşe merkezlerine göre normalize baloncuk merkezleri
    row_y: list[float]
    bubble_radius_mm: float
    question_start: int | None = None

    def expected_corner(self, key: str) -> tuple[float, float]:
        x0, y0, x1, y1 = self.search_regions[key]
        return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)

    def canonical_size(self, px_per_mm: float) -> tuple[int, int]:
        return (round(self.size_mm[0] * px_per_mm), round(self.size_mm[1] * px_per_mm))


@dataclass
class Template:
    id: str
    name: str
    page_size_mm: tuple[float, float]
    corner_square_mm: float
    canonical_px_per_mm: float
    blocks: list[Block] = field(default_factory=list)
    txt_format: dict | None = None  # opsiyonel sabit genişlikli TXT düzeni
    status: str | None = None  # "auto": otomatik üretildi, kullanıcı onayı bekliyor
    subjects: list[dict] = field(default_factory=list)  # otomatik şablonda ders aralıkları

    def block(self, name: str) -> Block:
        for b in self.blocks:
            if b.name == name:
                return b
        raise KeyError(name)


def template_from_dict(d: dict) -> Template:
    blocks = []
    for b in d["blocks"]:
        g = b["grid"]
        blocks.append(
            Block(
                name=b["name"],
                type=b["type"],
                rows=int(b["rows"]),
                cols=int(b["cols"]),
                labels=list(b["labels"]),
                layout=b["layout"],
                size_mm=tuple(b["size_mm"]),
                search_regions={k: tuple(v) for k, v in b["search_regions"].items()},
                col_x=list(g["col_x"]),
                row_y=list(g["row_y"]),
                bubble_radius_mm=float(g["bubble_radius_mm"]),
                question_start=b.get("question_start"),
            )
        )
        bl = blocks[-1]
        if len(bl.col_x) != bl.cols or len(bl.row_y) != bl.rows:
            raise ValueError(f"{bl.name}: grid boyutu rows/cols ile uyuşmuyor")
    ps = d["page_size"]
    return Template(
        id=d["id"],
        name=d.get("name", d["id"]),
        page_size_mm=(ps["width_mm"], ps["height_mm"]),
        corner_square_mm=float(d.get("corner_square_mm", 4.0)),
        canonical_px_per_mm=float(d.get("canonical_px_per_mm", 6.0)),
        blocks=blocks,
        txt_format=d.get("txt_format"),
        status=d.get("status"),
        subjects=list(d.get("subjects") or []),
    )


def load_template(path: str | Path) -> Template:
    with open(path, encoding="utf-8") as f:
        return template_from_dict(json.load(f))


def safe_id(template_id: str | None) -> bool:
    """QR metni dışarıdan gelir: dosya adı olarak yalnızca güvenli karakterler."""
    return bool(template_id) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", template_id) is not None


def auto_templates_dir(templates_dir: str | Path | None = None) -> Path:
    """Otomatik üretilen şablonların klasörü: EDESISOMR_AUTO_TEMPLATES_DIR veya <templates>/auto."""
    env = os.environ.get("EDESISOMR_AUTO_TEMPLATES_DIR")
    return Path(env) if env else Path(templates_dir or DEFAULT_TEMPLATES_DIR) / "auto"


def template_path(template_id: str, templates_dir: str | Path | None = None) -> Path | None:
    """Şablon dosyası: önce elle yazılmış (<templates>/<id>.json), sonra otomatik."""
    if not safe_id(template_id):
        return None
    for d in (Path(templates_dir or DEFAULT_TEMPLATES_DIR), auto_templates_dir(templates_dir)):
        p = d / f"{template_id}.json"
        if p.is_file():
            return p
    return None


def template_ids(templates_dir: str | Path | None = None) -> list[str]:
    """Tüm şablon kimlikleri (elle + otomatik, tekrarsız)."""
    ids = {p.stem for p in Path(templates_dir or DEFAULT_TEMPLATES_DIR).glob("*.json")}
    ids |= {p.stem for p in auto_templates_dir(templates_dir).glob("*.json")}
    return sorted(i for i in ids if safe_id(i))


def find_template(template_id: str, templates_dir: str | Path | None = None) -> Template | None:
    p = template_path(template_id, templates_dir)
    return load_template(p) if p else None
