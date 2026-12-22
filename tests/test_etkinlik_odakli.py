import re
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from src import config, database as db, katilim
from src.web import create_app


def z(metin):
    return datetime.strptime(metin, "%Y-%m-%d %H:%M")


class Temel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)

    def tearDown(self):
        self.gecici.cleanup()


class SeriVeListe(Temel):
    def test_haftalik_kurs_serisi(self):
        eid = db.etkinlik_ekle("Python Atölyesi", "2099-01-05", "18:00", "20:00", db_yolu=self.yol,
                               tur="Atölye", kapasite=20, kayit_acik=True, tekrar=4)
        e = db.etkinlik_getir(eid, self.yol)
        seri = db.etkinlik_serisi(e["Kayit_Kodu"], self.yol)
        self.assertEqual([s["Tarih"] for s in seri], ["2099-01-05", "2099-01-12", "2099-01-19", "2099-01-26"])
        self.assertTrue(all(s["Kayit_Acik"] and s["Kapasite"] == 20 for s in seri))

    def test_gecersiz_tur_ve_kapasite(self):
        for kw in ({"tur": "Maç"}, {"kapasite": 0}, {"kapasite": "on"}, {"tekrar": 99}):
            with self.assertRaises(ValueError, msg=kw):
                db.etkinlik_ekle("X", "2099-01-05", "10:00", "11:00", db_yolu=self.yol, **{"tur": "Konser", **kw})

    def test_liste_varsa_yalnizca_listedekiler_beklenir(self):
        ali = db.kullanici_ekle("Ali", "Y", "Katılımcı", self.yol)
        db.kullanici_ekle("Veli", "Y", "Katılımcı", self.yol)
        eid = db.etkinlik_ekle("Konser", "2099-01-05", "20:00", "22:00", db_yolu=self.yol, tur="Konser")
        self.assertEqual(len(db.etkinlik_beklenenler(db.etkinlik_getir(eid, self.yol), self.yol)), 2)
        self.assertTrue(db.katilimci_ekle(eid, ali, db_yolu=self.yol))
        self.assertFalse(db.katilimci_ekle(eid, ali, db_yolu=self.yol))
        e = db.etkinlik_getir(eid, self.yol)
        self.assertEqual([k["Kullanici_ID"] for k in db.etkinlik_beklenenler(e, self.yol)], [ali])
        self.assertTrue(db.katilimci_sil(eid, ali, self.yol))

    def test_kayitli_olmayan_giris_isaretlenir(self):
        ali = db.kullanici_ekle("Ali", "Y", "Katılımcı", self.yol)
        veli = db.kullanici_ekle("Veli", "Y", "Katılımcı", self.yol)
        eid = db.etkinlik_ekle("Seminer", "2026-12-10", "13:00", "15:00", db_yolu=self.yol, tur="Seminer")
        db.katilimci_ekle(eid, ali, db_yolu=self.yol)
        l1, _ = db.hareket_ekle(ali, z("2026-12-10 13:05"), db_yolu=self.yol)
        l2, _ = db.hareket_ekle(veli, z("2026-12-10 13:06"), db_yolu=self.yol)
        self.assertTrue(db.hareket_ayrintisi(l1, self.yol)["kayitli"])
        self.assertFalse(db.hareket_ayrintisi(l2, self.yol)["kayitli"])
        l3, _ = db.hareket_ekle(ali, z("2026-12-10 18:00"), db_yolu=self.yol)
        self.assertIsNone(db.hareket_ayrintisi(l3, self.yol)["kayitli"])


class OnlineKayitVeDoluluk(Temel):
    def setUp(self):
        super().setUp()
        self.eid = db.etkinlik_ekle("Yapay Zekâ Semineri", "2099-03-01", "13:30", "15:00", "Salon A",
                                    db_yolu=self.yol, tur="Seminer", kapasite=2, kayit_acik=True)
        self.kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]

    def test_kayit_qr_ve_kontenjan(self):
        kid, qr = db.online_kayit(self.kod, "Ayşe", "Demir", self.yol)
        self.assertEqual(db.kullanici_getir(kid, self.yol)["Rol"], "Katılımcı")
        self.assertEqual(db.qr_ile_kullanici(config.QR_ONEK + qr, self.yol)["Kullanici_ID"], kid)
        db.online_kayit(self.kod, "Can", "Kaya", self.yol)
        with self.assertRaisesRegex(ValueError, "kontenjan"):
            db.online_kayit(self.kod, "Ece", "Su", self.yol)
        self.assertEqual(db.etkinlik_getir(self.eid, self.yol)["Kayitli"], 2)

    def test_kapali_kayit_ve_bos_ad(self):
        with self.assertRaises(ValueError):
            db.online_kayit(self.kod, " ", "Demir", self.yol)
        db.etkinlik_kayit_ayarla(self.eid, False, self.yol)
        with self.assertRaisesRegex(ValueError, "kapalı"):
            db.online_kayit(self.kod, "Ayşe", "Demir", self.yol)

    def test_doluluk(self):
        e = db.etkinlik_getir(self.eid, self.yol)
        a = db.kullanici_ekle("A", "A", "Katılımcı", self.yol)
        b = db.kullanici_ekle("B", "B", "Katılımcı", self.yol)
        db.hareket_ekle(a, z("2099-03-01 13:25"), db_yolu=self.yol)
        db.hareket_ekle(b, z("2099-03-01 13:28"), db_yolu=self.yol)
        self.assertEqual(katilim.doluluk(e, len(db.etkinlik_icerdekiler(self.eid, self.yol)))["durum"], "Dolu")
        db.hareket_ekle(a, z("2099-03-01 14:00"), db_yolu=self.yol)
        d = katilim.doluluk(e, len(db.etkinlik_icerdekiler(self.eid, self.yol)))
        self.assertEqual((d["icerde"], d["oran"], d["durum"]), (1, 50, "Boş yer var"))
        self.assertIsNone(katilim.doluluk({"Kapasite": None}, 5)["durum"])


class Goc(unittest.TestCase):
    def test_9_hafta_veritabani_yukseltilir(self):
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "v3.db"
            c = sqlite3.connect(yol)
            c.executescript("""
                PRAGMA foreign_keys = ON;
                CREATE TABLE KULLANICI (Kullanici_ID INTEGER PRIMARY KEY AUTOINCREMENT, Ad TEXT NOT NULL,
                    Soyad TEXT NOT NULL, Rol TEXT NOT NULL CHECK (Rol IN ('Öğrenci','Hoca','Personel')));
                CREATE TABLE YUZ_VEKTORU (Vektor_ID INTEGER PRIMARY KEY AUTOINCREMENT, Vektor_Verisi BLOB NOT NULL,
                    Kullanici_ID INTEGER NOT NULL UNIQUE, Izin_Tarihi TEXT,
                    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE);
                CREATE TABLE ETKINLIK (Etkinlik_ID INTEGER PRIMARY KEY AUTOINCREMENT, Ad TEXT NOT NULL, Tarih TEXT NOT NULL,
                    Baslangic TEXT NOT NULL, Bitis TEXT NOT NULL, Yer TEXT, Katilimci_Rol TEXT
                    CHECK (Katilimci_Rol IS NULL OR Katilimci_Rol IN ('Öğrenci', 'Hoca', 'Personel')));
                CREATE TABLE YOKLAMA (Log_ID INTEGER PRIMARY KEY AUTOINCREMENT, Tarih TEXT NOT NULL, Saat TEXT NOT NULL,
                    Kullanici_ID INTEGER NOT NULL, Tip TEXT NOT NULL DEFAULT 'Giriş', Etkinlik_ID INTEGER,
                    Yontem TEXT NOT NULL DEFAULT 'Yüz',
                    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE,
                    FOREIGN KEY (Etkinlik_ID) REFERENCES ETKINLIK(Etkinlik_ID) ON DELETE SET NULL);
                INSERT INTO KULLANICI (Ad, Soyad, Rol) VALUES ('İsmail', 'Alp', 'Öğrenci');
                INSERT INTO YUZ_VEKTORU (Vektor_Verisi, Kullanici_ID) VALUES (zeroblob(1024), 1);
                INSERT INTO ETKINLIK (Ad, Tarih, Baslangic, Bitis, Katilimci_Rol) VALUES ('Ders', '2026-11-30', '08:30', '10:20', 'Öğrenci');
                INSERT INTO YOKLAMA (Tarih, Saat, Kullanici_ID, Etkinlik_ID) VALUES ('2026-11-30', '08:31', 1, 1);
                PRAGMA user_version = 3;""")
            c.commit(); c.close()
            db.veritabanini_olustur(yol)
            db.veritabanini_olustur(yol)
            self.assertEqual(len(db.tum_yuz_vektorleri(yol)[0]), 1)
            h = db.yoklamalari_listele(db_yolu=yol)[0]
            self.assertEqual((h["Ad"], h["Etkinlik_Ad"]), ("İsmail", "Ders"))
            self.assertEqual(db.etkinlik_getir(1, yol)["Tur"], "Ders")
            db.kullanici_ekle("Ayşe", "Demir", "Katılımcı", yol)
            db.etkinlik_ekle("Konser", "2099-01-01", "20:00", "22:00", katilimci_rol="Katılımcı", db_yolu=yol, tur="Konser")
            db.kullanici_sil(1, yol)
            self.assertEqual(db.yoklamalari_listele(db_yolu=yol), [])
            self.assertEqual(len(db.tum_yuz_vektorleri(yol)[0]), 0)


class Web(Temel):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        bugun = date.today().isoformat()
        self.eid = db.etkinlik_ekle("Bahar Konseri", bugun, "00:00", "23:59", "Amfi", db_yolu=self.yol,
                                    tur="Konser", kapasite=50, kayit_acik=True)
        self.kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]

    def _csrf(self, yol):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(yol).get_data(as_text=True)).group(1)

    def _gir(self):
        self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": self._csrf("/giris")})

    def test_online_form_girissiz_calisir(self):
        sayfa = self.c.get(f"/kayit/{self.kod}").get_data(as_text=True)
        self.assertIn("Bahar Konseri", sayfa)
        t = self._csrf(f"/kayit/{self.kod}")
        r = self.c.post(f"/kayit/{self.kod}", data={"ad": "Ayşe", "soyad": "Demir", "csrf": t})
        self.assertIn("aydınlatma", r.get_data(as_text=True))
        r = self.c.post(f"/kayit/{self.kod}", data={"ad": "Ayşe", "soyad": "Demir", "aydinlatma": "1", "csrf": t})
        self.assertIn("Kaydınız alındı", r.get_data(as_text=True))
        self.assertIn("data:image/png;base64,", r.get_data(as_text=True))
        self.assertEqual(db.etkinlik_getir(self.eid, self.yol)["Kayitli"], 1)
        r = self.c.post(f"/kayit/{self.kod}", data={"ad": "Bot", "soyad": "X", "aydinlatma": "1",
                                                    "web_sitesi": "spam", "csrf": t})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.c.get("/kayit/yok-boyle-kod").status_code, 404)

    def test_panel_sayfalari_ve_kapi(self):
        self._gir()
        for yol in (f"/etkinlikler/{self.eid}", "/etkinlikler", "/kapi", "/", "/katilim"):
            self.assertEqual(self.c.get(yol).status_code, 200, yol)
        self.assertEqual(self.c.get(f"/etkinlikler/{self.eid}/kayit-qr.png").mimetype, "image/png")
        d = self.c.get("/kapi/durum?son=0").get_json()
        self.assertEqual((d["etkinlik"]["ad"], d["etkinlik"]["doluluk"]["kapasite"]), ("Bahar Konseri", 50))
        self.assertIsNone(d["olay"])
        kid, _ = db.online_kayit(self.kod, "Ayşe", "Demir", self.yol)
        db.hareket_ekle(kid, db_yolu=self.yol, yontem="QR")
        d2 = self.c.get(f"/kapi/durum?son={d['son']}").get_json()
        self.assertEqual((d2["olay"]["ad"], d2["olay"]["kayitli"], d2["etkinlik"]["doluluk"]["icerde"]), ("Ayşe", True, 1))
        self.assertIsNone(self.c.get(f"/kapi/durum?son={d2['son']}").get_json()["olay"])

    def test_kapi_girissiz_kapali(self):
        self.assertEqual(self.c.get("/kapi/durum").status_code, 302)

    def test_panelden_seri_ekleme_ve_katilimci(self):
        self._gir()
        t = self._csrf("/etkinlikler")
        self.c.post("/etkinlikler", data={"ad": "Excel Kursu", "tur": "Kurs", "tarih": "2099-02-02", "baslangic": "19:00",
                                          "bitis": "21:00", "kapasite": "15", "tekrar": "3", "kayit_acik": "1", "csrf": t})
        self.assertEqual(len([e for e in db.etkinlikleri_listele(db_yolu=self.yol) if e["Ad"] == "Excel Kursu"]), 3)
        kisi = db.kullanici_ekle("Can", "Kaya", "Katılımcı", self.yol)
        self.c.post(f"/etkinlikler/{self.eid}/katilimci", data={"kisi": kisi, "csrf": t})
        self.assertEqual([k["Kullanici_ID"] for k in db.katilimcilar(self.eid, self.yol)], [kisi])
        self.c.post(f"/etkinlikler/{self.eid}/kayit", data={"acik": "0", "csrf": t})
        self.assertFalse(db.etkinlik_getir(self.eid, self.yol)["Kayit_Acik"])


if __name__ == "__main__":
    unittest.main()
