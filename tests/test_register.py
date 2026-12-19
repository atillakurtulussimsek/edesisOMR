"""Köşe kare tespiti ve uçtan uca sentetik okuma testleri."""

import numpy as np
import pytest

from conftest import synth_page
from edesisomr.analyze import analyze_page
from edesisomr.register import align_page, find_square_candidates


@pytest.mark.parametrize("angle, shift", [(0.0, (0, 0)), (0.8, (12, -9)), (-1.2, (-15, 14))])
def test_corners_found(tpl, angle, shift):
    img, truth = synth_page(tpl, angle=angle, shift=shift)
    a = align_page(img, tpl)
    assert a.warnings == []
    for name, ba in a.blocks.items():
        assert all(ba.found), name
        err = np.hypot(*(ba.corners - truth[name]).T).max()
        assert err < 1.5, (name, err)


def test_filled_bubbles_are_not_squares(tpl):
    marks = {"fen_1": [(i, i % 5) for i in range(46)]}
    img, _ = synth_page(tpl, marks=marks)
    sq = find_square_candidates(img, img.shape[1] / 210.0)
    assert len(sq) == 16


def test_missing_corner_falls_back_to_global(tpl):
    img, truth = synth_page(tpl, angle=0.5, shift=(6, 4), drop=[("fen_2", "br")])
    a = align_page(img, tpl)
    ba = a.blocks["fen_2"]
    assert ba.found == [True, True, False, True]
    assert ba.method == "global"
    assert any("fen_2" in w for w in a.warnings)
    # Öngörülen konum gerçeğe yakın olmalı (sayfa geneli benzerlik dönüşümü)
    assert np.hypot(*(ba.corners[2] - truth["fen_2"][2])) < 4.0


def test_end_to_end_synthetic(tpl):
    tc = "10000000146"
    no = "00000000744"
    answers = "CBAECADDCBBDAEDBEAECBAEEDCAECBEDECBCDDCDCEDCABDDEEEEC"
    marks = {
        "tc": [(int(d), j) for j, d in enumerate(tc)],
        "ogrenci_no": [(int(d), j) for j, d in enumerate(no)],
        "fen_1": [(i, "ABCDE".index(c)) for i, c in enumerate(answers[:46])],
        "fen_2": [(i, "ABCDE".index(c)) for i, c in enumerate(answers[46:])],
    }
    # soru 5'i boş bırak, soru 7'yi çoklu yap
    marks["fen_1"] = [m for m in marks["fen_1"] if m[0] != 4] + [(6, 0)]
    img, _ = synth_page(tpl, marks=marks, angle=0.6, shift=(8, -5))
    res = analyze_page(img, tpl)
    assert res.tc == tc and res.tc_valid
    assert res.student_no == no
    got = "".join(res.answers[q] or "-" for q in range(1, 54))
    exp = answers[:4] + "-" + answers[5] + "*" + answers[7:]
    assert got == exp
    assert "s7:coklu" in res.warnings
