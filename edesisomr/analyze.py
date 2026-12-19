"""Tek sayfa analizi: gri görüntü + şablon -> sonuç. Saf algoritma (I/O yok)."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .bubbles import (
    EMPTY,
    FILLED,
    MULTI,
    SUSPECT,
    DecisionParams,
    GroupDecision,
    calibrate_page,
    cell_states,
    decide_block,
    group_value,
    score_block,
)
from .register import PageAlignment, align_page, warp_block
from .template import Template
from .validate import tc_kimlik_gecerli


@dataclass
class BlockResult:
    name: str
    type: str
    scores: np.ndarray  # ham koyuluk (rows, cols)
    norm: np.ndarray  # normalize koyuluk (rows, cols)
    decisions: list[GroupDecision]
    values: list[str]  # grup başına değer
    states: list[list[str]]  # hücre başına durum (çizim)


@dataclass
class PageResult:
    tc: str = ""
    tc_valid: bool = False
    student_no: str = ""
    answers: dict[int, str] = field(default_factory=dict)  # soru no -> değer
    warnings: list[str] = field(default_factory=list)
    ink: float = 0.0
    block_ink: dict[str, float] = field(default_factory=dict)
    blocks: dict[str, BlockResult] = field(default_factory=dict)
    alignment: PageAlignment | None = None


def _digits_string(values: list[str], strip: bool) -> str:
    """digits değerleri -> metin. Boş hane ' ' gelir."""
    s = "".join(values)
    if not s.strip(" "):
        return ""  # tamamen boş
    if strip:
        s = s.strip(" ")
    return s.replace(" ", "?")


def analyze_page(
    gray: np.ndarray, tpl: Template, params: DecisionParams | None = None
) -> PageResult:
    params = params or DecisionParams()
    res = PageResult()
    align = align_page(gray, tpl)
    res.alignment = align
    res.warnings.extend(align.warnings)

    k = tpl.canonical_px_per_mm
    raw: dict[str, tuple[str, list[str], np.ndarray]] = {}
    for b in tpl.blocks:
        canon = warp_block(gray, align.blocks[b.name].corners, b.canonical_size(k))
        raw[b.name] = (b.type, b.labels, score_block(canon, b, k))

    cal = calibrate_page(raw, params)
    res.ink = cal.ink
    res.block_ink = dict(cal.block_ink)
    for b in tpl.blocks:
        scores = raw[b.name][2]
        decisions, norm = decide_block(
            b.type, scores, cal.baselines[b.name], cal.block_ink.get(b.name, cal.ink), params
        )
        values = [group_value(d, b.labels, b.type) for d in decisions]
        res.blocks[b.name] = BlockResult(
            b.name, b.type, scores, norm, decisions, values,
            cell_states(b.type, (b.rows, b.cols), decisions),
        )
        if b.type == "choices":
            for i, (v, d) in enumerate(zip(values, decisions)):
                q = (b.question_start or 1) + i
                res.answers[q] = v
                if d.state in (MULTI, SUSPECT):
                    res.warnings.append(f"s{q}:{d.state}")
        else:
            for i, d in enumerate(decisions):
                if d.state in (MULTI, SUSPECT):
                    res.warnings.append(f"{b.name}[{i + 1}]:{d.state}")

    if "tc" in res.blocks:
        tb = res.blocks["tc"]
        res.tc = _digits_string(tb.values, strip=False)
        res.tc_valid = tc_kimlik_gecerli(res.tc)
        if not res.tc_valid:
            if all(d.state == EMPTY for d in tb.decisions):
                res.warnings.append("tc:bos")
            else:
                res.warnings.append("tc:gecersiz")
    if "ogrenci_no" in res.blocks:
        ob = res.blocks["ogrenci_no"]
        res.student_no = _digits_string(ob.values, strip=True)
        if not res.student_no:
            res.warnings.append("ogrenci_no:bos")
    return res


__all__ = ["analyze_page", "PageResult", "BlockResult", "FILLED", "EMPTY", "MULTI", "SUSPECT"]
