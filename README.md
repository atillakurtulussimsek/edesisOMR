# edesisOMR

Taranmış (PDF) optik formları okuyan açık kaynak (MIT) OMR aracı.
Her PDF sayfası bir öğrenci formudur. Araç TC Kimlik No, öğrenci numarası
ve cevapları okur. Form düzeni şablon JSON'undadır (`templates/<QR kimliği>.json`):

| Şablon | Form |
|---|---|
| `aa46cbce0ba7` | TC + Öğrenci No + Fen Bilimleri 1–53 |
| `55a29978272e` | TC + Öğrenci No + Türkçe 1–20 |

> Durum: v0.1 prototip, geliştirme aşamasında.

## Kurulum

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest
```

## Kullanım

```bash
# Okuma (csv, json, xlsx, txt)
edesisomr read samples/X.pdf -o out/ --format csv,json,xlsx --workers 4
edesisomr read samples/X.pdf -o out/ --pages 1-5 --debug        # uyarılı sayfalar için PNG
edesisomr read samples/X.pdf -o out/ --pages 1-5 --debug-all    # tüm sayfalar için PNG
edesisomr read samples/X.pdf -o out/ --template templates/aa46cbce0ba7.json  # şablonu elle zorla (yoksa otomatik)
edesisomr read samples/X.pdf -o out/ --templates-dir sablonlar/ --no-auto   # başka şablon klasörü, otomatik tespit kapalı

# Otomatik form tanıma: şablon JSON'u + ızgara önizlemesi üret (kaydetmeden)
edesisomr autodetect samples/X.pdf [--page 1-3] -o templates/auto/

# Kalibrasyon: şablon ızgarasını sayfa üstüne çiz (+ blok yakın planları ve skorlar)
edesisomr calibrate samples/X.pdf --page 1,3 --template templates/aa46cbce0ba7.json -o out/calibrate
```

Çıktı satırı (sayfa başına): `sayfa, dosya, qr, tc, tc_gecerli, ogrenci_no, s1…sN, uyarilar`
(N: PDF'teki şablonların en büyük soru numarası; karışık PDF'te sütunlar birleşimdir).
Cevap: `A`–`E`; boş `""`; çoklu `*`; şüpheli `?`. CSV UTF-8 BOM'ludur.
JSON her grup için ham skor, normalize skor, durum ve köşe bilgisini içerir.

## Web arayüzü

PDF yükle, okunsun, TXT indir. Tek sayfa, harici CDN yok, arayüz Türkçe.

```bash
uv pip install --python .venv/bin/python -e ".[web]"
edesisomr web --host 127.0.0.1 --port 8090 [--workers 4] [--templates-dir DIR]
```

Tarayıcıda `http://127.0.0.1:8090`. PDF'i sürükleyin veya seçin, **Oku**. Şablon seçilmez;
her sayfa için otomatik tespit edilir (QR, çoğunluk, köşe eşleşmesi; bkz. "Okuma adımları"). İlerleme (sayfa X/Y) görünür; bitince
özet (sayfa sayısı, uyarılı sayfalar, uyarı listesi, kısa tablo) ve indirme düğmeleri çıkar:
ana düğme `<pdf adı>.txt`, ayrıca CSV ve XLSX. TXT, `edesisomr read --format txt` ile birebir aynıdır
(aynı pipeline çağrılır).

Şablonu tanımlı olmayan form gelirse sayfa okunmaz ve sonuçta kırmızı mesaj çıkar, ör.
"Bu formun şablonu tanımlı değil (QR: 55a29978272e). 9 sayfa okunmadı (sayfa 1–9)."
Tabloda bu sayfalar "okunmadı" görünür. PDF'te birden fazla şablon varsa her şablon için
ayrı TXT düğmesi çıkar (bkz. "Karışık şablonlu PDF").

Ortam değişkenleri:

| Değişken | Varsayılan | Anlamı |
|---|---|---|
| `EDESISOMR_WEB_PASSWORD` | yok | Tanımlıysa HTTP Basic Auth zorunlu (kullanıcı adı önemsiz, parola bu) |
| `EDESISOMR_WEB_MAX_MB` | 200 | Azami PDF boyutu (MB) |
| `EDESISOMR_WEB_TTL_MIN` | 60 | İş bittikten sonra dosyaların silinme süresi (dk) |
| `EDESISOMR_WEB_MAX_JOBS` | 2 | Aynı anda çalışan iş sayısı |
| `EDESISOMR_WEB_MAX_PENDING` | 20 | Bekleyen+çalışan iş üst sınırı (aşılırsa 503) |
| `EDESISOMR_WEB_WORKERS` | CPU/2 | İş başına okuma süreci (`--workers` ile de verilir) |
| `EDESISOMR_WEB_AUTO` | 1 | `0` ise şablonu olmayan formda otomatik tespit yapılmaz |

API: `POST /api/jobs?ad=x.pdf` (gövde ham PDF) → `202 {id}`;
`GET /api/jobs/<id>` durum; `GET /api/jobs/<id>/indir/{txt,csv,xlsx}`; `DELETE /api/jobs/<id>`.
Durumdaki `dosyalar.txt_listesi` her TXT'nin adını ve indirme yolunu verir; karışık PDF'te yol
`/api/jobs/<id>/indir/txt/<sablon>` olur ve `indir/txt` 404 döner. `ozet.mesajlar` kullanıcı
mesajları, `ozet.okunmayan_sayfa` okunmayan sayfa sayısıdır. `otomatik` bu işte yeni üretilen
otomatik şablonların listesidir (`id, blok, soru, dersler, guven, uyarilar, onizleme`);
önizleme PNG'si `GET /api/jobs/<id>/onizleme/<n>` ile iş klasöründen servis edilir.

Güvenlik notu:
- Varsayılan host `127.0.0.1`. Dış arayüze açacaksanız mutlaka `EDESISOMR_WEB_PASSWORD` tanımlayın
  ve TLS sonlandıran bir ters vekil (reverse proxy) arkasında çalıştırın; Basic Auth parolayı şifresiz gönderir.
  Parola yoksa açılışta uyarı loglanır.
- Yalnızca PDF kabul edilir (`.pdf` uzantısı + `%PDF` imzası), boyut sınırı yükleme sırasında uygulanır.
- Dosyalar sunucuya özel geçici klasördedir (0700), iş bitince kaynak PDF silinir, sonuçlar
  süre sonunda silinir; kalıcı saklama yoktur. Sunucu kapanınca tüm geçici klasör silinir.
- İş kimlikleri rastgeledir (uuid4 + 4 bayt). Kullanıcı yönetimi, kota ve hız sınırı yoktur.

## TXT formatı (`--format txt` → `sonuc.txt`)

Sabit genişlik: sayfa başına bir satır, ayraç ve başlık yok, tüm satırlar aynı uzunlukta.
ASCII, satır sonu CRLF, sondaki boşluklar kırpılmaz. Sayfa sırası korunur.
Satır uzunluğu şablona bağlıdır: `aa46cbce0ba7` 75, `55a29978272e` 42 karakter.

| Konum (1 tabanlı) | Alan | Genişlik |
|---|---|---|
| 1–11 | Öğrenci No (baştaki sıfırlar korunur) | 11 |
| 12–22 | TC Kimlik No | 11 |
| 23–… | Cevaplar s1…sN (her soru 1 karakter; aa46: N=53, 55a2: N=20) | N |

Kodlama: boş = boşluk, çoklu = `*`, şüpheli = `?`. Öğrenci No ve TC haneleri formdaki
yerinde kalır (boş hane boşluk olur, örn. `        744`).

Format koda gömülü değildir. Şablon JSON'una `txt_format` bölümü eklenerek değiştirilir.
Bölüm yoksa varsayılan kullanılır: Öğrenci No + TC + şablondaki ilk..son soru
(soru sayısı şablonun `choices` bloklarından çıkar).

```json
"txt_format": {
  "encoding": "ascii", "line_ending": "\r\n",
  "blank": " ", "multiple": "*", "doubtful": "?",
  "fields": [
    {"field": "sabit", "text": "FEN"},
    {"field": "sayfa", "width": 4},
    {"field": "ogrenci_no", "width": 11},
    {"field": "tc", "width": 11},
    {"field": "cevaplar", "first": 1, "last": 53}
  ]
}
```

- Alanlar yazıldığı sırayla dizilir. Türler: `ogrenci_no`, `tc`, `cevaplar` (`first`/`last`, soru başına `width`, varsayılan 1),
  `sabit` (`text`), `sayfa` (sayfa no, varsayılan sıfır dolgulu, sağa yaslı).
- Her alanda isteğe bağlı `pad` (dolgu karakteri) ve `align` (`left`/`right`).
- `line_ending`: `"\r\n"` (varsayılan) veya `"\n"`.
- Değer genişliğe sığmazsa hata verilmez; uyarı yazılır ve değer kesilir.
- Satır uzunluğu alanların toplamıdır; yazmadan önce tüm satırların eşit olduğu doğrulanır.

### Karışık şablonlu PDF

Bir PDF'te farklı şablonlu sayfalar olabilir. CSV/XLSX/JSON tek dosyadır (soru sütunları birleşir).
TXT'de her şablonun satır uzunluğu farklı olduğundan karar şudur (en basit doğru davranış):

- **Tek şablon** (en sık durum): davranış değişmez, tek `sonuc.txt` (web: `<pdf adı>.txt`).
  Okunmayan sayfa varsa yine boş satır olarak yer alır.
- **Birden fazla şablon:** şablon başına ayrı dosya `sonuc_<sablon>.txt` (web: `<pdf adı>_<sablon>.txt`).
  Her dosyada yalnız o şablonun sayfaları, sayfa sırasıyla bulunur. Okunmayan sayfalar hiçbir TXT'ye
  girmez (CSV/XLSX/JSON'da uyarıyla durur). Web'de her dosya için ayrı indirme düğmesi çıkar.

Gerekçe: farklı uzunlukta satırları tek dosyada karıştırmak sabit genişlik sözleşmesini bozar;
tek dosyada en uzun satıra dolgu yapmak ise alıcı sistemin konum tabanlı okumasını yanıltır.

## Otomatik form tanıma

Yeni bir sınav formu geldiğinde şablon yazmadan okunur (#9).

**Akış**

1. QR okunur. `templates/<qr>.json` (elle yazılmış) varsa o kullanılır. **Elle yazılmış şablon her zaman önceliklidir.**
2. Yoksa `templates/auto/<qr>.json` (daha önce otomatik üretilmiş) aranır.
3. O da yoksa PDF'in o QR'lı ilk 3 sayfasında otomatik tespit çalışır (PDF başına bir kez).
   Sonuç tutarlı ve güven ≥ 0.5 ise şablon `templates/auto/<qr>.json` olarak kaydedilir ve
   tüm sayfalar bununla okunur. Sonraki yüklemelerde kayıtlı şablon kullanılır.
4. Tutarsız veya düşük güven: sayfalar okunmaz, uyarı `otomatik tespit basarisiz: <neden>`.
5. QR hiç yoksa ve sayfa hiçbir şablona uymuyorsa da tespit çalışır; kimlik yerleşimin
   parmak izidir (`auto-<10 hane>`: blok türü, satır×sütun, kaba konum).

Otomatik klasör `EDESISOMR_AUTO_TEMPLATES_DIR` ile değiştirilebilir. `--no-auto` (CLI) veya
`EDESISOMR_WEB_AUTO=0` (web) ile kapatılır. Web'de yeni form tanınınca sonuç ekranında bilgi kutusu
("Yeni form tanındı: X blok, Y soru …") ve tespit edilen ızgaranın çizildiği ilk sayfa önizlemesi çıkar.
Onaylanmamış otomatik şablonla okunan sonraki işlerde de hatırlatma mesajı görünür.

**Nasıl çalışır** (`edesisomr/autodetect.py`, I/O yok)

1. Siyah dolu kareler: eşik (koyu mürekkep ile kâğıt arasının ortası), kontur, kare oranı, doluluk,
   içi dolu mu (QR bulucu desenleri halkadır, elenir), QR kutusu dışı, baskın boyut ±%15.
   Merkezler okuma adımının (`register.find_square_candidates`) merkezlerine oturtulur.
2. Kareler 4'lü dikdörtgenlere gruplanır: sağda aynı hizada (tr), altta aynı hizada (bl) ve
   tr+bl−tl tahmininde (br) kare olmalı, içinde başka kare olmamalı. Sayfa dönmesi önce kestirilir.
3. Her aday perspektifle düzeltilir (6 px/mm). Baloncuklar halka eşleme süzgeciyle bulunur
   (halka +, dışı −; boş halka da dolu disk de yanıt verir; yarıçap 1.0–2.8 mm arasında aranır).
   Zayıf yanıt ve kesik halka (elle yazı, kutu) elenir. x ve y merkezleri kümelenir, eşit aralıklı
   kafes oturtulur, uçlardaki zayıf satır/sütunlar (elle yazma satırı, soru numaraları) atılır,
   tüm baloncuklarla doğrusal fit yapılır. Kapsama < %60 veya artık > 0.45 mm ise aday elenir
   (ör. iki blok arasındaki QR'lı boşluk). Çakışan adaylardan küçük alanlı olan seçilir.
4. Tür: 10 satır → `digits`, 4–5 sütun → `choices`; ikisi birden (10×5) ise kenar boşluğuna bakılır
   (digits: üstte elle yazma satırı, choices: solda numara). 11–12 satırlı hane bloğunda üstteki
   fazla satır elle yazma satırıdır, atılır.
5. Adlar: başlık OCR'ı (varsa) bilinen adlara benzetilir (`TC Kimlik No`, `Öğrenci No`, ders adları).
   Aynı başlıklı ardışık bloklar aynı derstir (`fen_bilimleri_1`, `fen_bilimleri_2`). OCR yoksa
   `ders_1`, `ders_2`…; hane blokları soldaki `tc`, sağdaki `ogrenci_no`. 11 sütunlu ve başlığı
   belirsiz hane bloklarında okunan değerler TC kontrol algoritmasıyla denenir; gerekirse adlar
   yer değiştirir (uyarı yazılır).
6. Soru numaraları basılı numaralardan değil sıradan türetilir: okuma sırası (üst kenarı ≤ 10 mm
   yakın bloklar aynı satır; satırlar yukarıdan aşağı, satır içinde soldan sağa), tüm dersler
   boyunca 1'den N'e. `subjects` alanı ders aralıklarını verir.
7. Çok sayfa: sayfaların çoğunluğunun blok imzası (tür, satır, sütun) alınır, uymayan sayfa atılır;
   köşe ve ızgara değerlerinin medyanı kullanılır. 3 sayfada en az 2 sayfa uyumlu olmalıdır.
8. Çıktı mevcut şema ile uyumludur; ek alanlar: `status: "auto"`, `confidence`, `warnings`,
   `subjects`, `question_count`, blok başına `title` ve `auto` (güven, kapsama, artık, OCR metni).
   `txt_format`: Öğrenci No + TC + tüm cevaplar sırayla.

**OCR (opsiyonel, yalnız başlık için)**: önce sistemde `tesseract` (`tur` dili) aranır; yoksa
`rapidocr_onnxruntime` (tanıma modeli ~15 MB, torch yok). Hiçbiri yoksa adlar `ders_N` olur, okuma
etkilenmez. rapidocr `opencv-python` (GUI) çektiği için bağımlılıksız kurulur:

```bash
uv pip install --python .venv/bin/python -e ".[ocr]"
uv pip install --python .venv/bin/python --no-deps rapidocr_onnxruntime==1.4.4
```

`EDESISOMR_OCR=none|tesseract|rapidocr` ile seçim zorlanır.

**Otomatik şablonu düzeltip kalıcı yapma**

1. Web önizlemesine veya `edesisomr autodetect X.pdf -o out/x.json` ile üretilen PNG'ye bakın;
   kırmızı halkalar baloncukların ortasında olmalı.
2. `edesisomr calibrate X.pdf --page 1,2 --template templates/auto/<id>.json` ile yakın planları kontrol edin.
3. Gerekirse JSON'da `name`, blok `name` (ör. `ders_1` → `matematik`), `question_start`, `txt_format` düzeltin.
   `tc` ve `ogrenci_no` adları özel anlam taşır.
4. `status` alanını silip dosyayı `templates/<id>.json` olarak taşıyın. Artık elle yazılmış şablon
   gibi önceliklidir; `templates/auto/` içindeki kopyayı silebilirsiniz.

**Varsayımlar ve sınırlar**

- Sayfa A4 genişliğinde (210 mm) varsayılır; ölçek sayfa genişliğinden çıkar.
- Her blok 4 köşesinde aynı boyutta siyah dolu kare taşır; kareler blok dışındaki işaretlerle
  karışmaz. İç içe blok yoktur. Köşesi eksik (silik/yırtık) blok bulunamaz.
- Izgara eşit aralıklıdır (satır ve sütun). Ortadan eksik satır/sütun olabilir ama kapsama ≥ %60 olmalı.
- Ders blokları 4 veya 5 seçeneklidir (A–D / A–E); hane blokları 10 satırdır (0–9).
- 10 soruluk 5 seçenekli blok ile 5 haneli numara bloğu ayrımı kenar boşluğuna dayanır.
- Başlıksız tek 11 sütunlu hane bloğu `tc` sayılır (TC algoritması tutmazsa `ogrenci_no`), uyarı yazılır.
- 2'den fazla hane bloğu `hane_1`… adını alır, TXT'ye girmez.
- Okuma sırası sezgiseldir; farklı yerleşimde soru sırası yanlış olabilir: önizlemeyi kontrol edin.
- Otomatik şablon ızgarası elle ölçülenden en fazla ~0.15 mm farklıdır; sınırdaki silik işaretlerde
  (ör. `n1−n2` ≈ 0.45) şüpheli/dolu kararı farklı çıkabilir.
- Baloncuk yarıçapı halka merkez çizgisinden ölçülür (örneklerde 1.5 mm; elle şablonlarda 1.6 mm).

**Doğrulama** (iki örnek, elle şablonlar boş bir şablon klasörüyle devre dışı bırakılarak):
`SC45426121909570.pdf` (64 sayfa) ve `tarama_047336.pdf` (9 sayfa) TXT'leri elle şablonla
üretilenle birebir aynı (`cmp`); uyarılar ve cevaplar da sayfa sayfa aynı. Izgara farkı en çok
0.12 mm (0.7 px). Tespit 1–3° dönme, kayma, kontrast %35–50, gürültü (σ 12–25), bulanıklıkta aynı
blokları buluyor. Süre: tespit ~0.5 sn/sayfa (3 sayfa ≈ 2 sn, OCR dahil); 64 sayfa toplam 6 sn
(4 işçi; elle şablonla 3.3 sn).

## Mimari

```
edesisomr/
  render.py     PDF -> gri uint8 görüntü (PyMuPDF)                 [I/O]
  qr.py         QR okuma (OpenCV QRCodeDetector)
  template.py   şablon JSON veri modeli
  register.py   köşe kare tespiti, sayfa geneli + blok hizalama    [algoritma]
  autodetect.py şablonsuz blok + ızgara tespiti, şablon üretimi    [algoritma]
  ocr.py        opsiyonel başlık OCR (tesseract / rapidocr)
  bubbles.py    baloncuk skoru + göreli eşikli karar                [algoritma]
  validate.py   TC Kimlik No kontrolü                               [algoritma]
  analyze.py    tek sayfa analizi (gri görüntü + şablon -> sonuç)   [algoritma]
  pipeline.py   PDF akışı, çoklu süreç, debug PNG                   [I/O]
  export.py     CSV / JSON / XLSX / TXT                                  [I/O]
  debug.py      çizimler
  cli.py        komut satırı
  web/          FastAPI web arayüzü (app.py + static/)
templates/      form şablonları (dosya adı = QR kimliği); auto/ otomatik üretilenler
tests/          birim testleri + fixtures/
```

Algoritma modülleri yalnızca numpy dizileri ve sade veri yapılarıyla çalışır;
ileride Go/gocv'ye taşımak veya başka bir okuyucunun çıktısıyla birleştirmek kolaydır.

### Okuma adımları

1. Sayfa 150 dpi gri render edilir.
2. Şablon her sayfa için otomatik seçilir (sıra; yedek yollar sayfaya uyarı yazar):
   1. QR okunur, `templates/<qr>.json` (yoksa `templates/auto/<qr>.json`) yüklenir.
   2. **QR okundu ama şablonu tanımsızsa başka şablonla tahmin yapılmaz**: otomatik tespit
      çalışır (bkz. "Otomatik form tanıma"). Başarısızsa veya `--no-auto` ise sayfa okunmaz,
      uyarı `sablon bulunamadi (qr: <qr>); sayfa okunmadi`. QR kimliği kesin bilgidir; farklı
      formu benzer bir şablonla okumak sessizce yanlış sonuç üretir.
   3. QR okunamadıysa: aynı PDF'te QR'ı okunan sayfaların en sık şablonu (`qr:okunamadi→cogunluk`),
      yoksa `templates/` altındaki tüm şablonlar denenir, en iyi oturan seçilir (`qr:okunamadi→kose_eslesme`).
      Her iki yolda da şablon ancak **köşelerinin en az %90'ı bulunursa ve her blokta en az 3 köşe
      varsa** kabul edilir (`pipeline.MIN_FIT`, `MIN_BLOCK_CORNERS`). Tek şablon olsa bile bu kontrol yapılır.
   4. Hiçbiri olmazsa otomatik tespit (yerleşim parmak izi kimliğiyle; `qr:okunamadi→otomatik`),
      o da olmazsa sayfa `sablon bulunamadi (qr: okunamadi); sayfa okunmadi` uyarısıyla
      işaretlenir (JSON'da `okundu: false`), diğer sayfalar sürer.

   `--template` verilirse tüm sayfalarda o şablon zorlanır.
3. Sayfadaki dolu siyah kare adayları bulunur (eşik + kontur; boyut, kare oranı,
   `minAreaRect` doluluğu > 0.85 filtreleri; daire ~0.785 olduğu için dolu baloncuk elenir).
4. Adaylar şablondaki köşelerle (blok sayısı × 4) eşleştirilip sayfa geneli benzerlik dönüşümü
   kestirilir; sonra her blok köşesi bu tahmine en yakın adayla (≤ 2 mm) eşlenir.
   Bulunamayan köşe tahminden alınır ve uyarı yazılır.
5. Her blok `getPerspectiveTransform` ile sabit boyutlu kanonik dikdörtgene çevrilir
   (6 px/mm).
6. Her baloncuk merkezinde yarıçapın %60'ı kadar dairesel maskede ortalama koyuluk (0–1).
7. Karar (aşağıda), TC doğrulama, çıktı.

### Şablon JSON'u (`templates/<qr>.json`)

- `blocks[].search_regions`: her köşe karesi için normalize sayfa kutusu `[x0,y0,x1,y1]`.
- `blocks[].size_mm`: köşe kare merkezleri arası genişlik/yükseklik.
- `blocks[].grid.col_x / row_y`: köşe kare merkezlerine göre normalize baloncuk merkezleri
  (0 = sol/üst köşe merkezi, 1 = sağ/alt). Elle yazma satırı ve başlık bu ofsete dahildir.
- `layout`: digits için `col=digit,row=value`, choices için `row=question,col=option`.
- Blok adları: `tc` ve `ogrenci_no` özel anlam taşır (TC doğrulama, TXT alanları);
  `choices` blokları `question_start`'tan başlayarak numaralanır.
- `aa46cbce0ba7`: örnek PDF'in 64 sayfasının medyan kanonik görüntüsünde Hough ile ölçüldü
  (artık < 1.3 px). `55a29978272e`: aynı yöntem, `tarama_047336.pdf` 9 sayfa (artık < 0.1 mm).

### Yeni şablon ekleme

Örnek: `samples/tarama_047336.pdf` (QR `55a29978272e`, TC + Öğrenci No + Türkçe 20 soru).

1. **QR kimliğini öğren.** PDF'i okut; tanımsızsa uyarı kimliği verir:
   `sablon bulunamadi (qr: 55a29978272e); sayfa okunmadi`. Dosya adı bu kimlik olur:
   `templates/55a29978272e.json`. Kimlik yalnızca `[A-Za-z0-9_-]` olabilir.
2. **Blokları belirle.** Her blok 4 siyah köşe karesiyle çevrilidir. Bu formda 3 blok var:
   `tc` (11 sütun × 10 satır), `ogrenci_no` (11 × 10), `turkce` (20 soru × A–E, `question_start: 1`).
   Tüm sayfalara bak; ek blok varsa ekle (bu formda sayfanın alt yarısı boş).
3. **Köşe merkezlerini ölç.** `register.find_square_candidates` ile her sayfadaki kareleri bul,
   bloklara ata, sayfa boyutuna böl, sayfalar üzerinden medyan al. `search_regions` = merkez ± (0.035, 0.025).
   `size_mm` = köşe merkezleri arası mesafe / (sayfa genişliği px / 210).
4. **Izgarayı ölç.** Her bloğu `register.warp_block` ile kanonik dikdörtgene çevir, sayfaların
   medyanını al (dolu baloncuklar kaybolur, boş halkalar kalır). `cv2.HoughCircles` ile halkaları bul,
   x ve y'yi kümele, satır/sütun indeksine doğrusal fit yap; `col_x`/`row_y` = fit / (boyut − 1).
   Yüksek doğruluk için 300 dpi render ve 12 px/mm kanonik kullanıldı; şablondaki değerler normalizedir.
5. **`txt_format` ekle** (gerekirse). Bu formda: Öğrenci No 11 + TC 11 + 20 cevap = 42 karakter.
6. **Doğrula.**
   ```bash
   edesisomr calibrate samples/tarama_047336.pdf --page 1,2,9 \
       --template templates/55a29978272e.json -o out/calibrate/55a2
   ```
   Çıktıda her sayfa için `kose_eslesme=12  uyarilar=[]` görülmeli. `calib_pXX.png` üzerinde kırmızı
   halkalar baloncukların tam ortasında olmalı; `calib_pXX_<blok>.png` yakın planlarında dolu
   baloncukların skoru yüksek (≈50–65), boşların düşük (≈5–17) olmalı.
7. **Oku ve karşılaştır.** `edesisomr read X.pdf -o out/x --format txt,csv --debug-all`, birkaç sayfayı
   debug PNG ile elle kontrol et. Eski örneğin TXT çıktısı değişmemeli (`cmp`).
8. **Test ekle** (bkz. `tests/test_template_55a2.py`): şablon yükleme, birkaç sayfanın beklenen değerleri.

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
