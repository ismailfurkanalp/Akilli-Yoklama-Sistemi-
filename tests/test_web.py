import re
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from src import database as db
from src.web import create_app


class WebTemel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()

    def tearDown(self):
        self.gecici.cleanup()

    def csrf(self, yol="/giris"):
        sayfa = self.c.get(yol).get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', sayfa).group(1)

    def kur_ve_gir(self):
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        r = self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": self.csrf()})
        self.assertEqual(r.status_code, 302)


class KurulumVeOturum(WebTemel):
    def test_yonetici_yoksa_kuruluma_yonlenir(self):
        r = self.c.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/kurulum", r.headers["Location"])

    def test_kurulum_ilk_yoneticiyi_olusturur(self):
        r = self.c.post("/kurulum", data={"kullanici_adi": "admin", "sifre": "gizli1234", "sifre2": "gizli1234",
                                          "kurum_adi": "ABC Tekstil", "csrf": self.csrf("/kurulum")})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(db.yonetici_var_mi(self.yol))
        self.assertIn("ABC Tekstil", self.c.get("/").get_data(as_text=True))
        self.assertEqual(self.c.get("/kurulum").status_code, 302)

    def test_giris_yapmadan_sayfalar_kapali(self):
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        for yol in ("/kisiler", "/hareketler", "/katilim", "/etkinlikler", "/ayarlar", "/kapi"):
            r = self.c.get(yol)
            self.assertEqual(r.status_code, 302, yol)
            self.assertIn("/giris", r.headers["Location"])
        self.assertIn("/vitrin", self.c.get("/").headers["Location"])

    def test_yanlis_sifre(self):
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        r = self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "yanlis", "csrf": self.csrf()})
        self.assertEqual(r.status_code, 200)
        self.assertIn("hatalı", r.get_data(as_text=True))

    def test_csrf_olmadan_form_reddedilir(self):
        self.kur_ve_gir()
        r = self.c.post("/kisiler", data={"ad": "Ali", "soyad": "Yılmaz", "rol": "Personel"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(db.kullanicilari_listele(self.yol), [])

    def test_disariya_yonlendirme_yapilmaz(self):
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        r = self.c.post("/giris?sonra=//kotu.site", data={"kullanici_adi": "admin", "sifre": "gizli1234",
                                                           "csrf": self.csrf()})
        self.assertEqual(r.headers["Location"], "/")


class PanelSayfalari(WebTemel):
    def setUp(self):
        super().setUp()
        self.kur_ve_gir()
        self.ali = db.kullanici_ekle("Ali", "Yılmaz", "Personel", self.yol)
        bugun = date.today().isoformat()
        db.hareket_ekle(self.ali, datetime.fromisoformat(f"{bugun} 08:40"), db_yolu=self.yol)

    def test_tum_sayfalar_aciliyor(self):
        for yol in ("/", "/kisiler", f"/kisiler/{self.ali}/duzenle", "/hareketler", "/katilim", "/ayarlar"):
            r = self.c.get(yol)
            self.assertEqual(r.status_code, 200, yol)
            self.assertIn("Ali Yılmaz", r.get_data(as_text=True)) if yol not in ("/ayarlar", "/katilim") else None

    def test_ana_panel_bugunku_girisleri_gosterir(self):
        sayfa = self.c.get("/").get_data(as_text=True)
        self.assertIn("Bugün giriş yapan", sayfa)
        self.assertNotIn("Mesai", sayfa)
        self.assertEqual(self.c.get("/rapor").status_code, 404)

    def test_kisi_ekle_duzenle_sil(self):
        t = self.csrf("/kisiler")
        self.c.post("/kisiler", data={"ad": "Ayşe", "soyad": "Demir", "rol": "Personel", "csrf": t})
        ayse = next(k for k in db.kullanicilari_listele(self.yol) if k["Ad"] == "Ayşe")
        self.c.post(f"/kisiler/{ayse['Kullanici_ID']}/duzenle",
                    data={"ad": "Ayşe", "soyad": "Kaya", "rol": "Hoca", "csrf": t})
        self.assertEqual(db.kullanici_getir(ayse["Kullanici_ID"], self.yol)["Soyad"], "Kaya")
        self.c.post(f"/kisiler/{ayse['Kullanici_ID']}/sil", data={"csrf": t})
        self.assertIsNone(db.kullanici_getir(ayse["Kullanici_ID"], self.yol))

    def test_elle_hareket_ve_silme(self):
        t = self.csrf("/hareketler")
        self.c.post("/hareketler", data={"kisi": self.ali, "tarih": date.today().isoformat(), "saat": "17:45",
                                         "tip": "Çıkış", "csrf": t})
        liste = db.yoklamalari_listele(kullanici_id=self.ali, db_yolu=self.yol)
        self.assertEqual([h["Tip"] for h in liste], ["Çıkış", "Giriş"])
        self.c.post(f"/hareketler/{liste[0]['Log_ID']}/sil", data={"csrf": t})
        self.assertEqual(len(db.yoklamalari_listele(kullanici_id=self.ali, db_yolu=self.yol)), 1)

    def test_tolerans_ayari_dogrulanir(self):
        t = self.csrf("/ayarlar")
        self.c.post("/ayarlar", data={"islem": "genel", "kurum_adi": "X", "tolerans_dk": "500", "csrf": t})
        self.assertEqual(db.ayarlar(self.yol)["tolerans_dk"], "5")
        self.c.post("/ayarlar", data={"islem": "genel", "kurum_adi": "Kültür Merkezi", "tolerans_dk": "10", "csrf": t})
        self.assertEqual((db.ayarlar(self.yol)["tolerans_dk"], db.ayarlar(self.yol)["kurum_adi"]), ("10", "Kültür Merkezi"))


class HesapTestleri(WebTemel):
    def test_kullanici_adi_degistirilir(self):
        self.kur_ve_gir()
        t = self.csrf("/ayarlar")
        self.c.post("/ayarlar", data={"islem": "kullanici_adi", "yeni_ad": "Furkan", "sifre": "yanlis", "csrf": t})
        self.assertIsNone(db.yonetici_dogrula("Furkan", "gizli1234", self.yol))
        self.c.post("/ayarlar", data={"islem": "kullanici_adi", "yeni_ad": "Furkan", "sifre": "gizli1234", "csrf": t})
        self.assertIsNotNone(db.yonetici_dogrula("Furkan", "gizli1234", self.yol))
        self.assertIsNone(db.yonetici_dogrula("admin", "gizli1234", self.yol))
        self.assertIn("Furkan", self.c.get("/ayarlar").get_data(as_text=True))


class ApiTestleri(WebTemel):
    def setUp(self):
        super().setUp()
        self.ali = db.kullanici_ekle("Ali", "Yılmaz", "Personel", self.yol)
        db.ayar_kaydet("api_anahtari", "test-anahtar-123", self.yol)
        self.h = {"X-API-Key": "test-anahtar-123"}

    def test_anahtarsiz_ve_yanlis_anahtar(self):
        self.assertEqual(self.c.get("/api/v1/durum").status_code, 401)
        self.assertEqual(self.c.get("/api/v1/durum", headers={"X-API-Key": "yanlis"}).status_code, 401)

    def test_anahtar_olusturulmadiysa_kapali(self):
        with db.baglanti(self.yol) as c:
            c.execute("DELETE FROM AYAR WHERE Anahtar = 'api_anahtari'")
        self.assertEqual(self.c.get("/api/v1/durum", headers=self.h).status_code, 503)

    def test_hareket_ekle_ve_listele(self):
        r = self.c.post("/api/v1/hareketler", json={"kisi_id": self.ali}, headers=self.h)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["tip"], "Giriş")
        self.assertEqual(r.get_json()["kisi"]["ad"], "Ali")
        self.assertEqual(self.c.post("/api/v1/hareketler", json={"kisi_id": self.ali}, headers=self.h).status_code, 409)
        liste = self.c.get("/api/v1/hareketler", headers=self.h).get_json()["hareketler"]
        self.assertEqual(len(liste), 1)
        icerde = self.c.get("/api/v1/icerdekiler", headers=self.h).get_json()["icerdekiler"]
        self.assertEqual([k["id"] for k in icerde], [self.ali])

    def test_hatali_istekler(self):
        self.assertEqual(self.c.post("/api/v1/hareketler", json={"kisi_id": 999}, headers=self.h).status_code, 400)
        self.assertEqual(self.c.post("/api/v1/hareketler", json={"kisi_id": self.ali, "tip": "Mola"},
                                     headers=self.h).status_code, 400)
        self.assertEqual(self.c.get("/api/v1/hareketler?baslangic=30.11.2026", headers=self.h).status_code, 400)
        self.assertEqual(self.c.get("/api/v1/yok", headers=self.h).status_code, 404)

    def test_durum(self):
        d = self.c.get("/api/v1/durum", headers=self.h).get_json()
        self.assertEqual((d["kayitli_kisi"], d["bugun_giris_yapan"], d["aktif_etkinlik"]), (1, 0, None))
        self.assertEqual(self.c.get("/api/v1/rapor/gunluk", headers=self.h).status_code, 404)
        self.assertIn("ı", self.c.get("/api/v1/kisiler", headers=self.h).get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
