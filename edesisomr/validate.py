"""Doğrulama kuralları (saf fonksiyonlar)."""

from __future__ import annotations


def tc_kimlik_gecerli(tc: str) -> bool:
    """T.C. Kimlik No kontrol algoritması.

    - 11 hane, yalnızca rakam, ilk hane 0 olamaz.
    - 10. hane = ((1,3,5,7,9. hanelerin toplamı) * 7 - (2,4,6,8. hanelerin toplamı)) mod 10
    - 11. hane = (ilk 10 hanenin toplamı) mod 10
    """
    if len(tc) != 11 or not tc.isdigit() or tc[0] == "0":
        return False
    d = [int(c) for c in tc]
    odd = d[0] + d[2] + d[4] + d[6] + d[8]
    even = d[1] + d[3] + d[5] + d[7]
    if (odd * 7 - even) % 10 != d[9]:
        return False
    return sum(d[:10]) % 10 == d[10]
