import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from src import database as db
from src.web import create_app


class Temel(unittest.TestCase):
    def setUp(self):
        self.klasor = tempfile.TemporaryDirectory()
        self.addCleanup(self.klasor.cleanup)
        self.yol = Path(self.klasor.name) / "t.db"
        db.veritabanini_olustur(self.yol)
        self.yid = db.yonetici_ekle("demo", "demo-parola-1", self.yol)
        self.kid = db.hesap_olustur("Ece", "K", "05551112233", "ornek-sifre", self.yol)

    def yenile(self, kimlik, kod, yeni="yepyeni-sifre"):
        return db.kodla_sifre_yenile(kimlik, kod, yeni, self.yol)


class Kodlar(Temel):
    def test_yonetici_kurtarma_kodu_bir_kez(self):
        kod = db.sifre_kodu_olustur("yonetici", self.yid, self.yol)
        self.assertRegex(kod, r"^([A-HJ-NP-Z2-9]{4}-){3}[A-HJ-NP-Z2-9]{4}$")
        with db.baglanti(self.yol) as c:
            self.assertNotIn(kod.replace("-", ""), str([tuple(r) for r in c.execute("SELECT * FROM SIFRE_KODU")]))
        with self.assertRaises(ValueError):
            self.yenile("demo", kod, "kisa")
        self.assertEqual(self.yenile("demo", kod.lower().replace("-", " ")), "yonetici")
        self.assertTrue(db.yonetici_dogrula("demo", "yepyeni-sifre", self.yol))
        self.assertIsNone(db.yonetici_dogrula("demo", "demo-parola-1", self.yol))
        self.assertIsNone(self.yenile("demo", kod, "baska-sifre-1"))
        self.assertFalse(db.sifre_kodu_var_mi("yonetici", self.yid, self.yol))

    def test_yanlis_eksik_ya_da_baskasinin_kodu(self):
        y, k = db.sifre_kodu_olustur("yonetici", self.yid, self.yol), db.sifre_kodu_olustur("katilimci", self.kid, self.yol)
        for kimlik, kod in (("demo", ""), ("demo", k), ("05551112233", y), ("yok", y), ("05550000000", k), ("", k)):
            self.assertIsNone(self.yenile(kimlik, kod), (kimlik, kod))
        self.assertTrue(db.yonetici_dogrula("demo", "demo-parola-1", self.yol))
        self.assertEqual(self.yenile("0555 111 22 33", k), "katilimci")

    def test_katilimci_kodunun_suresi_dolar_ve_yenisi_eskisini_siler(self):
        eski = db.sifre_kodu_olustur("katilimci", self.kid, self.yol)
        yeni = db.sifre_kodu_olustur("katilimci", self.kid, self.yol)
        self.assertIsNone(self.yenile("05551112233", eski))
        with db.baglanti(self.yol) as c:
            c.execute("UPDATE SIFRE_KODU SET Bitis = ?", ((datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M"),))
        self.assertIsNone(self.yenile("05551112233", yeni))

    def test_hesabi_olmayana_kod_verilmez_silinenin_kodu_kalmaz(self):
        with self.assertRaises(ValueError):
            db.sifre_kodu_olustur("katilimci", db.kullanici_ekle("A", "B", "Katılımcı", self.yol), self.yol)
        db.sifre_kodu_olustur("katilimci", self.kid, self.yol)
        db.kullanici_sil(self.kid, self.yol)
        self.assertFalse(db.sifre_kodu_var_mi("katilimci", self.kid, self.yol))

    def test_ayni_anda_iki_kullanim(self):
        kod, bariyer, sonuc = db.sifre_kodu_olustur("yonetici", self.yid, self.yol), threading.Barrier(4), []

        def dene(i):
            bariyer.wait(); sonuc.append(self.yenile("demo", kod, f"yeni-sifre-{i}"))
        isler = [threading.Thread(target=dene, args=(i,)) for i in range(4)]
        [t.start() for t in isler]; [t.join() for t in isler]
        self.assertEqual(sonuc.count("yonetici"), 1)


class Web(Temel):
    def setUp(self):
        super().setUp()
        self.c = create_app(self.yol, test=True).test_client()

    def _csrf(self, adres):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(adres).get_data(as_text=True)).group(1)

    def _gonder(self, kod, **ek):
        v = {"csrf": self._csrf("/sifremi-unuttum"), "kimlik": "demo", "kod": kod, "yeni": "yepyeni-sifre", "yeni2": "yepyeni-sifre"}
        return self.c.post("/sifremi-unuttum", data=v | ek, follow_redirects=True).get_data(as_text=True)

    def test_yonetici_bastan_sona(self):
        self.assertIn("/sifremi-unuttum", self.c.get("/giris").get_data(as_text=True))
        self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "demo", "sifre": "demo-parola-1"})
        self.assertIn("Henüz kurtarma kodun yok", self.c.get("/ayarlar").get_data(as_text=True))
        s = self.c.post("/ayarlar", data={"csrf": self._csrf("/ayarlar"), "islem": "kurtarma", "sifre": "yanlis"}, follow_redirects=True)
        self.assertNotIn("kod-goster\">", s.get_data(as_text=True))
        self.assertFalse(db.sifre_kodu_var_mi("yonetici", self.yid, self.yol))
        r = self.c.post("/ayarlar", data={"csrf": self._csrf("/ayarlar"), "islem": "kurtarma", "sifre": "demo-parola-1"})
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        kod = re.search(r'kod-goster">([A-Z0-9-]+)<', r.get_data(as_text=True)).group(1)
        self.assertNotIn(kod, self.c.get("/ayarlar").get_data(as_text=True))
        self.c.post("/cikis", data={"csrf": self._csrf("/ayarlar")})
        self.assertIn("aynı değil", self._gonder(kod, yeni2="baska-sifre"))
        self.assertIn("Şifren değişti", self._gonder(kod))
        self.assertTrue(db.yonetici_dogrula("demo", "yepyeni-sifre", self.yol))

    def test_deneme_yanilma_kilitlenir(self):
        kod = db.sifre_kodu_olustur("yonetici", self.yid, self.yol)
        for _ in range(12):
            s = self._gonder("AAAA-BBBB-CCCC-DDDD")
        self.assertIn("Çok fazla hatalı deneme", s)
        self.assertIn("Çok fazla hatalı deneme", self._gonder(kod))
        self.assertTrue(db.yonetici_dogrula("demo", "demo-parola-1", self.yol))

    def test_giris_yapmadan_kod_uretilemez(self):
        self.assertEqual(self.c.post(f"/kisiler/{self.kid}/sifre-kodu", data={"csrf": self._csrf("/giris")}).status_code, 302)
        self.assertFalse(db.sifre_kodu_var_mi("katilimci", self.kid, self.yol))


if __name__ == "__main__":
    unittest.main()
