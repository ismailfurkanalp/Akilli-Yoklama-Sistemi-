import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

from src import config, database as db, kapi, katilim
from src.tanima import TanimaDurumu, gecis_dene
from src.web import create_app

GUN = "%Y-%m-%d"


def gun(n=0):
    return (datetime.now() + timedelta(days=n)).strftime(GUN)


class Temel(unittest.TestCase):
    def setUp(self):
        self.klasor = tempfile.TemporaryDirectory()
        self.addCleanup(self.klasor.cleanup)
        self.yol = Path(self.klasor.name) / "t.db"
        db.veritabanini_olustur(self.yol)

    def etkinlik(self, ad="Konser", tarih=None, bas="00:00", bit="23:59", **ek):
        ek.setdefault("kayit_acik", True)
        return db.etkinlik_ekle(ad, tarih or gun(), bas, bit, db_yolu=self.yol, **ek)

    def kod(self, eid):
        return db.etkinlik_getir(eid, self.yol)["Kayit_Kodu"]


class Kontenjan(Temel):
    def test_ayni_anda_gelenler_kapasiteyi_asamaz(self):
        eid = self.etkinlik(tarih=gun(3), kapasite=3)
        kod, bariyer, sonuc = self.kod(eid), threading.Barrier(12), []

        def basvur(i):
            bariyer.wait()
            try:
                db.online_kayit(kod, f"Kişi{i}", "X", self.yol); sonuc.append("tamam")
            except ValueError as e:
                sonuc.append(str(e))
        isler = [threading.Thread(target=basvur, args=(i,)) for i in range(12)]
        [t.start() for t in isler]; [t.join() for t in isler]
        self.assertEqual(sonuc.count("tamam"), 3)
        self.assertEqual(sonuc.count("Üzgünüz, kontenjan doldu."), 9)
        self.assertEqual(db.etkinlik_getir(eid, self.yol)["Kayitli"], 3)
        self.assertEqual(len(db.kullanicilari_listele(self.yol)), 3)

    def test_seride_bir_oturum_doluysa_hicbirine_yazilmaz(self):
        eid = self.etkinlik(tarih=gun(3), kapasite=1, tekrar=2)
        ikinci = db.etkinlik_serisi(self.kod(eid), self.yol)[1]["Etkinlik_ID"]
        db.katilimci_ekle(ikinci, db.kullanici_ekle("A", "B", "Katılımcı", self.yol), db_yolu=self.yol)
        with self.assertRaisesRegex(ValueError, "kontenjan"):
            db.online_kayit(self.kod(eid), "C", "D", self.yol)
        self.assertEqual(db.etkinlik_getir(eid, self.yol)["Kayitli"], 0)

    def test_dolu_etkinlikte_bileti_olan_dogru_mesaj_alir(self):
        eid = self.etkinlik(tarih=gun(3), kapasite=1)
        kid = db.hesap_olustur("A", "B", "05551112233", "ornek-sifre", self.yol)
        db.hesapla_kayit(self.kod(eid), kid, db_yolu=self.yol)
        with self.assertRaisesRegex(ValueError, "zaten kayıtlısın"):
            db.hesapla_kayit(self.kod(eid), kid, db_yolu=self.yol)


class YuzVerisiSahipsizKalmaz(Temel):
    def setUp(self):
        super().setUp()
        self.eid = self.etkinlik(tarih=gun(3))
        self.kid, _ = db.online_kayit(self.kod(self.eid), "A", "B", self.yol)
        self.gorevli = db.kullanici_ekle("Kapı", "Görevlisi", "Personel", self.yol)
        for k in (self.kid, self.gorevli):
            db.yuz_vektoru_kaydet(k, np.ones(128), self.yol)

    def _sil(self, saat):
        return db.suresi_dolan_yuzleri_sil(datetime.now() + timedelta(hours=saat), 24, self.yol)

    def test_etkinlik_silinince(self):
        db.etkinlik_sil(self.eid, self.yol)
        self.assertEqual(self._sil(23), [])
        self.assertEqual(self._sil(25), [self.kid])
        self.assertIsNotNone(db.yuz_vektoru_getir(self.gorevli, self.yol))

    def test_listeden_cikarilinca(self):
        db.katilimci_sil(self.eid, self.kid, self.yol)
        self.assertEqual(self._sil(25), [self.kid])

    def test_gelecek_etkinligi_olan_kalir(self):
        self.assertEqual(self._sil(25), [])


class CiftGonderim(Temel):
    def setUp(self):
        super().setUp()
        db.yonetici_ekle("demo", "demo-parola-1", self.yol)
        self.eid = self.etkinlik(tarih=gun(3), kapasite=100)
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        self.adres = f"/kayit/{self.kod(self.eid)}"

    def _form(self, c=None, **ek):
        s = (c or self.c).get(self.adres).get_data(as_text=True)
        return {a: re.search(rf'name="{a}" value="([^"]+)"', s).group(1) for a in ("csrf", "form_no")} | {
            "ad": "Can", "soyad": "Kaya", "aydinlatma": "1"} | ek

    def _kayitli(self):
        return db.etkinlik_getir(self.eid, self.yol)["Kayitli"]

    def test_ayni_form_tek_bilet(self):
        v = self._form()
        qr = {re.search(r"base64,([^\"]+)", self.c.post(self.adres, data=v).get_data(as_text=True)).group(1) for _ in range(30)}
        self.assertEqual((self._kayitli(), len(qr)), (1, 1))
        self.c.post(self.adres, data=v | {"ad": "Ece"})
        self.c.post(self.adres, data=self._form())
        self.assertEqual(self._kayitli(), 3)

    def test_ayni_anda_gelen_iki_istek(self):
        bariyer, sonuc = threading.Barrier(8), []

        def gonder():
            bariyer.wait()
            sonuc.append(db.online_kayit(self.kod(self.eid), "Can", "Kaya", self.yol, form_no="f1")[0])
        isler = [threading.Thread(target=gonder) for _ in range(8)]
        [t.start() for t in isler]; [t.join() for t in isler]
        self.assertEqual((len(sonuc), len(set(sonuc)), self._kayitli()), (8, 1, 1))

    def test_son_bileti_alan_sayfayi_yenileyebilir(self):
        eid = self.etkinlik("Tek", gun(4), kapasite=1)
        ilk = db.online_kayit(self.kod(eid), "A", "B", self.yol, form_no="x")
        self.assertEqual(db.online_kayit(self.kod(eid), "A", "B", self.yol, form_no="x"), ilk)

    def test_tarayici_ve_ag_siniri(self):
        for i in range(25):
            r = self.c.post(self.adres, data=self._form(ad=f"K{i}"))
        self.assertIn("çok fazla kayıt", r.get_data(as_text=True))
        self.assertEqual(self._kayitli(), 20)
        baska = self.app.test_client()
        self.assertIn("base64,", baska.post(self.adres, data=self._form(baska)).get_data(as_text=True))
        from src.web import panel as p
        with mock.patch.object(p, "KAYIT_SINIR_AG", 21):
            c = self.app.test_client()
            self.assertIn("çok fazla kayıt", c.post(self.adres, data=self._form(c)).get_data(as_text=True))

    def test_aydinlatma_metinleri(self):
        s = self.c.get(self.adres).get_data(as_text=True)
        self.assertIn("KVKK madde 11", s); self.assertIn("24 saat sonra", s); self.assertIn("etkinlik görevlisine", s)
        self.c.post("/giris", data={"csrf": self._form()["csrf"], "kimlik": "demo", "sifre": "demo-parola-1"})
        t = re.search(r'name="csrf" value="([^"]+)"', self.c.get("/ayarlar").get_data(as_text=True)).group(1)
        self.c.post("/ayarlar", data={"csrf": t, "islem": "genel", "kurum_adi": "X", "tolerans_dk": "5", "iletisim": "kvkk@ornek.com"})
        self.c.post("/ayarlar", data={"csrf": t, "islem": "gizlilik", "yuz_saklama_saat": "48"})
        kid = db.kullanici_ekle("A", "B", "Katılımcı", self.yol)
        for adres in (self.adres, f"/kisiler/{kid}/riza", f"/yuz/{db.baglanti_kodu_getir(kid, self.yol)}"):
            s = self.c.get(adres).get_data(as_text=True)
            for parca in ("kvkk@ornek.com", "48 saat sonra", "KVKK madde 11"):
                self.assertIn(parca, s, adres)
        self.assertNotIn("derse", s); self.assertNotIn("Kurumdan", s)


class GeceYarisi(Temel):
    def setUp(self):
        super().setUp()
        self.eid = self.etkinlik("Gece Konseri", "2027-03-20", "22:00", "02:00")
        self.e = db.etkinlik_getir(self.eid, self.yol)

    def _aktif(self, zaman):
        e = db.aktif_etkinlik(datetime.strptime(zaman, "%Y-%m-%d %H:%M"), self.yol)
        return e["Ad"] if e else None

    def test_eklenir_ve_ertesi_gun_biter(self):
        self.assertEqual(self.e["Bitis_Ani"], "2027-03-21 02:00")
        for bas, bit in (("14:00", "13:00"), ("10:00", "10:00")):
            with self.assertRaises(ValueError):
                self.etkinlik(bas=bas, bit=bit)

    def test_gece_yarisindan_sonra_da_surer(self):
        for zaman, beklenen in (("2027-03-20 21:44", None), ("2027-03-20 21:45", "Gece Konseri"), ("2027-03-20 23:59", "Gece Konseri"),
                                ("2027-03-21 01:30", "Gece Konseri"), ("2027-03-21 02:01", None)):
            self.assertEqual(self._aktif(zaman), beklenen, zaman)
        z = lambda m: kapi.etkinlik_zamani(self.e, datetime.strptime(m, "%Y-%m-%d %H:%M"))
        self.assertEqual([z("2027-03-20 20:00"), z("2027-03-21 01:00"), z("2027-03-21 02:30")], ["erken", "acik", "bitti"])

    def test_gece_yarisindan_hemen_sonra_baslayan_erken_acilir(self):
        self.etkinlik("Sahur", "2027-05-02", "00:05", "01:00")
        self.assertEqual(self._aktif("2027-05-01 23:52"), "Sahur")

    def test_vitrinde_ve_kayitta_gorunur(self):
        gece = datetime(2027, 3, 21, 1, 0)
        self.assertEqual([e["Ad"] for e in db.vitrin_etkinlikleri(gece, db_yolu=self.yol)], ["Gece Konseri"])
        self.assertEqual(db.vitrin_etkinlikleri(datetime(2027, 3, 21, 2, 0), db_yolu=self.yol), [])

    def test_gec_kalma_ve_yogunluk(self):
        def h(kid, tarih, saat):
            return {"Log_ID": kid, "Kullanici_ID": kid, "Ad": f"K{kid}", "Soyad": "X", "Rol": "Katılımcı", "Tip": "Giriş",
                    "Yontem": "QR", "Tarih": tarih, "Saat": saat}
        hareketler = [h(1, "2027-03-20", "22:00"), h(2, "2027-03-21", "00:30")]
        k = katilim.etkinlik_katilimi(self.e, hareketler, hareketler, 5)
        self.assertEqual([(s["Kullanici_ID"], s["gec_dk"]) for s in k["satirlar"]], [(1, 0), (2, 150)])
        y = katilim.giris_yogunlugu(self.e, hareketler, datetime(2027, 3, 25), 5)
        self.assertEqual((y["toplam"], y["dilimler"][0]["saat"], y["dilimler"][-1]["saat"]), (2, "21:45", "02:00"))
        uzun = katilim.giris_yogunlugu({"Tarih": "2027-03-20", "Baslangic": "00:00", "Bitis": "23:59"}, [])
        self.assertLessEqual(len(uzun["dilimler"]), 50)

    def test_yuz_verisi_etkinlik_surerken_silinmez(self):
        kid, _ = db.online_kayit(self.kod(self.eid), "A", "B", self.yol)
        db.yuz_vektoru_kaydet(kid, np.ones(128), self.yol)
        with db.baglanti(self.yol) as c:
            c.execute("UPDATE YUZ_VEKTORU SET Izin_Tarihi = '2027-01-01 10:00'")
        self.assertEqual(db.suresi_dolan_yuzleri_sil(datetime(2027, 3, 21, 2, 30), 1, self.yol), [])
        self.assertEqual(db.suresi_dolan_yuzleri_sil(datetime(2027, 3, 21, 3, 30), 1, self.yol), [kid])


class OrtakBiletKurali(Temel):
    def setUp(self):
        super().setUp()
        self.eid = self.etkinlik()
        self.biletli, _ = db.online_kayit(self.kod(self.eid), "Ali", "B", self.yol)
        self.biletsiz = db.kullanici_ekle("Veli", "K", "Katılımcı", self.yol)
        yama = mock.patch.object(config, "DB_YOLU", self.yol); yama.start(); self.addCleanup(yama.stop)

    def test_kamera_penceresi(self):
        self.assertEqual(gecis_dene(TanimaDurumu(), self.biletsiz, "Veli K"), ("red", db.BILETSIZ))
        self.assertEqual(gecis_dene(TanimaDurumu(), self.biletli, "Ali B")[0], "kayit")
        self.assertEqual([h["Ad"] for h in db.yoklamalari_listele(db_yolu=self.yol)], ["Ali"])
        self.assertEqual([r["Ad"] for r in db.giris_redleri(self.eid, db_yolu=self.yol)], ["Veli"])

    def test_kapi_ekrani(self):
        k = db.kullanici_getir(self.biletsiz, self.yol)
        self.assertEqual(kapi.gecis(k, "QR", db_yolu=self.yol, etkinlik_id=self.eid)["durum"], "biletsiz")

    def test_api(self):
        db.ayar_kaydet("api_anahtari", "k" * 32, self.yol)
        c, b = create_app(self.yol, test=True).test_client(), {"X-API-Key": "k" * 32}
        r = c.post("/api/v1/hareketler", json={"kisi_id": self.biletsiz}, headers=b)
        self.assertEqual((r.status_code, db.BILETSIZ in r.get_json()["hata"]), (403, True))
        self.assertEqual(c.post("/api/v1/hareketler", json={"kisi_id": self.biletli}, headers=b).status_code, 201)

    def test_etkinlik_yokken_genel_yoklama_surer(self):
        db.etkinlik_sil(self.eid, self.yol)
        self.assertEqual(gecis_dene(TanimaDurumu(), self.biletsiz, "Veli K")[0], "kayit")


class Web(Temel):
    def setUp(self):
        super().setUp()
        db.yonetici_ekle("demo", "demo-parola-1", self.yol)
        self.eid = self.etkinlik(bilet_turleri_metni="Normal,VIP")
        self.kid, self.qr = db.online_kayit(self.kod(self.eid), "<b>Ece</b>", "K", self.yol, bilet_turu="VIP")
        self.c = create_app(self.yol, test=True).test_client()

    def _csrf(self, adres):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(adres).get_data(as_text=True)).group(1)

    def _yonetici(self):
        self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "demo", "sifre": "demo-parola-1"})

    def test_qr_kodu_kisisel_sayfalari_acmaz(self):
        db.yuz_vektoru_kaydet(self.kid, np.ones(128), self.yol)
        t = self._csrf("/giris")
        for adres in (f"/yuz/{self.qr}", f"/bilet/{self.qr}", f"/bilet/{self.qr}/durum"):
            self.assertEqual(self.c.get(adres).status_code, 404, adres)
        self.assertEqual(self.c.post(f"/yuz/{self.qr}/sil", data={"csrf": t}).status_code, 404)
        self.assertEqual(self.c.post(f"/yuz/{self.qr}", data={"csrf": t, "riza": "1"}).status_code, 404)
        self.assertIsNotNone(db.yuz_vektoru_getir(self.kid, self.yol))
        adres = db.baglanti_kodu_getir(self.kid, self.yol)
        self.assertNotEqual(adres, self.qr)
        self.assertEqual(self.c.get(f"/yuz/{adres}").status_code, 200)
        self.assertIsNone(db.qr_ile_kullanici(config.QR_ONEK + adres, self.yol))

    def test_eski_kayitta_adres_uretilir_ve_qr_yenilenince_degisir(self):
        with db.baglanti(self.yol) as c:
            c.execute("UPDATE QR_KODU SET Baglanti = NULL")
        ilk = db.baglanti_kodu_getir(self.kid, self.yol)
        self.assertEqual((ilk, db.qr_kodu_getir(self.kid, db_yolu=self.yol)), (db.baglanti_kodu_getir(self.kid, self.yol), self.qr))
        db.qr_kodu_yenile(self.kid, self.yol)
        self.assertNotEqual(db.baglanti_kodu_getir(self.kid, self.yol), ilk)

    def test_eski_veritabani_yukseltilir(self):
        with db.baglanti(self.yol) as c:
            c.execute("DROP INDEX idx_qr_baglanti"); c.execute("ALTER TABLE QR_KODU DROP COLUMN Baglanti")
        db.veritabanini_olustur(self.yol)
        self.assertEqual(db.qr_kodu_getir(self.kid, db_yolu=self.yol), self.qr)
        self.assertTrue(db.baglanti_kodu_getir(self.kid, self.yol))

    def test_sunucu_mesaji_html_olarak_yazilmaz(self):
        sayfa = self.c.get(f"/yuz/{db.baglanti_kodu_getir(self.kid, self.yol)}").get_data(as_text=True)
        self.assertNotIn("${c.mesaj}", sayfa)
        self.assertIn("textContent = metin", sayfa)
        self.assertNotIn("<b>Ece</b>", sayfa)

    def test_api_anahtari_bir_kez_gorunur(self):
        self._yonetici()
        r = self.c.post("/ayarlar", data={"csrf": self._csrf("/ayarlar"), "islem": "api_anahtari"})
        anahtar = db.ayar_getir("api_anahtari", db_yolu=self.yol)
        self.assertIn(anahtar, r.get_data(as_text=True))
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        sonra = self.c.get("/ayarlar").get_data(as_text=True)
        self.assertNotIn(anahtar, sonra)
        self.assertIn(anahtar[:6] + "•", sonra)

    def test_api_alan_bilgisi(self):
        db.ayar_kaydet("api_anahtari", "k" * 32, self.yol)
        b = {"X-API-Key": "k" * 32}
        r = self.c.post("/api/v1/hareketler", json={"kisi_id": self.kid, "alan": "VIP"}, headers=b)
        self.assertEqual((r.status_code, r.get_json()["alan"]), (201, "VIP"))
        self.assertEqual(self.c.get("/api/v1/hareketler", headers=b).get_json()["hareketler"][0]["alan"], "VIP")

    def test_elle_harekette_etkinlik_secilir(self):
        self._yonetici()
        ileri = self.etkinlik("Seminer", gun(5), "10:00", "12:00")
        sayfa = self.c.get("/hareketler").get_data(as_text=True)
        self.assertIn(f'<option value="{ileri}">Seminer', sayfa)
        self.assertIn(f"#{self.kid}</option>", sayfa)
        v = {"csrf": self._csrf("/hareketler"), "kisi": self.kid, "tarih": gun(), "saat": "12:00", "tip": "Giriş"}
        self.c.post("/hareketler", data=v | {"etkinlik": ileri}); self.c.post("/hareketler", data=v | {"etkinlik": ""})
        self.c.post("/hareketler", data=v | {"etkinlik": "9999"})
        self.assertEqual({h["Etkinlik_ID"] for h in db.yoklamalari_listele(db_yolu=self.yol)}, {ileri, self.eid})
        self.assertEqual(len(db.yoklamalari_listele(db_yolu=self.yol)), 2)

    def test_telefonda_menu_ve_aydinlatma_sirasi(self):
        self._yonetici()
        ana = self.c.get("/").get_data(as_text=True)
        self.assertIn("data-menu ", ana); self.assertIn('id="yan-menu"', ana)
        c = create_app(self.yol, test=True).test_client()
        for adres in ("/hesap/kayit", f"/kayit/{self.kod(self.eid)}"):
            s = c.get(adres).get_data(as_text=True)
            self.assertLess(s.index("<summary>Aydınlatma metni"), s.index('name="aydinlatma"'), adres)


if __name__ == "__main__":
    unittest.main()
