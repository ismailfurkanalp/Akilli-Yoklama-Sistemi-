import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from src import config, database as db, mesai


def z(metin):
    return datetime.strptime(metin, "%Y-%m-%d %H:%M")


class HareketTestleri(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)
        self.ali = db.kullanici_ekle("Ali", "Yılmaz", "Personel", self.yol)

    def tearDown(self):
        self.gecici.cleanup()

    def ekle(self, metin, tip=None, kontrol=True):
        return db.hareket_ekle(self.ali, z(metin), tip, bekleme_kontrol=kontrol, db_yolu=self.yol)

    def test_otomatik_sira_giris_cikis(self):
        self.assertEqual(self.ekle("2026-11-30 08:20")[1], "Giriş")
        self.assertEqual(self.ekle("2026-11-30 12:00")[1], "Çıkış")
        self.assertEqual(self.ekle("2026-11-30 13:00")[1], "Giriş")
        self.assertEqual(self.ekle("2026-11-30 17:40")[1], "Çıkış")

    def test_bekleme_suresinde_kayit_yok(self):
        self.ekle("2026-11-30 08:20")
        self.assertIsNone(self.ekle("2026-11-30 08:25"))
        self.assertEqual(len(db.yoklamalari_listele(db_yolu=self.yol)), 1)

    def test_cikisi_unutan_ertesi_gun_giris_yapar(self):
        self.ekle("2026-11-30 08:20")
        self.assertEqual(self.ekle("2026-12-01 08:15")[1], "Giriş")

    def test_gece_vardiyasi_gun_degisse_de_cikis(self):
        self.ekle("2026-11-30 22:00")
        self.assertEqual(self.ekle("2026-12-01 06:05")[1], "Çıkış")

    def test_sabit_mod_ve_gecersiz_tip(self):
        self.assertEqual(self.ekle("2026-11-30 08:20", "Çıkış")[1], "Çıkış")
        with self.assertRaises(ValueError):
            self.ekle("2026-11-30 09:00", "Mola")

    def test_icerdekiler(self):
        ayse = db.kullanici_ekle("Ayşe", "Demir", "Personel", self.yol)
        self.ekle("2026-11-30 08:20")
        db.hareket_ekle(ayse, z("2026-11-30 08:25"), db_yolu=self.yol)
        db.hareket_ekle(ayse, z("2026-11-30 12:00"), db_yolu=self.yol)
        icerde = db.icerdekiler(z("2026-11-30 12:30"), db_yolu=self.yol)
        self.assertEqual([k["Kullanici_ID"] for k in icerde], [self.ali])
        self.assertEqual(db.icerdekiler(z("2026-12-01 09:00"), db_yolu=self.yol), [])

    def test_elle_gecmise_kayit(self):
        self.ekle("2026-11-30 08:20")
        self.ekle("2026-11-30 17:30")
        self.assertEqual(self.ekle("2026-11-30 12:00", "Çıkış", kontrol=False)[1], "Çıkış")
        self.assertEqual(len(db.yoklamalari_listele(tarih="2026-11-30", db_yolu=self.yol)), 3)


class GocTesti(unittest.TestCase):
    def test_eski_veritabani_veri_kaybetmeden_yukseltilir(self):
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "eski.db"
            conn = sqlite3.connect(yol)
            conn.executescript("""
                CREATE TABLE KULLANICI (Kullanici_ID INTEGER PRIMARY KEY AUTOINCREMENT, Ad TEXT NOT NULL,
                    Soyad TEXT NOT NULL, Rol TEXT NOT NULL CHECK (Rol IN ('Öğrenci','Hoca','Personel')));
                CREATE TABLE YOKLAMA (Log_ID INTEGER PRIMARY KEY AUTOINCREMENT, Tarih TEXT NOT NULL,
                    Saat TEXT NOT NULL, Kullanici_ID INTEGER NOT NULL);
                INSERT INTO KULLANICI (Ad, Soyad, Rol) VALUES ('İsmail', 'Alp', 'Öğrenci');
                INSERT INTO YOKLAMA (Tarih, Saat, Kullanici_ID) VALUES ('2026-11-24', '13:21', 1);""")
            conn.commit(); conn.close()

            db.veritabanini_olustur(yol)
            db.veritabanini_olustur(yol)
            kayit = db.yoklamalari_listele(db_yolu=yol)
            self.assertEqual(len(kayit), 1)
            self.assertEqual(kayit[0]["Tip"], "Giriş")
            self.assertEqual(db.ayarlar(yol)["tolerans_dk"], config.VARSAYILAN_AYARLAR["tolerans_dk"])
            with db.baglanti(yol) as c:
                self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db.SEMA_SURUMU)


class YoneticiTestleri(unittest.TestCase):
    def test_sifre_ozet_olarak_saklanir_ve_dogrulanir(self):
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "t.db"
            db.veritabanini_olustur(yol)
            self.assertFalse(db.yonetici_var_mi(yol))
            db.yonetici_ekle("admin", "gizli1234", yol)
            with db.baglanti(yol) as c:
                self.assertNotIn("gizli1234", c.execute("SELECT Sifre_Ozeti FROM YONETICI").fetchone()[0])
            self.assertIsNotNone(db.yonetici_dogrula("admin", "gizli1234", yol))
            self.assertIsNone(db.yonetici_dogrula("admin", "yanlis", yol))
            with self.assertRaises(ValueError):
                db.yonetici_ekle("admin", "baskasifre", yol)
            with self.assertRaises(ValueError):
                db.yonetici_ekle("kisa", "123", yol)


class YardimciTestleri(unittest.TestCase):
    def test_sure_metni(self):
        self.assertEqual([mesai.sure_metni(x) for x in (None, 45, 60, 495)], ["—", "45 dk", "1 sa", "8 sa 15 dk"])


if __name__ == "__main__":
    unittest.main()
