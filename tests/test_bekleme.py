import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from src import database as db, kapi
from src.web import create_app


def gun(n=0):
    return (datetime.now() + timedelta(days=n)).strftime("%Y-%m-%d")


class Temel(unittest.TestCase):
    def setUp(self):
        self.klasor = tempfile.TemporaryDirectory()
        self.addCleanup(self.klasor.cleanup)
        self.yol = Path(self.klasor.name) / "t.db"
        db.veritabanini_olustur(self.yol)
        db.yonetici_ekle("demo", "demo-parola-1", self.yol)
        self.eid = self.etkinlik(kapasite=1)
        self.kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]
        self.ali, self.veli, self.ayse = (self.hesap(a, i) for i, a in enumerate(("Ali", "Veli", "Ayşe")))
        db.hesapla_kayit(self.kod, self.ali, db_yolu=self.yol)

    def etkinlik(self, ad="Konser", **ek):
        ek = {"tarih": gun(3), "baslangic": "20:00", "bitis": "22:00", "kayit_acik": True} | ek
        return db.etkinlik_ekle(ad, ek.pop("tarih"), ek.pop("baslangic"), ek.pop("bitis"), db_yolu=self.yol, **ek)

    def hesap(self, ad, i):
        return db.hesap_olustur(ad, "K", f"0555111223{i}", "ornek-sifre", self.yol)

    def listede(self, eid=None):
        return {k["Ad"] for k in db.katilimcilar(eid or self.eid, self.yol)}

    def bekleyen(self, kod=None):
        return [b["Ad"] for b in db.bekleme_listesi(kod or self.kod, self.yol)]

    def bekle(self, *kisiler):
        return [db.beklemeye_ekle(self.kod, k, db_yolu=self.yol) for k in kisiler]


class Iptal(Temel):
    def test_yer_bosalir_ve_yeniden_alinabilir(self):
        db.bilet_iptal(self.eid, self.ali, self.yol)
        self.assertEqual(self.listede(), set())
        db.hesapla_kayit(self.kod, self.ali, db_yolu=self.yol)
        self.assertEqual(self.listede(), {"Ali"})

    def test_iptal_edilen_bilet_kapidan_gecmez(self):
        db.bilet_iptal(self.eid, self.ali, self.yol)
        db.hesapla_kayit(self.kod, self.veli, db_yolu=self.yol)
        s = kapi.gecis(db.kullanici_getir(self.ali, self.yol), "QR", db_yolu=self.yol, etkinlik_id=self.eid, erken=True)
        self.assertEqual(s["durum"], "biletsiz")

    def test_baslamis_ya_da_giris_yapilmis_bilet_iptal_edilemez(self):
        suren = self.etkinlik("Süren", tarih=gun(), baslangic="00:00", bitis="23:59")
        db.katilimci_ekle(suren, self.ali, db_yolu=self.yol)
        db.hareket_ekle(self.ali, tip="Giriş", bekleme_kontrol=False, db_yolu=self.yol, etkinlik_id=self.eid)
        for eid in (suren, self.eid):
            with self.assertRaisesRegex(ValueError, "iptal edilemez"):
                db.bilet_iptal(eid, self.ali, self.yol)
        with self.assertRaises(ValueError):
            db.bilet_iptal(self.eid, self.veli, self.yol)
        self.assertEqual(self.listede(), {"Ali"})

    def test_kursta_kalan_butun_oturumlar_birakilir(self):
        ilk = self.etkinlik("Kurs", kapasite=5, tekrar=3)
        kod = db.etkinlik_getir(ilk, self.yol)["Kayit_Kodu"]
        db.hesapla_kayit(kod, self.ali, db_yolu=self.yol)
        self.assertEqual(db.bilet_iptal(ilk, self.ali, self.yol), 3)
        self.assertEqual([e["Kayitli"] for e in db.etkinlik_serisi(kod, self.yol)], [0, 0, 0])
        self.assertEqual(self.listede(), {"Ali"})


class Bekleme(Temel):
    def test_sirayla_yerlesir(self):
        self.assertEqual(self.bekle(self.veli, self.ayse, self.veli), [1, 2, 1])
        db.bilet_iptal(self.eid, self.ali, self.yol)
        self.assertEqual((self.listede(), self.bekleyen()), ({"Veli"}, ["Ayşe"]))
        self.assertEqual(db.yeni_yerlesenler(self.veli, self.yol), ["Konser"])
        self.assertEqual(db.yeni_yerlesenler(self.veli, self.yol), [])
        db.bilet_iptal(self.eid, self.veli, self.yol)
        self.assertEqual((self.listede(), self.bekleyen()), ({"Ayşe"}, []))

    def test_yer_varken_ya_da_bileti_olan_siraya_giremez(self):
        with self.assertRaisesRegex(ValueError, "zaten"):
            self.bekle(self.ali)
        db.bilet_iptal(self.eid, self.ali, self.yol)
        with self.assertRaisesRegex(ValueError, "Yer açıldı"):
            self.bekle(self.veli)

    def test_yer_acan_diger_islemler(self):
        self.bekle(self.veli)
        db.katilimci_sil(self.eid, self.ali, self.yol)
        self.assertEqual(self.listede(), {"Veli"})
        self.bekle(self.ayse)
        db.kullanici_sil(self.veli, self.yol)
        self.assertEqual(self.listede(), {"Ayşe"})
        self.bekle(self.ali)
        db.etkinlik_guncelle(self.eid, "Konser", gun(3), "20:00", "22:00", db_yolu=self.yol, kapasite=2)
        self.assertEqual(self.listede(), {"Ayşe", "Ali"})

    def test_kayit_kapaliyken_sira_ilerlemez(self):
        self.bekle(self.veli)
        db.etkinlik_kayit_ayarla(self.eid, False, self.yol)
        db.bilet_iptal(self.eid, self.ali, self.yol)
        self.assertEqual((self.listede(), self.bekleyen()), (set(), ["Veli"]))
        db.etkinlik_kayit_ayarla(self.eid, True, self.yol)
        self.assertEqual((self.listede(), self.bekleyen()), ({"Veli"}, []))

    def test_listeden_cikan_ve_elle_eklenen(self):
        self.bekle(self.veli, self.ayse)
        self.assertTrue(db.beklemeden_cik(self.kod, self.veli, self.yol))
        db.katilimci_ekle(self.eid, self.ayse, db_yolu=self.yol)
        self.assertEqual((self.bekleyen(), self.listede()), ([], {"Ali", "Ayşe"}))
        db.bilet_iptal(self.eid, self.ali, self.yol)
        self.assertEqual(self.listede(), {"Ayşe"})

    def test_etkinlik_silinince_liste_kalmaz(self):
        self.bekle(self.veli)
        db.etkinlik_sil(self.eid, self.yol)
        self.assertEqual((self.bekleyen(), db.kisinin_beklemeleri(self.veli, self.yol)), ([], []))

    def test_iptal_aninda_araya_giren_olmaz(self):
        for _ in range(5):
            for k in (self.ali, self.veli, self.ayse):
                db.katilimci_sil(self.eid, k, self.yol); db.beklemeden_cik(self.kod, k, self.yol)
            db.hesapla_kayit(self.kod, self.ali, db_yolu=self.yol)
            self.bekle(self.veli)
            bariyer = threading.Barrier(2)

            def kap():
                bariyer.wait()
                for _ in range(15):
                    try:
                        db.hesapla_kayit(self.kod, self.ayse, db_yolu=self.yol)
                    except ValueError:
                        pass

            def birak():
                bariyer.wait(); db.bilet_iptal(self.eid, self.ali, self.yol)
            isler = [threading.Thread(target=f) for f in (kap, birak)]
            [t.start() for t in isler]; [t.join() for t in isler]
            self.assertEqual(self.listede(), {"Veli"})


class Web(Temel):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.yol, test=True)

    def gir(self, kimlik, sifre):
        c = self.app.test_client()
        c.t = re.search(r'name="csrf" value="([^"]+)"', c.get("/giris").get_data(as_text=True)).group(1)
        c.post("/giris", data={"csrf": c.t, "kimlik": kimlik, "sifre": sifre})
        for adres in ("/hesap", "/ayarlar"):
            m = re.search(r'name="csrf" value="([^"]+)"', c.get(adres).get_data(as_text=True))
            c.t = m.group(1) if m else c.t
        return c

    def test_bastan_sona(self):
        ali, veli = self.gir("05551112230", "ornek-sifre"), self.gir("05551112231", "ornek-sifre")
        kisi = lambda k: db.baglanti_kodu_getir(k, self.yol)
        for adres in (f"/vitrin/{self.eid}", f"/kayit/{self.kod}"):
            self.assertIn("Bekleme listesine gir", veli.get(adres).get_data(as_text=True), adres)
            self.assertIn("Giriş yap ve sıraya gir", self.app.test_client().get(adres).get_data(as_text=True)
                          if adres.startswith("/kayit") else "Giriş yap ve sıraya gir")
            self.assertNotIn("Bekleme listesine gir", ali.get(adres).get_data(as_text=True))
        s = veli.post(f"/kayit/{self.kod}/bekle", data={"csrf": veli.t}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Bekleme listesinde sıran: <strong>1</strong>", s)
        surum = veli.get(f"/bilet/{kisi(self.veli)}/durum").get_json()["surum"]
        yonetici = self.gir("demo", "demo-parola-1")
        self.assertIn("Bekleme listesi", yonetici.get(f"/etkinlikler/{self.eid}").get_data(as_text=True))
        self.assertIn("yerimi bırak", ali.get("/hesap").get_data(as_text=True))
        s = ali.post(f"/bilet/{kisi(self.ali)}/iptal", data={"csrf": ali.t, "etkinlik": self.eid}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("iptal edildi", s)
        self.assertNotEqual(veli.get(f"/bilet/{kisi(self.veli)}/durum").get_json()["surum"], surum)
        self.assertIn("Yer açıldı!", veli.get("/hesap").get_data(as_text=True))
        self.assertNotIn("Yer açıldı!", veli.get("/hesap").get_data(as_text=True))

    def test_duzenleyici_cikarinca_kime_verildigi_yazar(self):
        self.bekle(self.veli)
        y = self.gir("demo", "demo-parola-1")
        s = y.post(f"/etkinlikler/{self.eid}/katilimci/{self.ali}/sil", data={"csrf": y.t}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Veli K adlı kişiye verildi", s)

    def test_baskasinin_bileti_iptal_edilemez(self):
        c = self.app.test_client()
        t = re.search(r'name="csrf" value="([^"]+)"', c.get("/giris").get_data(as_text=True)).group(1)
        qr = db.qr_kodu_getir(self.ali, db_yolu=self.yol)
        self.assertEqual(c.post(f"/bilet/{qr}/iptal", data={"csrf": t, "etkinlik": self.eid}).status_code, 404)
        self.assertEqual(c.post(f"/kayit/{self.kod}/bekle", data={"csrf": t}).status_code, 302)
        self.assertEqual((self.listede(), self.bekleyen()), ({"Ali"}, []))


if __name__ == "__main__":
    unittest.main()
