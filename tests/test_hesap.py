import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from src import database as db
from src.web import create_app
from src.web import panel as panel_modulu


class Temel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)

    def tearDown(self):
        self.gecici.cleanup()


class HesapVeritabani(Temel):
    def test_telefon_bicimleri(self):
        for metin in ("0532 123 45 67", "+90 (532) 123-4567", "5321234567", "905321234567"):
            self.assertEqual(db.telefon_normallestir(metin), "5321234567")
        for kotu in ("0212 123 45 67", "12345", "", "0532 123 45"):
            with self.assertRaises(ValueError):
                db.telefon_normallestir(kotu)
        self.assertEqual(db.telefon_goster("5321234567"), "0532 123 45 67")

    def test_olustur_dogrula_ve_ozet_sizmaz(self):
        kid = db.hesap_olustur("Furkan", "Alp", "0532 123 45 67", "gizlisifre", self.yol)
        k = db.hesap_dogrula("+90 532 123 4567", "gizlisifre", self.yol)
        self.assertEqual(k["Kullanici_ID"], kid)
        self.assertIsNone(db.hesap_dogrula("05321234567", "yanlis-sifre", self.yol))
        self.assertIsNone(db.hesap_dogrula("bozuk", "gizlisifre", self.yol))
        for kayit in [k, db.kullanici_getir(kid, self.yol), *db.kullanicilari_listele(self.yol)]:
            self.assertNotIn("Sifre_Ozeti", kayit)
            self.assertNotIn("gizlisifre", str(kayit))
        with db.baglanti(self.yol) as conn:
            ozet = conn.execute("SELECT Sifre_Ozeti FROM KULLANICI").fetchone()[0]
        self.assertNotIn("gizlisifre", ozet)

    def test_ayni_telefon_iki_hesap_olamaz(self):
        db.hesap_olustur("A", "B", "05321234567", "12345678", self.yol)
        with self.assertRaises(ValueError):
            db.hesap_olustur("C", "D", "0532 123 45 67", "12345678", self.yol)
        with self.assertRaises(ValueError):
            db.hesap_olustur("C", "D", "05329999999", "kisa", self.yol)

    def test_formla_kayitli_kisi_hesap_baglar(self):
        kid = db.kullanici_ekle("Ece", "K", "Katılımcı", self.yol)
        db.hesap_bagla(kid, "05551112233", "12345678", self.yol)
        self.assertEqual(db.hesap_dogrula("05551112233", "12345678", self.yol)["Kullanici_ID"], kid)
        with self.assertRaises(ValueError):
            db.hesap_bagla(kid, "05551112244", "12345678", self.yol)

    def test_sifre_degistir_ve_sifirla(self):
        kid = db.hesap_olustur("A", "B", "05321234567", "eski-sifre", self.yol)
        with self.assertRaises(ValueError):
            db.hesap_sifre_degistir(kid, "yanlis", "yeni-sifre", self.yol)
        db.hesap_sifre_degistir(kid, "eski-sifre", "yeni-sifre", self.yol)
        self.assertTrue(db.hesap_dogrula("05321234567", "yeni-sifre", self.yol))
        db.hesap_sifre_degistir(kid, None, "gorevli-verdi", self.yol)
        self.assertTrue(db.hesap_dogrula("05321234567", "gorevli-verdi", self.yol))

    def test_eski_veritabani_yukseltilir(self):
        with db.baglanti(self.yol) as conn:
            conn.execute("DROP INDEX idx_kullanici_telefon")
        db.veritabanini_olustur(self.yol)
        db.hesap_olustur("A", "B", "05321234567", "12345678", self.yol)
        with self.assertRaises(ValueError):
            db.hesap_olustur("C", "D", "05321234567", "12345678", self.yol)


class HesapWeb(Temel):
    def setUp(self):
        super().setUp()
        panel_modulu._giris_hatalari.clear()
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        yarin = (date.today() + timedelta(days=1)).isoformat()
        self.eid = db.etkinlik_ekle("Y Konseri", yarin, "20:00", "23:00", db_yolu=self.yol, tur="Konser", kayit_acik=True,
                                    bilet_turleri_metni="Normal, VIP")
        self.kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]

    def _csrf(self, yol):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(yol).get_data(as_text=True)).group(1)

    def _kaydol(self, telefon="0532 123 45 67", sifre="gizlisifre"):
        return self.c.post("/hesap/kayit", data={"csrf": self._csrf("/hesap/kayit"), "ad": "Furkan", "soyad": "Alp",
                           "telefon": telefon, "sifre": sifre, "sifre2": sifre, "aydinlatma": "1"})

    def test_kayit_giris_cikis(self):
        r = self._kaydol()
        self.assertIn('href="/vitrin">Kaydettim', r.get_data(as_text=True))
        s = self.c.get("/hesap").get_data(as_text=True)
        self.assertIn("Merhaba, Furkan", s)
        self.assertIn("0532 123 45 67", s)
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        self.assertIn("/giris", self.c.get("/hesap").headers["Location"])
        r = self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "5321234567", "sifre": "gizlisifre"})
        self.assertIn("/vitrin", r.headers["Location"])
        self.assertIn("Biletlerim", self.c.get("/vitrin").get_data(as_text=True))

    def test_oturumlar_ayri(self):
        self._kaydol()
        self.assertIn("/giris", self.c.get("/etkinlikler").headers["Location"])
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": self._csrf("/giris")})
        self.assertEqual(self.c.get("/etkinlikler").status_code, 200)
        self.assertIn("/giris", self.c.get("/hesap").headers["Location"])

    def test_hatali_denemelerde_kilit(self):
        self._kaydol()
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        for _ in range(5):
            s = self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "05321234567",
                                            "sifre": "yanlis"}).get_data(as_text=True)
        self.assertIn("hatalı", s)
        s = self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "05321234567",
                                        "sifre": "gizlisifre"}).get_data(as_text=True)
        self.assertIn("Çok fazla hatalı deneme", s)

    def _giris(self, kimlik, sifre, yol="/giris"):
        return self.c.post(yol, data={"csrf": self._csrf("/giris"), "kimlik": kimlik, "sifre": sifre})

    def test_tek_giris_katilimci_telefonla(self):
        self._kaydol()
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        r = self._giris("0532 123 45 67", "gizlisifre")
        self.assertTrue(r.headers["Location"].endswith("/vitrin"))
        self.assertTrue(self.c.get("/").headers["Location"].endswith("/vitrin"))
        self.assertEqual(self.c.get("/hesap").status_code, 200)
        self.assertIn("/giris", self.c.get("/etkinlikler").headers["Location"])

    def test_tek_giris_yonetici_kullanici_adiyla(self):
        r = self._giris("admin", "gizli1234")
        self.assertEqual(r.headers["Location"], "/")
        self.assertEqual(self.c.get("/etkinlikler").status_code, 200)
        self.assertIn("/giris", self.c.get("/hesap").headers["Location"])

    def test_tek_giris_hata_mesaji_tek(self):
        self._kaydol()
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        a = self._giris("admin", "yanlis").get_data(as_text=True)
        b = self._giris("kimsekimse", "yanlis").get_data(as_text=True)
        c = self._giris("0532 123 45 67", "yanlis").get_data(as_text=True)
        for s in (a, b, c):
            self.assertIn("Bilgiler hatalı", s)

    def test_tek_giris_sonra_yonlendirir_ve_dis_siteye_gitmez(self):
        self._kaydol()
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        t = self._csrf("/giris")
        r = self.c.post("/giris?sonra=//kotu.site", data={"csrf": t, "kimlik": "5321234567", "sifre": "gizlisifre"})
        self.assertTrue(r.headers["Location"].endswith("/vitrin"))
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        r = self.c.post("/giris?sonra=/vitrin", data={"csrf": self._csrf("/giris"), "kimlik": "5321234567", "sifre": "gizlisifre"})
        self.assertEqual(r.headers["Location"], "/vitrin")

    def test_yonetici_denemeleri_de_kilitlenir(self):
        for _ in range(5):
            self._giris("admin", "yanlis")
        s = self._giris("admin", "gizli1234").get_data(as_text=True)
        self.assertIn("Çok fazla hatalı deneme", s)

    def test_eski_hesap_giris_adresi_yonlenir(self):
        r = self.c.get("/hesap/giris?sonra=/hesap")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/giris", r.headers["Location"])
        self._kaydol()
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        r = self.c.post("/hesap/giris", data={"csrf": self._csrf("/giris"), "telefon": "5321234567", "sifre": "gizlisifre"})
        self.assertTrue(r.headers["Location"].endswith("/vitrin"))

    def test_giris_sayfasinda_tek_form(self):
        s = self.c.get("/giris").get_data(as_text=True)
        self.assertIn('name="kimlik"', s)
        self.assertEqual(s.count('method="post"'), 1)

    def test_tek_tikla_kayit(self):
        self._kaydol()
        s = self.c.get(f"/kayit/{self.kod}").get_data(as_text=True)
        self.assertIn("Furkan Alp olarak kaydol", s)
        r = self.c.post(f"/kayit/{self.kod}", data={"csrf": self._csrf(f"/kayit/{self.kod}"), "hizli": "1", "bilet_turu": "VIP"})
        self.assertIn("/hesap", r.headers["Location"])
        self.assertEqual(db.katilimcilar(self.eid, self.yol)[0]["Bilet_Turu"], "VIP")
        self.assertIn("Zaten kayıtlısın", self.c.get(f"/kayit/{self.kod}").get_data(as_text=True))
        self.assertIn("Biletin var", self.c.get(f"/vitrin/{self.eid}").get_data(as_text=True))
        self.assertIn("Y Konseri", self.c.get("/hesap").get_data(as_text=True))

    def test_bilet_sayfasindan_hesap_olustur(self):
        kid, _ = db.online_kayit(self.kod, "Ece", "K", self.yol)
        qr = db.baglanti_kodu_getir(kid, self.yol)
        self.assertIn("Hesabımı oluştur", self.c.get(f"/bilet/{qr}").get_data(as_text=True))
        r = self.c.post(f"/bilet/{qr}/hesap", data={"csrf": self._csrf(f"/bilet/{qr}"), "telefon": "05551112233",
                                                     "sifre": "12345678", "sifre2": "12345678"})
        self.assertIn('href="/hesap">Kaydettim', r.get_data(as_text=True))
        self.assertIn("Y Konseri", self.c.get("/hesap").get_data(as_text=True))
        self.assertIn("/hesap", self.c.get(f"/bilet/{qr}").headers["Location"])

    def test_hesap_silme_sifre_ister(self):
        self._kaydol()
        self.c.post("/hesap/sil", data={"csrf": self._csrf("/hesap?bolum=ayarlar"), "sifre": "yanlis"})
        self.assertEqual(len(db.kullanicilari_listele(self.yol)), 1)
        r = self.c.post("/hesap/sil", data={"csrf": self._csrf("/hesap?bolum=ayarlar"), "sifre": "gizlisifre"})
        self.assertIn("/giris", r.headers["Location"])
        self.assertEqual(db.kullanicilari_listele(self.yol), [])

    def test_duzenleyici_sifre_sifirlar(self):
        self._kaydol()
        kid = db.kullanicilari_listele(self.yol)[0]["Kullanici_ID"]
        self.c.post("/hesap/cikis", data={"csrf": self._csrf("/hesap")})
        self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": self._csrf("/giris")})
        self.assertIn("0532 123 45 67", self.c.get(f"/kisiler/{kid}/duzenle").get_data(as_text=True))
        s = self.c.post(f"/kisiler/{kid}/sifre-kodu", data={"csrf": self._csrf(f"/kisiler/{kid}/duzenle")})
        kod = re.search(r'kod-goster buyuk">([A-Z0-9-]+)<', s.get_data(as_text=True)).group(1)
        self.assertEqual(s.headers["Cache-Control"], "no-store")
        self.assertNotIn(kod, self.c.get(f"/kisiler/{kid}/duzenle").get_data(as_text=True))
        self.c.post("/sifremi-unuttum", data={"csrf": self._csrf("/sifremi-unuttum?adim=kod"), "kimlik": "0532 123 45 67",
                                              "kod": kod.lower(), "yeni": "kendi-sifresi", "yeni2": "kendi-sifresi"})
        self.assertTrue(db.hesap_dogrula("05321234567", "kendi-sifresi", self.yol))
