import pytest

from edesisomr.validate import tc_kimlik_gecerli


def make_tc(first9: str) -> str:
    d = [int(c) for c in first9]
    d10 = ((d[0] + d[2] + d[4] + d[6] + d[8]) * 7 - (d[1] + d[3] + d[5] + d[7])) % 10
    d11 = (sum(d) + d10) % 10
    return first9 + str(d10) + str(d11)


@pytest.mark.parametrize("tc", ["10000000146", "65017071030", "15554517508", make_tc("123456789")])
def test_valid(tc):
    assert tc_kimlik_gecerli(tc)


@pytest.mark.parametrize(
    "tc",
    [
        "",
        "1000000014",  # 10 hane
        "100000001460",  # 12 hane
        "01234567890",  # ilk hane 0
        "1000000014?",  # rakam dışı
        "10000000156",  # 10. hane yanlış
        "10000000147",  # 11. hane yanlış
        "56440356556",  # örnek PDF sayfa 4 (öğrenci yanlış kodlamış)
    ],
)
def test_invalid(tc):
    assert not tc_kimlik_gecerli(tc)


def test_make_tc_roundtrip():
    for i in range(100000000, 100000000 + 500, 7):
        assert tc_kimlik_gecerli(make_tc(str(i)))
