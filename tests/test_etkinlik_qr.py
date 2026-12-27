import re
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import numpy as np

from src import config, database as db, katilim, tanima
from src.web import create_app


def z(metin):
    return datetime.strptime(metin, "%Y-%m-%d %H:%M")


class Temel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)
        self.ali = db.kullanici_ekle("Ali", "Yılmaz", "Öğrenci", self.yol)
        self.ayse = db.kullanici_ekle("Ayşe", "Demir", "Öğrenci", self.yol)
        self.hoca = db.kullanici_ekle("Esat", "Hoca", "Hoca", self.yol)
        self.ders = db.etkinlik_ekle("Mesleki Çözümleme", "2026-11-30", "08:30", "10:20", "B-204", "Öğrenci", self.yol)

    def tearDown(self):
        self.gecici.cleanup()


class EtkinlikTestleri(Temel):
    def test_hatali_etkinlik_reddedilir(self):
        for args in [("", "2026-11-30", "08:30", "10:00"), ("X", "30.11.2026", "08:30", "10:00"),
                     ("X", "2026-11-30", "10:00", "08:30"), ("X", "2026-11-30", "8.30", "10:00")]:
            with self.assertRaises(ValueError, msg=args):
                db.etkinlik_ekle(*args, db_yolu=self.yol)
        with self.assertRaises(ValueError):
            db.etkinlik_ekle("X", "2026-11-30", "08:30", "10:00", katilimci_rol="Misafir", db_yolu=self.yol)

    def test_aktif_etkinlik_ve_erken_gelen(self):
        self.assertEqual(db.aktif_etkinlik(z("2026-11-30 09:00"), self.yol)["Etkinlik_ID"], self.ders)
        self.assertEqual(db.aktif_etkinlik(z("2026-11-30 08:20"), self.yol)["Etkinlik_ID"], self.ders)
        self.assertIsNone(db.aktif_etkinlik(z("2026-11-30 08:00"), self.yol))
        self.assertIsNone(db.aktif_etkinlik(z("2026-11-30 10:30"), self.yol))
        self.assertIsNone(db.aktif_etkinlik(z("2026-12-01 09:00"), self.yol))

    def test_ust_uste_etkinlikte_baslamis_olan_secilir(self):
        sonraki = db.etkinlik_ekle("Seminer", "2026-11-30", "10:25", "12:00", db_yolu=self.yol)
        self.assertEqual(db.aktif_etkinlik(z("2026-11-30 10:15"), self.yol)["Etkinlik_ID"], self.ders)
        self.assertEqual(db.aktif_etkinlik(z("2026-11-30 10:25"), self.yol)["Etkinlik_ID"], sonraki)

    def test_hareket_otomatik_etkinlige_baglanir(self):
        db.hareket_ekle(self.ali, z("2026-11-30 08:35"), db_yolu=self.yol)
        db.hareket_ekle(self.ayse, z("2026-11-30 12:00"), db_yolu=self.yol)
        liste = {h["Kullanici_ID"]: h for h in db.yoklamalari_listele(db_yolu=self.yol)}
        self.assertEqual(liste[self.ali]["Etkinlik_ID"], self.ders)
        self.assertEqual(liste[self.ali]["Etkinlik_Ad"], "Mesleki Çözümleme")
        self.assertEqual(liste[self.ali]["Yontem"], "Yüz")
        self.assertIsNone(liste[self.ayse]["Etkinlik_ID"])

    def test_etkinlik_silinince_yoklama_kalir(self):
        db.hareket_ekle(self.ali, z("2026-11-30 08:35"), db_yolu=self.yol)
        db.etkinlik_sil(self.ders, self.yol)
        kayit = db.yoklamalari_listele(db_yolu=self.yol)
        self.assertEqual(len(kayit), 1)
        self.assertIsNone(kayit[0]["Etkinlik_ID"])

    def test_beklenenler_role_gore(self):
        e = db.etkinlik_getir(self.ders, self.yol)
        self.assertEqual({k["Kullanici_ID"] for k in db.etkinlik_beklenenler(e, self.yol)}, {self.ali, self.ayse})
        herkes = db.etkinlik_getir(db.etkinlik_ekle("Seminer", "2026-11-30", "13:00", "14:00", db_yolu=self.yol), self.yol)
        self.assertEqual(len(db.etkinlik_beklenenler(herkes, self.yol)), 3)


class QrVeRizaTestleri(Temel):
    def test_qr_kodu_uretilir_okunur_yenilenir(self):
        kod = db.qr_kodu_getir(self.ali, db_yolu=self.yol)
        self.assertEqual(db.qr_kodu_getir(self.ali, db_yolu=self.yol), kod)
        self.assertEqual(db.qr_ile_kullanici(config.QR_ONEK + kod, self.yol)["Kullanici_ID"], self.ali)
        self.assertIsNone(db.qr_ile_kullanici(kod, self.yol))
        self.assertIsNone(db.qr_ile_kullanici("https://ornek.com", self.yol))
        yeni = db.qr_kodu_yenile(self.ali, self.yol)
        self.assertNotEqual(yeni, kod)
        self.assertIsNone(db.qr_ile_kullanici(config.QR_ONEK + kod, self.yol))

    def test_kameradaki_qr_ile_yoklama(self):
        kod = config.QR_ONEK + db.qr_kodu_getir(self.ali, db_yolu=self.yol)
        durum = tanima.TanimaDurumu()
        with mock.patch.object(config, "DB_YOLU", self.yol):
            self.assertTrue(tanima.qr_degerlendir(durum, kod, simdi=1000.0))
            self.assertFalse(tanima.qr_degerlendir(durum, kod, simdi=1010.0))
            self.assertTrue(tanima.qr_degerlendir(durum, "AKILLIYOKLAMA:sahte", simdi=1020.0))
        kayit = db.yoklamalari_listele(db_yolu=self.yol)
        self.assertEqual(len(kayit), 1)
        self.assertEqual((kayit[0]["Kullanici_ID"], kayit[0]["Yontem"]), (self.ali, "QR"))
        self.assertIn("Geçersiz QR", durum.mesajlar[-1][1])

    def test_yuz_kaydinda_izin_tarihi_ve_silme(self):
        db.yuz_vektoru_kaydet(self.ali, np.random.rand(128), self.yol)
        k = next(k for k in db.kullanicilari_listele(self.yol) if k["Kullanici_ID"] == self.ali)
        self.assertTrue(k["Yuz_Kayitli"])
        self.assertRegex(k["Izin_Tarihi"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertTrue(db.yuz_vektoru_sil(self.ali, self.yol))
        k = next(k for k in db.kullanicilari_listele(self.yol) if k["Kullanici_ID"] == self.ali)
        self.assertFalse(k["Yuz_Kayitli"])


class KatilimHesabi(unittest.TestCase):
    E = {"Etkinlik_ID": 1, "Baslangic": "08:30", "Bitis": "10:20", "Katilimci_Rol": "Öğrenci"}
    K = [{"Kullanici_ID": i, "Ad": a, "Soyad": "X", "Rol": "Öğrenci"} for i, a in [(1, "Ali"), (2, "Ayşe"), (3, "Can")]]

    def test_yoklama_listesi(self):
        h = [{"Kullanici_ID": 1, "Ad": "Ali", "Soyad": "X", "Rol": "Öğrenci", "Saat": "08:31", "Tip": "Giriş", "Yontem": "Yüz"},
             {"Kullanici_ID": 2, "Ad": "Ayşe", "Soyad": "X", "Rol": "Öğrenci", "Saat": "08:50", "Tip": "Giriş", "Yontem": "QR"},
             {"Kullanici_ID": 2, "Ad": "Ayşe", "Soyad": "X", "Rol": "Öğrenci", "Saat": "10:00", "Tip": "Çıkış", "Yontem": "QR"},
             {"Kullanici_ID": 9, "Ad": "Misafir", "Soyad": "Y", "Rol": "Hoca", "Saat": "09:00", "Tip": "Giriş", "Yontem": "Yüz"}]
        k = katilim.etkinlik_katilimi(self.E, self.K, h, tolerans_dk=5)
        self.assertEqual((k["beklenen"], k["gelen"], k["misafir"], k["gelmeyen"], k["gec"], k["qr"], k["oran"]),
                         (3, 2, 1, 1, 2, 1, 67))
        satir = {s["Kullanici_ID"]: s for s in k["satirlar"]}
        self.assertEqual((satir[1]["gec_dk"], satir[2]["gec_dk"]), (0, 20))
        self.assertFalse(satir[3]["geldi"])
        self.assertFalse(satir[9]["beklenen"])

    def test_devamsizlik(self):
        etk = [{"Etkinlik_ID": i, "Katilimci_Rol": "Öğrenci"} for i in (1, 2, 3, 4)] + \
              [{"Etkinlik_ID": 5, "Katilimci_Rol": "Hoca"}]
        h = [{"Kullanici_ID": 1, "Etkinlik_ID": e, "Tip": "Giriş"} for e in (1, 2, 3, 4)] + \
            [{"Kullanici_ID": 2, "Etkinlik_ID": 1, "Tip": "Giriş"}, {"Kullanici_ID": 2, "Etkinlik_ID": 1, "Tip": "Giriş"},
             {"Kullanici_ID": 2, "Etkinlik_ID": 5, "Tip": "Giriş"}, {"Kullanici_ID": 2, "Etkinlik_ID": 2, "Tip": "Çıkış"}]
        r = {s["Kullanici_ID"]: s for s in katilim.devamsizlik(etk, self.K, h)}
        self.assertEqual((r[1]["katildi"], r[1]["oran"]), (4, 100))
        self.assertEqual((r[2]["beklenen"], r[2]["katildi"], r[2]["katilmadi"], r[2]["oran"]), (4, 1, 3, 25))
        self.assertEqual(r[3]["oran"], 0)


class GocV2Testi(unittest.TestCase):
    def test_8_hafta_veritabani_yukseltilir(self):
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "v2.db"
            c = sqlite3.connect(yol)
            c.executescript("""
                CREATE TABLE KULLANICI (Kullanici_ID INTEGER PRIMARY KEY AUTOINCREMENT, Ad TEXT NOT NULL,
                    Soyad TEXT NOT NULL, Rol TEXT NOT NULL CHECK (Rol IN ('Öğrenci','Hoca','Personel')));
                CREATE TABLE YUZ_VEKTORU (Vektor_ID INTEGER PRIMARY KEY AUTOINCREMENT, Vektor_Verisi BLOB NOT NULL,
                    Kullanici_ID INTEGER NOT NULL UNIQUE REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE);
                CREATE TABLE YOKLAMA (Log_ID INTEGER PRIMARY KEY AUTOINCREMENT, Tarih TEXT NOT NULL, Saat TEXT NOT NULL,
                    Kullanici_ID INTEGER NOT NULL, Tip TEXT NOT NULL DEFAULT 'Giriş');
                INSERT INTO KULLANICI (Ad, Soyad, Rol) VALUES ('İsmail', 'Alp', 'Öğrenci');
                INSERT INTO YUZ_VEKTORU (Vektor_Verisi, Kullanici_ID) VALUES (zeroblob(1024), 1);
                INSERT INTO YOKLAMA (Tarih, Saat, Kullanici_ID, Tip) VALUES ('2026-11-24', '13:21', 1, 'Giriş');
                PRAGMA user_version = 2;""")
            c.commit(); c.close()
            db.veritabanini_olustur(yol)
            y = db.yoklamalari_listele(db_yolu=yol)[0]
            self.assertEqual((y["Tip"], y["Yontem"], y["Etkinlik_ID"]), ("Giriş", "Yüz", None))
            k = db.kullanicilari_listele(yol)[0]
            self.assertTrue(k["Yuz_Kayitli"])
            self.assertIsNone(k["Izin_Tarihi"])
            self.assertEqual(len(db.tum_yuz_vektorleri(yol)[0]), 1)
            db.etkinlik_ekle("Ders", "2026-11-30", "08:30", "10:00", db_yolu=yol)


class WebVeApi(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        t = self._csrf("/giris")
        self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": t})
        self.ali = db.kullanici_ekle("Ali", "Yılmaz", "Öğrenci", self.yol)
        bugun = date.today().isoformat()
        self.eid = db.etkinlik_ekle("Mesleki Çözümleme", bugun, "00:00", "23:59", "B-204", "Öğrenci", self.yol)

    def tearDown(self):
        self.gecici.cleanup()

    def _csrf(self, yol):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(yol).get_data(as_text=True)).group(1)

    def test_sayfalar(self):
        for yol in ("/", "/etkinlikler", f"/etkinlikler/{self.eid}", "/katilim", f"/kisiler/{self.ali}/kart",
                    f"/kisiler/{self.ali}/riza", f"/kisiler/{self.ali}/duzenle", "/kisiler", "/hareketler"):
            r = self.c.get(yol)
            self.assertEqual(r.status_code, 200, yol)
        self.assertIn("Mesleki Çözümleme", self.c.get("/").get_data(as_text=True))

    def test_qr_resmi_okunabilir(self):
        import cv2
        r = self.c.get(f"/kisiler/{self.ali}/qr.png")
        self.assertEqual(r.mimetype, "image/png")
        resim = cv2.imdecode(np.frombuffer(r.data, np.uint8), cv2.IMREAD_GRAYSCALE)
        icerik = cv2.QRCodeDetector().detectAndDecode(resim)[0]
        self.assertEqual(db.qr_ile_kullanici(icerik, self.yol)["Kullanici_ID"], self.ali)

    def test_etkinlik_ekle_ve_yoklama_listesi(self):
        t = self._csrf("/etkinlikler")
        r = self.c.post("/etkinlikler", data={"ad": "Seminer", "tarih": "2099-12-01", "baslangic": "13:00",
                                              "bitis": "14:00", "yer": "", "katilimci_rol": "", "csrf": t})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(db.etkinlikleri_listele(db_yolu=self.yol)), 2)
        self.assertIn("01.12.2099", self.c.get("/etkinlikler").get_data(as_text=True))
        db.hareket_ekle(self.ali, db_yolu=self.yol, yontem="QR")
        sayfa = self.c.get(f"/etkinlikler/{self.eid}").get_data(as_text=True)
        self.assertIn("Ali Yılmaz", sayfa)
        self.assertIn("Geldi", sayfa)

    def test_riza_geri_cekme(self):
        db.yuz_vektoru_kaydet(self.ali, np.random.rand(128), self.yol)
        self.c.post(f"/kisiler/{self.ali}/yuz-sil", data={"csrf": self._csrf("/kisiler")})
        self.assertIsNone(db.yuz_vektoru_getir(self.ali, self.yol))

    def test_api_qr_ve_etkinlik(self):
        db.ayar_kaydet("api_anahtari", "anahtar", self.yol)
        h = {"X-API-Key": "anahtar"}
        kod = config.QR_ONEK + db.qr_kodu_getir(self.ali, db_yolu=self.yol)
        r = self.c.post("/api/v1/hareketler", json={"qr": kod}, headers=h)
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.get_json()["yontem"], r.get_json()["etkinlik_id"]), ("QR", self.eid))
        self.assertEqual(self.c.post("/api/v1/hareketler", json={"qr": "AKILLIYOKLAMA:yok"}, headers=h).status_code, 404)
        k = self.c.get(f"/api/v1/etkinlikler/{self.eid}/katilim", headers=h).get_json()
        self.assertEqual((k["ozet"]["gelen"], k["ozet"]["oran"]), (1, 100))
        self.assertEqual(len(self.c.get("/api/v1/etkinlikler", headers=h).get_json()["etkinlikler"]), 1)


if __name__ == "__main__":
    unittest.main()
