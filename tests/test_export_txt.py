"""Sabit genişlikli TXT çıktısı testleri."""

import warnings

import pytest

from edesisomr.export import default_txt_format, txt_line_width, write_outputs, write_txt


def rec(page, no="00000000838", tc="10000000146", ans=None):
    return {"sayfa": page, "dosya": "x.pdf", "qr": "q", "tc": tc, "tc_gecerli": True,
            "ogrenci_no": no, "cevaplar": ans or {}, "uyarilar": []}


def read(path):
    return path.read_bytes()


def test_equal_length_and_default_width(tmp_path):
    recs = [rec(1, ans={"1": "A", "53": "E"}), rec(2, no="", tc="", ans={}), rec(3, no="12?4", ans={"5": "*"})]
    p = write_txt(recs, tmp_path / "s.txt")
    lines = read(p).split(b"\r\n")
    assert lines[-1] == b""
    lines = lines[:-1]
    assert len(lines) == 3
    assert {len(x) for x in lines} == {75}
    assert txt_line_width(default_txt_format()) == 75


def test_encoding_marks_and_leading_zeros(tmp_path):
    ans = {"1": "A", "2": "", "3": "*", "4": "?", "5": "E"}
    p = write_txt([rec(1, ans=ans)], tmp_path / "s.txt")
    line = read(p).decode("ascii").rstrip("\r\n")
    assert line[:11] == "00000000838"
    assert line[11:22] == "10000000146"
    assert line[22:27] == "A *?E"


def test_trailing_spaces_kept_and_crlf(tmp_path):
    p = write_txt([rec(1), rec(2)], tmp_path / "s.txt")
    raw = read(p)
    assert raw.count(b"\r\n") == 2 and raw.count(b"\n") == 2
    assert raw.split(b"\r\n")[0].endswith(b" " * 53)  # cevapsız: sondaki boşluklar kırpılmadı
    assert len(raw) == 2 * 77


def test_digit_positions_kept_from_blocks(tmp_path):
    r = rec(1, no="744")
    r["bloklar"] = {"ogrenci_no": [{"deger": " "}] * 8 + [{"deger": c} for c in "744"]}
    assert read(write_txt([r], tmp_path / "s.txt"))[:11] == b" " * 8 + b"744"


def test_page_order_kept(tmp_path):
    p = write_txt([rec(1, no="1"), rec(2, no="2"), rec(3, no="3")], tmp_path / "s.txt")
    assert [l[0] for l in read(p).split(b"\r\n")[:3]] == [ord("1"), ord("2"), ord("3")]


def test_custom_format(tmp_path):
    fmt = {
        "line_ending": "\n", "blank": "-", "multiple": "X", "doubtful": "Z",
        "fields": [
            {"field": "sabit", "text": "FEN"},
            {"field": "sayfa", "width": 4},
            {"field": "ogrenci_no", "width": 6, "pad": "_", "align": "right"},
            {"field": "cevaplar", "first": 1, "last": 4},
        ],
    }
    p = write_txt([rec(7, no="838", ans={"1": "B", "2": "*", "3": "?"})], tmp_path / "s.txt", fmt)
    assert read(p) == b"FEN0007___838BXZ-\n"


def test_overflow_warns_and_truncates(tmp_path):
    with pytest.warns(UserWarning, match="kesildi"):
        p = write_txt([rec(1, no="123456789012")], tmp_path / "s.txt")
    assert {len(x) for x in read(p).split(b"\r\n")[:1]} == {75}
    assert read(p)[:11] == b"12345678901"


def test_no_warning_when_fits(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        write_txt([rec(1)], tmp_path / "s.txt")


def test_write_outputs_txt(tmp_path):
    out = write_outputs([rec(1)], tmp_path, ["txt"])
    assert out[0].name == "sonuc.txt"


def test_template_txt_format_loaded(tpl):
    assert tpl.txt_format["fields"][0]["field"] == "ogrenci_no"
    assert txt_line_width(tpl.txt_format) == 75
    assert txt_line_width(default_txt_format(tpl)) == 75
