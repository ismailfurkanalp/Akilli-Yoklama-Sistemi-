import re
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import numpy as np

from src import config, database as db, katilim
from src import yuz_isleme as yi
from src.tanima import TanimaDurumu, gecis_dene, yuzleri_degerlendir
from src.web import create_app


def z(metin):
    return datetime.strptime(metin, "%Y-%m-%d %H:%M")


def vektor(tohum):
    v = np.random.default_rng(tohum).normal(size=128)
    return v / np.linalg.norm(v) * 0.6


class Temel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)

    def tearDown(self):
        self.gecici.cleanup()


class YuzVerisiSilme(Temel):
    def setUp(self):
        super().setUp()
        self.ali = db.kullanici_ve_yuz_ekle("Ali", "Y", "Katılımcı", vektor(1), self.yol)
        self.ayse = db.kullanici_ve_yuz_ekle("Ayşe", "D", "Katılımcı", vektor(2), self.yol)
        self.gorevli = db.kullanici_ve_yuz_ekle("Görevli", "K", "Personel", vektor(3), self.yol)
        self.e1 = db.etkinlik_ekle("Konser", "2099-03-01", "20:00", "22:00", db_yolu=self.yol, tur="Konser")
        self.e2 = db.etkinlik_ekle("Festival", "2099-03-05", "12:00", "23:00", db_yolu=self.yol, tur="Festival")
        db.katilimci_ekle(self.e1, self.ali, db_yolu=self.yol)
        db.katilimci_ekle(self.e1, self.ayse, db_yolu=self.yol)
        db.katilimci_ekle(self.e2, self.ayse, db_yolu=self.yol)

    def test_sure_dolmadan_silinmez(self):
        self.assertEqual(db.suresi_dolan_yuzleri_sil(z("2099-03-02 21:59"), 24, self.yol), [])

    def test_son_etkinligi_biten_silinir_digerleri_kalir(self):
        silinen = db.suresi_dolan_yuzleri_sil(z("2099-03-02 22:01"), 24, self.yol)
        self.assertEqual(silinen, [self.ali])
        idler = {r["Kullanici_ID"] for r in db.kullanicilari_listele(self.yol)}
        self.assertIn(self.ali, idler)
        kalan = db.tum_yuz_vektorleri(self.yol)
        self.assertEqual(len(kalan[0]), 2)
        self.assertTrue(db.ayar_getir("son_yuz_temizligi", db_yolu=self.yol).endswith("1 kişi"))

    def test_gorevliye_ve_sifir_ayara_dokunulmaz(self):
        self.assertEqual(db.suresi_dolan_yuzleri_sil(z("2099-04-01 00:00"), 0, self.yol), [])
        silinen = db.suresi_dolan_yuzleri_sil(z("2099-04-01 00:00"), 24, self.yol)
        self.assertEqual(sorted(silinen), sorted([self.ali, self.ayse]))
        self.assertEqual(len(db.tum_yuz_vektorleri(self.yol)[0]), 1)

    def test_varsayilan_ayar_kullanilir(self):
        db.ayar_kaydet("yuz_saklama_saat", "1", self.yol)
        self.assertEqual(db.suresi_dolan_yuzleri_sil(z("2099-03-01 23:01"), db_yolu=self.yol), [self.ali])


class Yogunluk(unittest.TestCase):
    def test_dilimler_ve_yontem_ayrimi(self):
        e = {"Tarih": "2099-01-01", "Baslangic": "20:00", "Bitis": "21:00"}
        h = [{"Tip": "Giriş", "Saat": "19:46", "Yontem": "Yüz"}, {"Tip": "Giriş", "Saat": "19:48", "Yontem": "QR"},
             {"Tip": "Giriş", "Saat": "19:49", "Yontem": "Yüz"}, {"Tip": "Giriş", "Saat": "20:02", "Yontem": "Elle"},
             {"Tip": "Çıkış", "Saat": "20:30", "Yontem": "Yüz"}, {"Tip": "Giriş", "Saat": "18:00", "Yontem": "Yüz"}]
        y = katilim.giris_yogunlugu(e, h)
        self.assertEqual(y["dilimler"][0]["saat"], "19:45")
        self.assertEqual(y["dilimler"][-1]["saat"], "21:00")
        ilk = y["dilimler"][0]
        self.assertEqual((ilk["yuz"], ilk["qr"], ilk["toplam"]), (2, 1, 3))
        self.assertEqual(y["en_yogun"]["saat"], "19:45")
        self.assertEqual(y["toplam"], 4)
        self.assertEqual(y["yuz_payi"], 50)

    def test_bugun_suren_etkinlik_simdiye_kadar(self):
        e = {"Tarih": "2099-01-01", "Baslangic": "20:00", "Bitis": "23:00"}
        y = katilim.giris_yogunlugu(e, [], simdi=z("2099-01-01 20:10"))
        self.assertEqual(y["dilimler"][-1]["saat"], "20:10")
        self.assertIsNone(y["en_yogun"])


class BiletVeAlan(Temel):
    def setUp(self):
        super().setUp()
        self.ali = db.kullanici_ekle("Ali", "Y", "Katılımcı", self.yol)
        self.veli = db.kullanici_ekle("Veli", "Y", "Katılımcı", self.yol)
        self.eid = db.etkinlik_ekle("Yaz Konseri", "2099-06-01", "20:00", "23:00", db_yolu=self.yol, tur="Konser",
                                    bilet_turleri_metni="Normal, VIP ,vip, Sahne önü")
        self.e = db.etkinlik_getir(self.eid, self.yol)

    def test_bilet_turleri_ayiklanir(self):
        self.assertEqual(db.bilet_turleri(self.e), ["Normal", "VIP", "Sahne önü"])
        self.assertEqual(db.bilet_turlerini_ayikla(""), ["Normal"])

    def test_katilimci_bilet_turu(self):
        db.katilimci_ekle(self.eid, self.ali, db_yolu=self.yol, bilet_turu="vip")
        db.katilimci_ekle(self.eid, self.veli, db_yolu=self.yol)
        biletler = {k["Kullanici_ID"]: k["Bilet_Turu"] for k in db.katilimcilar(self.eid, self.yol)}
        self.assertEqual(biletler, {self.ali: "VIP", self.veli: "Normal"})
        with self.assertRaises(ValueError):
            db.katilimci_bilet_degistir(self.eid, self.veli, "Loca", self.yol)
        self.assertTrue(db.katilimci_bilet_degistir(self.eid, self.veli, "Sahne önü", self.yol))

    def test_alan_yetkisi(self):
        db.katilimci_ekle(self.eid, self.ali, db_yolu=self.yol, bilet_turu="VIP")
        db.katilimci_ekle(self.eid, self.veli, db_yolu=self.yol)
        self.assertEqual(db.alan_yetkisi(self.veli, self.e, None, self.yol), (True, None))
        self.assertEqual(db.alan_yetkisi(self.veli, self.e, "Genel", self.yol), (True, None))
        self.assertTrue(db.alan_yetkisi(self.ali, self.e, "vip", self.yol)[0])
        izin, sebep = db.alan_yetkisi(self.veli, self.e, "VIP", self.yol)
        self.assertFalse(izin); self.assertIn("Normal", sebep)
        yabanci = db.kullanici_ekle("Can", "K", "Katılımcı", self.yol)
        self.assertEqual(db.alan_yetkisi(yabanci, self.e, "VIP", self.yol), (False, "Bu etkinliğe kayıtlı değil"))
        self.assertFalse(db.alan_yetkisi(self.ali, None, "VIP", self.yol)[0])

    def test_red_kaydi_ve_alanli_hareket(self):
        rid = db.giris_reddi_ekle(self.veli, self.eid, "VIP", "Bileti Normal", z("2099-06-01 20:10"), self.yol)
        self.assertEqual(db.son_red_id(self.yol), rid)
        self.assertEqual(db.giris_redleri(self.eid, db_yolu=self.yol)[0]["Ad"], "Veli")
        db.katilimci_ekle(self.eid, self.ali, db_yolu=self.yol, bilet_turu="VIP")
        log, _ = db.hareket_ekle(self.ali, z("2099-06-01 20:11"), db_yolu=self.yol, alan="VIP")
        self.assertEqual(db.hareket_ayrintisi(log, self.yol)["Alan"], "VIP")

    def test_online_kayit_bilet_turu(self):
        db.etkinlik_kayit_ayarla(self.eid, True, self.yol)
        kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]
        kid, _ = db.online_kayit(kod, "Zeynep", "A", self.yol, bilet_turu="VIP")
        self.assertEqual(db.katilimcilar(self.eid, self.yol)[0]["Bilet_Turu"], "VIP")
        with self.assertRaises(ValueError):
            db.online_kayit(kod, "Mert", "B", self.yol, bilet_turu="Bedava")


class KameraAlanKapisi(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yama = mock.patch.object(config, "DB_YOLU", Path(self.gecici.name) / "t.db")
        self.yama.start()
        db.veritabanini_olustur()
        self.ali = db.kullanici_ve_yuz_ekle("Ali", "Y", "Katılımcı", vektor(1))
        self.veli = db.kullanici_ve_yuz_ekle("Veli", "Y", "Katılımcı", vektor(2))
        bugun = date.today().isoformat()
        self.eid = db.etkinlik_ekle("Gala", bugun, "00:00", "23:59", db_yolu=None, tur="Konser",
                                    bilet_turleri_metni="Normal,VIP")
        db.katilimci_ekle(self.eid, self.ali, bilet_turu="VIP")
        db.katilimci_ekle(self.eid, self.veli)
        self.durum = TanimaDurumu(alan="VIP")
        self.durum.vektorleri_yukle()

    def tearDown(self):
        self.yama.stop()
        self.gecici.cleanup()

    def test_vip_kapisi(self):
        self.assertEqual(gecis_dene(self.durum, self.ali, "Ali Y")[0], "kayit")
        self.assertEqual(gecis_dene(self.durum, self.veli, "Veli Y")[0], "red")
        self.assertEqual(len(db.giris_redleri(self.eid)), 1)
        self.assertEqual([h["Kullanici_ID"] for h in db.yoklamalari_listele(etkinlik_id=self.eid)], [self.ali])

    def test_tanima_dongusunde_red_etiketi(self):
        yuzler = [yi.Yuz(0, 10, 10, 0, vektor(2))]
        for t in range(6):
            sonuc = yuzleri_degerlendir(self.durum, yuzler, simdi=1000.0 + t * 0.1)
        self.assertIn("yetkisiz", sonuc[0][1])


class Web(Temel):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        self.eid = db.etkinlik_ekle("Bahar Konseri", date.today().isoformat(), "00:00", "23:59", db_yolu=self.yol,
                                    tur="Konser", kayit_acik=True, bilet_turleri_metni="Normal, VIP")
        self.kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]

    def _csrf(self, yol):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(yol).get_data(as_text=True)).group(1)

    def _gir(self):
        self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": self._csrf("/giris")})

    def test_kayit_formunda_bilet_secimi(self):
        sayfa = self.c.get(f"/kayit/{self.kod}").get_data(as_text=True)
        self.assertIn('name="bilet_turu"', sayfa)
        r = self.c.post(f"/kayit/{self.kod}", data={"ad": "Ece", "soyad": "K", "aydinlatma": "1", "bilet_turu": "VIP",
                                                    "csrf": self._csrf(f"/kayit/{self.kod}")})
        self.assertIn(r.status_code, (200, 302))
        self.assertEqual(db.katilimcilar(self.eid, self.yol)[0]["Bilet_Turu"], "VIP")

    def test_etkinlik_sayfasi_grafik_ve_redler(self):
        self._gir()
        kid = db.kullanici_ekle("Ece", "K", "Katılımcı", self.yol)
        db.katilimci_ekle(self.eid, kid, db_yolu=self.yol)
        db.hareket_ekle(kid, datetime.now().replace(second=0, microsecond=0), db_yolu=self.yol)
        db.giris_reddi_ekle(kid, self.eid, "VIP", "Bileti Normal", db_yolu=self.yol)
        sayfa = self.c.get(f"/etkinlikler/{self.eid}").get_data(as_text=True)
        for parca in ("Giriş yoğunluğu", "y-cubuk", "Yetkisiz alan denemeleri", "VIP kapısı", 'name="bilet_turleri"'):
            self.assertIn(parca, sayfa)

    def test_kapi_alan_red_olayi(self):
        self._gir()
        kid = db.kullanici_ekle("Ece", "K", "Katılımcı", self.yol)
        db.giris_reddi_ekle(kid, self.eid, "VIP", "Bileti Normal", db_yolu=self.yol)
        c = self.c.get("/kapi/durum?son=0&son_red=0&alan=VIP").get_json()
        self.assertEqual(c["olay"]["tip"], "Red")
        self.assertIsNone(self.c.get(f"/kapi/durum?son=0&son_red={c['son_red']}&alan=VIP").get_json()["olay"])
        self.assertIn("VIP alanı", self.c.get("/kapi?alan=VIP").get_data(as_text=True))

    def test_gizlilik_ayari(self):
        self._gir()
        r = self.c.post("/ayarlar", data={"islem": "gizlilik", "yuz_saklama_saat": "48", "csrf": self._csrf("/ayarlar")},
                        follow_redirects=True)
        self.assertIn("Gizlilik ayarı kaydedildi", r.get_data(as_text=True))
        self.assertEqual(db.ayar_getir("yuz_saklama_saat", db_yolu=self.yol), "48")
        r = self.c.post("/ayarlar", data={"islem": "gizlilik", "yuz_saklama_saat": "9999", "csrf": self._csrf("/ayarlar")},
                        follow_redirects=True)
        self.assertEqual(db.ayar_getir("yuz_saklama_saat", db_yolu=self.yol), "48")

    def test_api_alan_reddi(self):
        db.ayar_kaydet("api_anahtari", "k" * 32, self.yol)
        kid = db.kullanici_ekle("Ece", "K", "Katılımcı", self.yol)
        db.katilimci_ekle(self.eid, kid, db_yolu=self.yol)
        h = {"X-API-Key": "k" * 32}
        r = self.c.post("/api/v1/hareketler", json={"kisi_id": kid, "alan": "VIP"}, headers=h)
        self.assertEqual(r.status_code, 403)
        r = self.c.post("/api/v1/hareketler", json={"kisi_id": kid}, headers=h)
        self.assertEqual(r.status_code, 201)

    def test_yuz_sayfasinda_kamera_modu(self):
        _, qr = db.online_kayit(self.kod, "Ece", "K", self.yol)
        kod = qr.split(":", 1)[-1] if ":" in qr else qr
        sayfa = self.c.get(f"/yuz/{kod}").get_data(as_text=True)
        for parca in ("getUserMedia", "Bilgisayar kamerasıyla çek", "kendiliğinden silinir", 'capture="user"'):
            self.assertIn(parca, sayfa)
