import io
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import Image

from src import database as db
from src.web import create_app


def z(metin):
    return datetime.strptime(metin, "%Y-%m-%d %H:%M")


def png(gen=1200, yuk=1500) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (gen, yuk), (200, 40, 120)).save(b, "PNG")
    return b.getvalue()


class Temel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)

    def tearDown(self):
        self.gecici.cleanup()


class VitrinVeritabani(Temel):
    def test_seri_tek_kart_ve_bitenler_gizli(self):
        db.etkinlik_ekle("Eski", "2099-01-01", "10:00", "11:00", db_yolu=self.yol, tur="Seminer")
        db.etkinlik_ekle("Atölye", "2099-01-02", "18:00", "20:00", db_yolu=self.yol, tur="Atölye", tekrar=3, kayit_acik=True)
        db.etkinlik_ekle("Konser", "2099-01-20", "20:00", "23:00", db_yolu=self.yol, tur="Konser", sanatci="  Y   Grubu ",
                         aciklama="Açık hava\r\nkonseri")
        liste = db.vitrin_etkinlikleri(z("2099-01-01 12:00"), db_yolu=self.yol)
        self.assertEqual([e["Ad"] for e in liste], ["Atölye", "Konser"])
        self.assertEqual(liste[0]["Oturum_Sayisi"], 3)
        self.assertEqual(liste[1]["Sanatci"], "Y Grubu")
        self.assertEqual(liste[1]["Aciklama"], "Açık hava\nkonseri")
        self.assertEqual([e["Ad"] for e in db.vitrin_etkinlikleri(z("2099-01-01 12:00"), gun=7, db_yolu=self.yol)], ["Atölye"])
        self.assertEqual([e["Ad"] for e in db.vitrin_etkinlikleri(z("2099-01-01 12:00"), tur="Konser", db_yolu=self.yol)], ["Konser"])

    def test_afis_seriye_baglanir_eski_dosya_bildirilir(self):
        from src import config
        from src.web.panel import afis_klasoru
        app = create_app(self.yol, test=True)
        app.config["DB_YOLU"] = None
        with app.app_context():
            self.assertEqual(afis_klasoru(), config.VERI_KLASORU / "afisler")
        eid = db.etkinlik_ekle("Kurs", "2099-02-01", "18:00", "20:00", db_yolu=self.yol, tur="Kurs", tekrar=2, kayit_acik=True)
        self.assertEqual(db.etkinlik_afis_ayarla(eid, "a.jpg", self.yol), [])
        kod = db.etkinlik_getir(eid, self.yol)["Kayit_Kodu"]
        self.assertTrue(all(o["Afis"] == "a.jpg" for o in db.etkinlik_serisi(kod, self.yol)))
        self.assertEqual(db.etkinlik_afis_ayarla(eid, "b.jpg", self.yol), ["a.jpg"])
        self.assertEqual(db.etkinlik_afis_ayarla(eid, None, self.yol), ["b.jpg"])

    def test_kisinin_biletleri(self):
        kid = db.kullanici_ekle("Ece", "K", "Katılımcı", self.yol)
        e1 = db.etkinlik_ekle("A", "2099-03-01", "10:00", "12:00", db_yolu=self.yol, tur="Seminer")
        e2 = db.etkinlik_ekle("B", "2099-03-05", "20:00", "22:00", db_yolu=self.yol, tur="Konser", bilet_turleri_metni="Normal,VIP")
        db.katilimci_ekle(e1, kid, db_yolu=self.yol)
        db.katilimci_ekle(e2, kid, db_yolu=self.yol, bilet_turu="VIP")
        db.hareket_ekle(kid, z("2099-03-01 10:05"), db_yolu=self.yol)
        b = db.kisinin_biletleri(kid, self.yol)
        self.assertEqual([(x["Ad"], x["Bilet_Turu"], bool(x["Geldi"])) for x in b], [("A", "Normal", True), ("B", "VIP", False)])


class VitrinWeb(Temel):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        yarin = (date.today() + timedelta(days=1)).isoformat()
        self.eid = db.etkinlik_ekle("Kış Konseri", yarin, "20:00", "23:00", "Açık Hava", db_yolu=self.yol, tur="Konser",
                                    kapasite=10, kayit_acik=True, bilet_turleri_metni="Normal, VIP", sanatci="Y",
                                    aciklama="İlk paragraf\nİkinci paragraf")
        self.kod = db.etkinlik_getir(self.eid, self.yol)["Kayit_Kodu"]
        self.kid = db.hesap_olustur("Furkan", "Alp", "05321234567", "gizlisifre", self.yol)
        with self.c.session_transaction() as s:
            s["katilimci_id"] = self.kid

    def _csrf(self, yol):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(yol).get_data(as_text=True)).group(1)

    def _gir(self):
        with self.c.session_transaction() as s:
            s.clear()
        self.c.post("/giris", data={"kullanici_adi": "admin", "sifre": "gizli1234", "csrf": self._csrf("/giris")})

    def test_arama_ad_sanatci_yer_ve_turkce_harf(self):
        db.etkinlik_ekle("İstiklal Festivali", (date.today() + timedelta(days=2)).isoformat(), "15:00", "18:00", "Kampüs",
                         db_yolu=self.yol, tur="Festival", sanatci="Işık Topluluğu")
        s = self.c.get("/vitrin?q=konseri").get_data(as_text=True)
        self.assertIn("Kış Konseri", s)
        self.assertNotIn("İstiklal Festivali", s)
        self.assertIn("için 1 sonuç", s)
        self.assertIn("İstiklal Festivali", self.c.get("/vitrin?q=istiklal").get_data(as_text=True))
        self.assertIn("İstiklal Festivali", self.c.get("/vitrin?q=ışık").get_data(as_text=True))
        self.assertIn("İstiklal Festivali", self.c.get("/vitrin?q=IŞIK").get_data(as_text=True))
        self.assertIn("kampüs", self.c.get("/vitrin?q=kampüs").get_data(as_text=True).lower())
        s = self.c.get("/vitrin?q=yokboyle").get_data(as_text=True)
        self.assertIn("bulunamadı", s)

    def test_arama_html_kacirir(self):
        s = self.c.get("/vitrin", query_string={"q": "<script>alert(1)</script>"}).get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", s)

    def test_tema_isareti_ve_dugme(self):
        for yol in ("/vitrin", f"/vitrin/{self.eid}", "/hesap", f"/kayit/{self.kod}"):
            s = self.c.get(yol).get_data(as_text=True)
            self.assertIn('data-tema="koyu"', s, yol)
            self.assertIn("data-tema-degistir", s, yol)
            self.assertIn("tema.css", s, yol)
        for dosya in ("/static/tema.css", "/static/tema.js"):
            r = self.c.get(dosya)
            self.assertEqual(r.status_code, 200)
            r.close()

    def test_panel_de_ayni_temayi_kullanir(self):
        self._gir()
        for yol in ("/", "/etkinlikler", "/ayarlar"):
            s = self.c.get(yol).get_data(as_text=True)
            self.assertIn('data-tema="koyu"', s, yol)
            self.assertIn("data-tema-degistir", s, yol)

    def test_hafta_ve_tur_filtresi_cubugu(self):
        s = self.c.get("/vitrin").get_data(as_text=True)
        self.assertIn("Bu hafta", s)
        self.assertIn("Bütün etkinlikler", s)
        s = self.c.get("/vitrin?tur=Konser").get_data(as_text=True)
        self.assertIn("1 etkinlik", s)

    def test_tiyatro_turu(self):
        db.etkinlik_ekle("Oyun", (date.today() + timedelta(days=3)).isoformat(), "20:00", "22:00", db_yolu=self.yol, tur="Tiyatro")
        s = self.c.get("/vitrin?tur=Tiyatro").get_data(as_text=True)
        self.assertIn("Oyun", s)
        self.assertIn(">Tiyatro<", s)

    def test_vitrin_giris_ister_ve_sonra_ayni_sayfaya_doner(self):
        with self.c.session_transaction() as s:
            s.clear()
        r = self.c.get(f"/vitrin/{self.eid}")
        self.assertEqual(r.headers["Location"], f"/giris?sonra=/vitrin/{self.eid}")
        s = self.c.get("/giris").get_data(as_text=True)
        self.assertNotIn('role="search"', s)
        self.assertEqual(self.c.get(f"/kayit/{self.kod}").status_code, 200)

    def test_vitrin_icerik_ve_yayinci(self):
        db.ayar_kaydet("kurum_adi", "X Etkinlik", self.yol)
        s = self.c.get("/vitrin").get_data(as_text=True)
        self.assertIn('class="v-yayinci">X Etkinlik<', s)
        self.assertIn("X Etkinlik", self.c.get(f"/vitrin/{self.eid}").get_data(as_text=True).split("Düzenleyen")[1][:60])
        for parca in ("Kış Konseri", "Bilet al", "Kapıda sıra yok", "10 yer var", "Bu hafta"):
            self.assertIn(parca, s)
        self.assertIn("Kış Konseri", self.c.get("/vitrin?zaman=hafta&tur=Konser").get_data(as_text=True))
        self.assertIn("Bu seçimde etkinlik yok", self.c.get("/vitrin?tur=Spor").get_data(as_text=True))

    def test_son_yerler_uyarisi(self):
        for i in range(8):
            db.katilimci_ekle(self.eid, db.kullanici_ekle(f"K{i}", "X", "Katılımcı", self.yol), db_yolu=self.yol)
        self.assertIn("Son 2 yer", self.c.get("/vitrin").get_data(as_text=True))

    def test_detay(self):
        s = self.c.get(f"/vitrin/{self.eid}").get_data(as_text=True)
        for parca in ("Kış Konseri", "Kapılar", "19:45", "VIP", f"/kayit/{self.kod}", "İkinci paragraf", 'id="sayac"'):
            self.assertIn(parca, s)
        self.assertEqual(self.c.get("/vitrin/999").status_code, 404)

    def test_biletim(self):
        kid, qr = db.online_kayit(self.kod, "Ece", "K", self.yol, bilet_turu="VIP")
        s = self.c.get(f"/bilet/{db.baglanti_kodu_getir(kid, self.yol)}").get_data(as_text=True)
        for parca in ("Biletlerin", "Kış Konseri", "VIP", "data:image/png;base64", "Yüzünü tanıt"):
            self.assertIn(parca, s)
        self.assertEqual(self.c.get("/bilet/yanlis-kod").status_code, 404)

    def test_afis_yukle_sun_kaldir(self):
        self._gir()
        r = self.c.post(f"/etkinlikler/{self.eid}/afis", data={"csrf": self._csrf(f"/etkinlikler/{self.eid}"),
                        "afis": (io.BytesIO(png(3000, 3750)), "afis.png")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        ad = db.etkinlik_getir(self.eid, self.yol)["Afis"]
        dosya = self.yol.parent / "afisler" / ad
        with Image.open(dosya) as resim:
            self.assertEqual((resim.format, max(resim.size)), ("JPEG", 1600))
        r = self.c.get(f"/afis/{ad}")
        self.assertEqual(r.status_code, 200)
        r.close()
        self.assertEqual(self.c.get("/afis/..%2Ft.db").status_code, 404)
        self.assertIn(ad, self.c.get("/vitrin").get_data(as_text=True))
        self.c.post(f"/etkinlikler/{self.eid}/afis", data={"csrf": self._csrf(f"/etkinlikler/{self.eid}"), "kaldir": "1"})
        self.assertIsNone(db.etkinlik_getir(self.eid, self.yol)["Afis"])
        self.assertFalse(dosya.exists())

    def test_bozuk_afis_reddedilir(self):
        self._gir()
        r = self.c.post(f"/etkinlikler/{self.eid}/afis", data={"csrf": self._csrf(f"/etkinlikler/{self.eid}"),
                        "afis": (io.BytesIO(b"resim degil"), "x.jpg")}, content_type="multipart/form-data",
                        follow_redirects=True)
        self.assertIn("Afiş okunamadı", r.get_data(as_text=True))
        self.assertIsNone(db.etkinlik_getir(self.eid, self.yol)["Afis"])

    def test_form_sanatci_aciklama(self):
        self._gir()
        self.c.post(f"/etkinlikler/{self.eid}", data={"csrf": self._csrf(f"/etkinlikler/{self.eid}"), "ad": "Kış Konseri",
                    "tarih": (date.today() + timedelta(days=1)).isoformat(), "baslangic": "20:00", "bitis": "23:00",
                    "tur": "Konser", "sanatci": "Z Orkestrası", "aciklama": "Yeni metin", "bilet_turleri": "Normal"})
        e = db.etkinlik_getir(self.eid, self.yol)
        self.assertEqual((e["Sanatci"], e["Aciklama"]), ("Z Orkestrası", "Yeni metin"))
