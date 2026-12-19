"""Form şablonu (JSON) veri modeli ve yükleme."""

from __future__ import annotations

import json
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
    )


def load_template(path: str | Path) -> Template:
    with open(path, encoding="utf-8") as f:
        return template_from_dict(json.load(f))


def find_template(template_id: str, templates_dir: str | Path | None = None) -> Template | None:
    # QR metni dışarıdan gelir: yalnızca güvenli karakterlere izin ver.
    if not template_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", template_id):
        return None
    p = Path(templates_dir or DEFAULT_TEMPLATES_DIR) / f"{template_id}.json"
    if p.is_file():
        return load_template(p)
    return None
