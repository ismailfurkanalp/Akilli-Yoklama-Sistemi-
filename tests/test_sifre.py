import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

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
        self.assertEqual(self.yenile("demo", kod.lower().replace("-", " ")), ("yonetici", self.yid))
        self.assertTrue(db.yonetici_dogrula("demo", "yepyeni-sifre", self.yol))
        self.assertIsNone(db.yonetici_dogrula("demo", "demo-parola-1", self.yol))
        self.assertIsNone(self.yenile("demo", kod, "baska-sifre-1"))
        self.assertFalse(db.sifre_kodu_var_mi("yonetici", self.yid, self.yol))

    def test_yanlis_eksik_ya_da_baskasinin_kodu(self):
        y, k = db.sifre_kodu_olustur("yonetici", self.yid, self.yol), db.sifre_kodu_olustur("katilimci", self.kid, self.yol)
        for kimlik, kod in (("demo", ""), ("demo", k), ("05551112233", y), ("yok", y), ("05550000000", k), ("", k)):
            self.assertIsNone(self.yenile(kimlik, kod), (kimlik, kod))
        self.assertTrue(db.yonetici_dogrula("demo", "demo-parola-1", self.yol))
        self.assertEqual(self.yenile("0555 111 22 33", k), ("katilimci", self.kid))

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
        self.assertEqual(len([s for s in sonuc if s]), 1)


class Web(Temel):
    def setUp(self):
        super().setUp()
        self.c = create_app(self.yol, test=True).test_client()

    def _csrf(self, adres):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(adres).get_data(as_text=True)).group(1)

    def _gonder(self, kod, **ek):
        v = {"csrf": self._csrf("/sifremi-unuttum?adim=kod"), "kimlik": "demo", "kod": kod, "yeni": "yepyeni-sifre", "yeni2": "yepyeni-sifre"}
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


class KatilimciKurtarma(Temel):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.yol, test=True)
        self.kisi, self.yonetici = self.app.test_client(), self.app.test_client()

    @staticmethod
    def csrf(c, adres):
        return re.search(r'name="csrf" value="([^"]+)"', c.get(adres).get_data(as_text=True)).group(1)

    def gir(self, c, kimlik, sifre):
        c.post("/giris", data={"csrf": self.csrf(c, "/giris"), "kimlik": kimlik, "sifre": sifre})

    def yardim(self, telefon):
        s = self.kisi.post("/sifremi-unuttum/yardim", data={"csrf": self.csrf(self.kisi, "/sifremi-unuttum?adim=yardim"),
                                                            "kimlik": telefon}).get_data(as_text=True)
        no = re.search(r"Talep numaran</span><b>(\d{4})<", s)
        return no and no.group(1), s

    def onayla(self):
        r = self.yonetici.post(f"/kisiler/{self.kid}/sifre-kodu", data={"csrf": self.csrf(self.yonetici, "/ayarlar")})
        s = r.get_data(as_text=True)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        import base64, cv2
        resim = cv2.imdecode(np.frombuffer(base64.b64decode(re.search(r"base64,([^\"]+)", s).group(1)), np.uint8), 1)
        adres = cv2.QRCodeDetector().detectAndDecode(resim)[0]
        self.assertRegex(adres, r"^http://[^/]+/sifre-yenile/")
        return re.search(r'kod-goster buyuk">([^<]+)<', s).group(1), re.sub(r"^http://[^/]+", "", adres)

    def test_kayitta_kod_gosterilir_ve_kullanilir(self):
        c = self.kisi
        r = c.post("/hesap/kayit", data={"csrf": self.csrf(c, "/hesap/kayit"), "ad": "Can", "soyad": "Y", "telefon": "05559998877",
                                         "sifre": "ilk-sifrem", "sifre2": "ilk-sifrem", "aydinlatma": "1"})
        kod = re.search(r'id="kod">([^<]+)<', r.get_data(as_text=True)).group(1)
        self.assertEqual((r.headers["Cache-Control"], len(kod)), ("no-store", 14))
        c.post("/hesap/cikis", data={"csrf": self.csrf(c, "/hesap")})
        v = {"csrf": self.csrf(c, "/sifremi-unuttum?adim=kod"), "kimlik": "05559998877", "kod": kod, "yeni": "ikinci-sifre", "yeni2": "ikinci-sifre"}
        s = c.post("/sifremi-unuttum", data=v).get_data(as_text=True)
        yeni_kod = re.search(r'id="kod">([^<]+)<', s).group(1)
        self.assertNotEqual(yeni_kod, kod)
        self.assertEqual(c.get("/hesap").status_code, 200)
        self.assertIsNone(self.yenile("05559998877", kod, "baska-sifre"))
        self.assertEqual(self.yenile("05559998877", yeni_kod, "ucuncu-sifre")[0], "katilimci")

    def test_yardim_iste_onayla_qr_ile_yenile(self):
        eski = db.kurtarma_kodu_olustur(self.kid, self.yol)
        no, s = self.yardim("0555 111 22 33")
        self.gir(self.yonetici, "demo", "demo-parola-1")
        self.assertIn("1 şifre talebi bekliyor", self.yonetici.get("/").get_data(as_text=True))
        liste = self.yonetici.get("/sifre-talepleri").get_data(as_text=True)
        self.assertIn(f">{no}<", liste); self.assertIn("Ece K", liste)
        kod, yol = self.onayla()
        self.assertIn("Merhaba Ece", self.kisi.get(yol).get_data(as_text=True))
        self.assertIn("Merhaba Ece", self.kisi.get(yol).get_data(as_text=True))
        t = self.csrf(self.kisi, yol)
        self.assertIn("aynı değil", self.kisi.post(yol, data={"csrf": t, "yeni": "qr-sifresi-1", "yeni2": "farkli-sifre"}).get_data(as_text=True))
        s = self.kisi.post(yol, data={"csrf": t, "yeni": "qr-sifresi-1", "yeni2": "qr-sifresi-1"}).get_data(as_text=True)
        self.assertIn("Kurtarma kodun", s)
        self.assertEqual(self.kisi.get("/hesap").status_code, 200)
        self.assertTrue(db.hesap_dogrula("05551112233", "qr-sifresi-1", self.yol))
        self.assertIn("artık geçerli değil", self.kisi.get(yol).get_data(as_text=True))
        for k in (kod, eski):
            self.assertIsNone(self.yenile("05551112233", k))
        self.assertEqual(db.sifre_talepleri(self.yol), [])

    def test_qr_suresi_dolar_ve_yenisi_eskisini_siler(self):
        self.gir(self.yonetici, "demo", "demo-parola-1")
        ilk, ikinci = self.onayla()[1], self.onayla()[1]
        self.assertIn("artık geçerli değil", self.kisi.get(ilk).get_data(as_text=True))
        with db.baglanti(self.yol) as c:
            c.execute("UPDATE SIFRE_KODU SET Bitis = '2020-01-01 10:00'")
        self.assertIn("artık geçerli değil", self.kisi.get(ikinci).get_data(as_text=True))
        self.assertIsNone(db.baglantiyla_sifre_yenile(ikinci.rsplit("/", 1)[1], "yepyeni-sifre", self.yol))

    def test_kayitsiz_numara_belli_edilmez(self):
        no, s = self.yardim("05550000001")
        self.assertTrue(no)
        self.assertEqual(db.sifre_talepleri(self.yol), [])
        no2, s2 = self.yardim("05551112233")
        self.assertEqual(s.replace(no, "X"), s2.replace(no2, "X"))
        self.assertEqual([t["Talep_No"] for t in db.sifre_talepleri(self.yol)], [no2])

    def test_talep_reddedilir_eskiyen_duser_ve_sinirlanir(self):
        self.yardim("05551112233")
        self.gir(self.yonetici, "demo", "demo-parola-1")
        self.yonetici.post(f"/sifre-talepleri/{self.kid}/sil", data={"csrf": self.csrf(self.yonetici, "/ayarlar")})
        self.assertEqual(db.sifre_talepleri(self.yol), [])
        self.yardim("05551112233")
        with db.baglanti(self.yol) as c:
            c.execute("UPDATE SIFRE_TALEBI SET Zaman = '2020-01-01 10:00'")
        self.assertEqual(db.sifre_talepleri(self.yol), [])
        for _ in range(12):
            no, s = self.yardim("05551112233")
        self.assertIsNone(no); self.assertIn("çok fazla talep", s)

    def test_yetkisiz_erisim(self):
        self.assertEqual(self.kisi.get("/sifre-talepleri").status_code, 302)
        self.gir(self.kisi, "05551112233", "ornek-sifre")
        s = self.kisi.post("/hesap/kurtarma", data={"csrf": self.csrf(self.kisi, "/hesap"), "sifre": "yanlis"}, follow_redirects=True)
        self.assertIn("Şifre hatalı", s.get_data(as_text=True))
        self.assertFalse(db.kurtarma_var_mi(self.kid, self.yol))
        s = self.kisi.post("/hesap/kurtarma", data={"csrf": self.csrf(self.kisi, "/hesap"), "sifre": "ornek-sifre"})
        self.assertIn('id="kod"', s.get_data(as_text=True))

    def test_onceki_surum_yukseltilir_yonetici_kodu_kalir(self):
        kod = db.sifre_kodu_olustur("yonetici", self.yid, self.yol)
        with db.baglanti(self.yol) as c:
            c.execute("ALTER TABLE SIFRE_KODU DROP COLUMN Baglanti_Ozeti"); c.execute("DROP TABLE KURTARMA_KODU"); c.execute("DROP TABLE SIFRE_TALEBI")
        db.veritabanini_olustur(self.yol)
        db.sifre_baglantisi_olustur(self.kid, self.yol)
        self.assertEqual(self.yenile("demo", kod), ("yonetici", self.yid))


if __name__ == "__main__":
    unittest.main()
