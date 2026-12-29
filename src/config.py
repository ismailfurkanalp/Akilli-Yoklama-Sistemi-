from pathlib import Path

PROJE_KOKU = Path(__file__).resolve().parent.parent
VERI_KLASORU = PROJE_KOKU / "data"
SEMA_DOSYASI = PROJE_KOKU / "database" / "schema.sql"
DB_YOLU = VERI_KLASORU / "yoklama.db"

BEKLEME_SURESI_DK = 10
ROLLER = ("Katılımcı", "Personel", "Öğrenci", "Hoca")
FORM_ROLLER = ("Katılımcı", "Personel")
ETKINLIK_TURLERI = ("Konser", "Festival", "Tiyatro", "Konferans", "Seminer", "Kurs", "Atölye", "Spor", "Diğer")
ESKI_ETKINLIK_TURLERI = ("Ders",)
TIPLER = ("Giriş", "Çıkış")
YONTEMLER = ("Yüz", "QR", "Elle", "API")
QR_ONEK = "AKILLIYOKLAMA:"
ETKINLIK_ERKEN_GIRIS_DK = 15
VARDIYA_MAX_SAAT = 16

VARSAYILAN_AYARLAR = {
    "kurum_adi": "Akıllı Yoklama",
    "tolerans_dk": "5",
    "yuz_saklama_saat": "24",
    "iletisim": "",
}
YUZ_TEMIZLIK_ARALIGI_DK = 10
GENEL_ALAN = "Genel"

WEB_HOST = "127.0.0.1"
WEB_PORT = 5000
GIZLI_ANAHTAR_DOSYASI = VERI_KLASORU / "gizli_anahtar.txt"

KAMERA_INDEX = 0
ESLESME_ESIGI = 0.5
VEKTOR_BOYUTU = 128
ISLEME_OLCEGI = 0.5
KAYIT_ORNEK_SAYISI = 5
VEKTOR_YENILEME_SN = 30
MESAJ_SURESI_SN = 3

ON_KAYIT_FOTO_SAYISI = 5
ON_KAYIT_MIN_GECERLI = 4
ON_KAYIT_MIN_YUZ_ORANI = 0.15
