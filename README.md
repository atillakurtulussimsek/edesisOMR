# edesisOMR

Taranmış (PDF) optik formları okuyan açık kaynak (MIT) OMR aracı.
Her PDF sayfası bir öğrenci formudur. Araç TC Kimlik No, öğrenci numarası
ve Fen Bilimleri 1–53 cevaplarını okur.

> Durum: v0.1 prototip, geliştirme aşamasında.

## Kurulum

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest
```

## Kullanım

```bash
# Okuma (csv, json, xlsx)
edesisomr read samples/X.pdf -o out/ --format csv,json,xlsx --workers 4
edesisomr read samples/X.pdf -o out/ --pages 1-5 --debug        # uyarılı sayfalar için PNG
edesisomr read samples/X.pdf -o out/ --pages 1-5 --debug-all    # tüm sayfalar için PNG
edesisomr read samples/X.pdf -o out/ --template templates/aa46cbce0ba7.json  # QR okunmazsa

# Kalibrasyon: şablon ızgarasını sayfa üstüne çiz (+ blok yakın planları ve skorlar)
edesisomr calibrate samples/X.pdf --page 1,3 --template templates/aa46cbce0ba7.json -o out/calibrate
```

Çıktı satırı (sayfa başına): `sayfa, dosya, qr, tc, tc_gecerli, ogrenci_no, s1…s53, uyarilar`.
Cevap: `A`–`E`; boş `""`; çoklu `*`; şüpheli `?`. CSV UTF-8 BOM'ludur.
JSON her grup için ham skor, normalize skor, durum ve köşe bilgisini içerir.

## Mimari

```
edesisomr/
  render.py     PDF -> gri uint8 görüntü (PyMuPDF)                 [I/O]
  qr.py         QR okuma (OpenCV QRCodeDetector)
  template.py   şablon JSON veri modeli
  register.py   köşe kare tespiti, sayfa geneli + blok hizalama    [algoritma]
  bubbles.py    baloncuk skoru + göreli eşikli karar                [algoritma]
  validate.py   TC Kimlik No kontrolü                               [algoritma]
  analyze.py    tek sayfa analizi (gri görüntü + şablon -> sonuç)   [algoritma]
  pipeline.py   PDF akışı, çoklu süreç, debug PNG                   [I/O]
  export.py     CSV / JSON / XLSX                                   [I/O]
  debug.py      çizimler
  cli.py        komut satırı
templates/      form şablonları (dosya adı = QR kimliği)
tests/          birim testleri + fixtures/
```

Algoritma modülleri yalnızca numpy dizileri ve sade veri yapılarıyla çalışır;
ileride Go/gocv'ye taşımak veya başka bir okuyucunun çıktısıyla birleştirmek kolaydır.

### Okuma adımları

1. Sayfa 150 dpi gri render edilir.
2. QR okunur, `templates/<qr>.json` yüklenir. Okunamazsa `--template` kullanılır, uyarı yazılır.
3. Sayfadaki dolu siyah kare adayları bulunur (eşik + kontur; boyut, kare oranı,
   `minAreaRect` doluluğu > 0.85 filtreleri; daire ~0.785 olduğu için dolu baloncuk elenir).
4. Adaylar şablondaki 16 köşeyle eşleştirilip sayfa geneli benzerlik dönüşümü
   kestirilir; sonra her blok köşesi bu tahmine en yakın adayla (≤ 2 mm) eşlenir.
   Bulunamayan köşe tahminden alınır ve uyarı yazılır.
5. Her blok `getPerspectiveTransform` ile sabit boyutlu kanonik dikdörtgene çevrilir
   (6 px/mm).
6. Her baloncuk merkezinde yarıçapın %60'ı kadar dairesel maskede ortalama koyuluk (0–1).
7. Karar (aşağıda), TC doğrulama, çıktı.

### Şablon (`templates/aa46cbce0ba7.json`)

- `blocks[].search_regions`: her köşe karesi için normalize sayfa kutusu `[x0,y0,x1,y1]`.
- `blocks[].size_mm`: köşe kare merkezleri arası genişlik/yükseklik.
- `blocks[].grid.col_x / row_y`: köşe kare merkezlerine göre normalize baloncuk merkezleri
  (0 = sol/üst köşe merkezi, 1 = sağ/alt). Elle yazma satırı ve başlık bu ofsete dahildir.
- `layout`: digits için `col=digit,row=value`, choices için `row=question,col=option`.
- Koordinatlar örnek PDF'in 64 sayfasının medyan kanonik görüntüsünde Hough ile ölçüldü,
  doğrusal fit yapıldı (artık < 1.3 px).

## Varsayımlar

- **Çözünürlük:** Örnek PDF'teki gömülü görüntü 1240×1752 gri JPEG (≈150 dpi).
  Bu yüzden varsayılan `--dpi 150`. Daha yüksek dpi bilgi eklemez.
- **Öğrenci No 11 sütun:** Formda fiziksel olarak 11 sütun var (spesifikasyonda 10).
  Öğrenciler 11 hane yazıp işaretlemiş (ör. `00000000838`).
- **Öğrenci No metni:** Baştaki/sondaki boş haneler atılır; öndeki sıfırlar korunur
  (metin olarak). Aradaki boş hane `?` olur.
- **TC:** Boş hane `?`. Tamamen boşsa `tc=""` ve uyarı `tc:bos`.
  Kontrol algoritması tutmazsa `tc_gecerli=hayir`, uyarı `tc:gecersiz`.
- **Boş taban (sayfa bazında):** digits bloklarında her sütunun medyanı (gri şeritli
  sütunları dengeler); choices bloklarında aynı şıkkın (A..E) tüm sorulardaki medyanı
  (basılı harf farkını dengeler).
- **Dolu seviyesi (sayfa bazında):** Grup maksimumlarının (taban çıkarılmış) medyanı.
  Blok bazında, sayfa seviyesinin 0.7–1.0 katı aralığında uyarlanır (öğrenci bir blokta
  daha açık kalem kullanmış olabilir). İşaret çok azsa 0.40 varsayılır.
- **Normalize koyuluk:** `n = (skor - taban) / dolu_seviyesi`. Sabit tek eşik yoktur.
- **Karar kuralları** (`DecisionParams`):
  - `n1 < 0.30` → boş
  - `0.30 ≤ n1 < 0.55` → şüpheli (silik işaret)
  - `n2 ≥ 0.55` ve `n2 ≥ 0.7·n1` → çoklu; `n2 ≥ 0.55` ama daha açık → şüpheli
  - `n2 < 0.55` ve `n1 − n2 ≥ 0.45` → dolu (zayıf silinmiş iz kabul edilir, uyarı yok)
  - `n2 < 0.55` ve `n1 − n2 < 0.45` → şüpheli
- **Şüpheli hücre:** Tabloda `?`; en iyi tahmin ve skorlar JSON'dadır.
- **Uyarılar:** `sN:supheli`, `sN:coklu`, `tc[i]:supheli`, `tc:bos`, `tc:gecersiz`,
  `ogrenci_no:bos`, köşe/QR uyarıları. `--debug` uyarılı her sayfa için PNG yazar.
- **Güvenlik:** QR metni yalnızca `[A-Za-z0-9_-]` ise şablon dosya adı olarak kullanılır.

## Lisans

MIT
