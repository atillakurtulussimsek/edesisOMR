# edesisOMR

Taranmış (PDF) optik formları okuyan açık kaynak (MIT) OMR aracı.
Her PDF sayfası bir öğrenci formudur. Araç TC Kimlik No, öğrenci numarası
ve Fen Bilimleri 1–53 cevaplarını okur.

> Durum: v0.1 prototip, geliştirme aşamasında.

## Kurulum

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

## Kullanım

```bash
edesisomr read samples/X.pdf -o out/ --format csv,json [--dpi 150] [--debug] [--template templates/aa46cbce0ba7.json]
edesisomr calibrate samples/X.pdf --page 1 --template templates/aa46cbce0ba7.json -o out/calib
```

## Mimari

```
edesisomr/
  render.py     PDF -> gri görüntü (PyMuPDF)
  qr.py         QR okuma (OpenCV)
  template.py   şablon JSON yükleme
  register.py   blok köşe kareleri + perspektif dönüşüm
  bubbles.py    baloncuk skorlama + karar
  validate.py   TC Kimlik No doğrulama
  export.py     CSV / JSON (XLSX sonra)
  debug.py      debug / kalibrasyon çizimleri
  cli.py        komut satırı
templates/      form şablonları (QR kimliği ile)
tests/
```

Algoritma modülleri (`register`, `bubbles`, `validate`) yalnızca numpy dizileri
ve sade veri yapılarıyla çalışır; dosya okuma/yazma `render`, `export`, `cli`
içindedir.

## Lisans

MIT
