"""Karar mantığı testleri (sentetik skorlarla)."""

import numpy as np
import pytest

from edesisomr.bubbles import (
    EMPTY,
    FILLED,
    MULTI,
    SUSPECT,
    DecisionParams,
    calibrate_page,
    decide_block,
    decide_group,
    group_value,
)

P = DecisionParams()


@pytest.mark.parametrize(
    "n, state, index",
    [
        ([0.02, 1.0, 0.05, 0.0, 0.01], FILLED, 1),  # net tek işaret
        ([0.02, 0.05, 0.0, 0.03, 0.01], EMPTY, None),  # boş
        ([0.02, 0.29, 0.0, 0.03, 0.01], EMPTY, None),  # çok silik: boş
        ([0.02, 0.40, 0.0, 0.03, 0.01], SUSPECT, 1),  # silik tek işaret
        ([0.95, 1.0, 0.05, 0.0, 0.01], MULTI, 1),  # iki net işaret
        ([0.02, 0.80, 0.45, 0.0, 0.01], SUSPECT, 1),  # silinmiş ikinci işaret, fark az
        ([0.02, 1.0, 0.40, 0.0, 0.01], FILLED, 1),  # silinmiş iz ama fark yeterli
        ([0.02, 0.60, 0.16, 0.0, 0.01], SUSPECT, 1),  # açık işaret, fark yetersiz
        ([0.02, 1.0, 0.60, 0.0, 0.01], SUSPECT, 1),  # ikinci işaret belirgin ama çok daha açık
        ([1.40, 0.60, 0.0, 0.0, 0.0], SUSPECT, 0),  # ikinci işaret dolu eşiğinde ama çok daha açık
    ],
)
def test_decide_group(n, state, index):
    d = decide_group(np.array(n, np.float32), P)
    assert d.state == state
    if index is not None:
        assert d.index == index


def test_multi_marked_lists_all():
    d = decide_group(np.array([1.0, 0.9, 0.95, 0.0, 0.0]), P)
    assert d.state == MULTI
    assert sorted(d.marked) == [0, 1, 2]


def test_group_values():
    labels = list("ABCDE")
    f = decide_group(np.array([0.0, 0.0, 1.0, 0.0, 0.0]))
    assert group_value(f, labels, "choices") == "C"
    e = decide_group(np.zeros(5))
    assert group_value(e, labels, "choices") == ""
    assert group_value(e, [str(i) for i in range(10)] , "digits") == " "
    m = decide_group(np.array([1.0, 1.0, 0.0, 0.0, 0.0]))
    assert group_value(m, labels, "choices") == "*"
    s = decide_group(np.array([0.45, 0.0, 0.0, 0.0, 0.0]))
    assert group_value(s, labels, "choices") == "?"


def _synthetic_page(ink: float, base: float = 0.08, stripe: float = 0.05, seed: int = 0):
    """Sentetik ham skorlar: choices bloğu (20x5) + digits bloğu (10x6, şeritli)."""
    rng = np.random.default_rng(seed)
    ch = base + rng.normal(0, 0.01, (20, 5))
    answers = rng.integers(0, 5, 20)
    ch[np.arange(20), answers] += ink
    dg = base + rng.normal(0, 0.01, (10, 6))
    dg[:, ::2] += stripe  # gri şerit sütunları
    digits = rng.integers(0, 10, 6)
    dg[digits, np.arange(6)] += ink
    blocks = {
        "fen": ("choices", list("ABCDE"), ch.astype(np.float32)),
        "no": ("digits", [str(i) for i in range(10)], dg.astype(np.float32)),
    }
    return blocks, answers, digits


@pytest.mark.parametrize("ink", [0.20, 0.30, 0.45, 0.60])
def test_adaptive_threshold_reads_light_and_dark_pages(ink):
    """Sabit eşik yok: açık ve koyu kalemli sayfalar aynı şekilde okunur."""
    blocks, answers, digits = _synthetic_page(ink)
    cal = calibrate_page(blocks, P)
    assert cal.ink == pytest.approx(ink, rel=0.15)
    t, _, s = blocks["fen"]
    ds, _ = decide_block(t, s, cal.baselines["fen"], cal.block_ink["fen"], P)
    assert [d.state for d in ds] == [FILLED] * 20
    assert [d.index for d in ds] == list(answers)
    t, _, s = blocks["no"]
    ds, _ = decide_block(t, s, cal.baselines["no"], cal.block_ink["no"], P)
    assert [d.state for d in ds] == [FILLED] * 6
    assert [d.index for d in ds] == list(digits)


def test_stripe_columns_do_not_create_marks():
    """Gri şeritli (koyu zeminli) sütunlar boş taban ile dengelenir."""
    blocks, _, _ = _synthetic_page(0.4, stripe=0.10)
    _, labels, dg = blocks["no"]
    dg[:, 0] = 0.08 + 0.10  # ilk sütun tamamen boş ama şeritli
    cal = calibrate_page(blocks, P)
    ds, _ = decide_block("digits", dg, cal.baselines["no"], cal.block_ink["no"], P)
    assert ds[0].state == EMPTY


def test_erased_mark_is_suspect():
    blocks, answers, _ = _synthetic_page(0.45)
    _, _, ch = blocks["fen"]
    other = (answers[3] + 2) % 5
    ch[3, other] += 0.45 * 0.6  # iyi silinmemiş ikinci işaret (n~0.6)
    cal = calibrate_page(blocks, P)
    ds, _ = decide_block("choices", ch, cal.baselines["fen"], cal.block_ink["fen"], P)
    assert ds[3].state == SUSPECT
    assert ds[3].index == answers[3]


def test_blank_page_uses_default_ink():
    blocks, _, _ = _synthetic_page(0.0)
    cal = calibrate_page(blocks, P)
    assert cal.ink == pytest.approx(P.default_ink)
    _, _, ch = blocks["fen"]
    ds, _ = decide_block("choices", ch, cal.baselines["fen"], cal.ink, P)
    assert all(d.state == EMPTY for d in ds)
