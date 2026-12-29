# Akıllı Yoklama: yüz tanıma ile etkinlik girişi

Mesleki Çözümleme dersi projesi, İsmail Furkan Alp (254309042)

Konser, festival, tiyatro ve seminer gibi etkinliklerde bilet sırasını kısaltan bir giriş sistemi.
Katılımcı online kaydolur, isterse yüzünü tanıtır. Kapıda kameraya bakınca sistem onu tanır ve girişini
kendisi yazar. Yüzünü vermek istemeyen kişisel QR koduyla girer.

**Tanıtım videosu:** https://youtu.be/gkZZ5OfJJnM

![Etkinlik vitrini](docs/vitrin.png)

| Düzenleyici paneli | Kapı ekranı |
|---|---|
| ![Panel](docs/panel.png) | ![Kapı ekranı](docs/kapi.png) |

Ekran görüntülerindeki etkinlikler ve kişiler örnektir.

## Neler yapıyor?

Site tek giriş ekranıyla açılır. Telefon numarasıyla giren katılımcı etkinliklere, kullanıcı adıyla giren düzenleyici
yönetim paneline yönlenir.

**Katılımcı**
- Giriş yapınca bilet alınabilecek etkinlikleri görür; arar, türe ve tarihe göre süzer
- Telefon numarası ve şifreyle hesap açar, biletlerini tek yerde görür
- 5 kareyle yüzünü tanıtır ya da QR koduyla girer; yüz verisini istediği an siler
- Gelemeyecekse biletini iptal eder; kontenjan doluysa bekleme listesine girer, yer açılınca bileti otomatik verilir
- Kayıtta aldığı kurtarma koduyla unuttuğu şifreyi kendisi yeniler; kodu yoksa görevliden yardım ister

**Düzenleyici**
- Etkinlik, kontenjan, bilet türü (Normal, VIP...) ve afiş yönetimi
- Canlı yoklama listesi, giriş yoğunluğu grafiği, katılım raporu; yazdırma ve PDF çıktısı
- Bilet türüne göre alan yetkisi: VIP alanına yalnızca VIP bileti olan girer
- Gelecek kişi sayısı, giriş yapanlar ve salondaki kişi sayısı
- Şifre talepleri: kurtarma kodunu da kaybeden katılımcıya tek kullanımlık, 30 dakikalık QR verir
- Kapı ekranı: etkinlik seçilir, bilgisayarın kamerasını tarayıcıda açar, yüzü ya da telefondaki QR kodunu tanır, "Giriş yapabilirsiniz" der

**Kapıdaki kamera**
- Yüz tanıma ve QR okuma aynı anda çalışır; yüzü kayıtlı olmayandan QR kodu istenir
- Biletsiz kişi ve aynı biletle ikinci giriş kabul edilmez; geçiş telefondaki bilete anında yansır
- Yeşil: tanındı. Sarı: tanınıyor. Kırmızı: tanınmadı

## Nasıl çalışıyor?

1. OpenCV kameradan görüntüyü alır.
2. `face_recognition` (dlib) karedeki yüzü bulur ve 128 sayılık bir vektöre çevirir.
3. Vektör, kayıtlı vektörlerle karşılaştırılır. Fark eşik değerinin altındaysa kişi tanınmış sayılır.
4. Art arda birkaç karede aynı kişi görülünce giriş SQLite veri tabanına yazılır.

## Kişisel veriler (KVKK)

- Fotoğraf saklanmaz, yalnızca yüz vektörü tutulur. Yüz kaydı açık rızaya bağlıdır.
- Yüz verisi etkinlik bittikten 24 saat sonra otomatik silinir (süre ayarlardan değişir).
- Şifreler geri çevrilemeyen özet olarak saklanır; hatalı denemelerde giriş geçici olarak kilitlenir.
- Veri tabanı, oturum anahtarı ve yüklenen afişler `data/` klasöründedir ve Git'e eklenmez.

## Kurulum (Windows)

Proje klasörünün yolunda Türkçe karakter olmamalıdır (ör. `C:\AkilliYoklama`); dlib bu yolları açamaz.

| Dosya | Ne yapar? |
|---|---|
| `kurulum.bat` | Sanal ortamı ve paketleri kurar, ortamı kontrol eder |
| `panel.bat` | Web sitesini açar: http://127.0.0.1:5000 (ilk açılışta yönetici hesabı oluşturulur) |
| `panel_ag.bat` | Siteyi aynı ağdaki telefon ve bilgisayarlara da açar |
| `otomatik_baslat.bat` | Siteyi Windows açılınca kendiliğinden başlatır; `otomatik_baslat_kaldir.bat` geri alır |
| `yoklama.bat` | Kapı kamerasını tarayıcı yerine ayrı pencerede açar (Q/ESC: çıkış) |
| `kayit.bat` | Bilgisayar kamerasıyla kişi kaydeder |
| `sifre_sifirla.bat` | Kurtarma kodu da yoksa yönetici şifresini bu bilgisayardan yeniler |
| `testler.bat` | Otomatik testleri çalıştırır (219 test) |

## Klasör yapısı

```
database/schema.sql   Veri tabanı tabloları
src/database.py       Veri tabanı işlemleri
src/yuz_isleme.py     Yüz bulma, vektör çıkarma, eşleştirme
src/yuz_on_kayit.py   Tarayıcıdan gelen 5 kareyle yüz kaydı
src/kapi.py           Kapı ekranı: tarayıcı kamerasından yüz ve QR ile geçiş
src/tanima.py         Ayrı pencerede çalışan kapı kamerası
src/katilim.py        Katılım ve giriş yoğunluğu hesapları
src/web/              Flask uygulaması: panel, vitrin, REST API, şablonlar, stiller
tests/                Otomatik testler
*.pdf                 Haftalık raporlar
```

## Bilinen sınırlar

- Canlılık kontrolü henüz yok: kameraya tutulan bir fotoğraf ayırt edilemez.
- Site yerel ağda çalışacak şekilde hazırlandı, internete açık bir sunucuda denenmedi.

## Kullanılan teknolojiler

Python, OpenCV, face_recognition (dlib), NumPy, SQLite, Flask, Pillow, HTML, CSS, JavaScript.
Yazı tipi: Inter (SIL Open Font License, `src/web/static/fonts/OFL-Inter.txt`).
