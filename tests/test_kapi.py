import io
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from src import config, database as db, kapi, yuz_isleme
from src.web import create_app
from src.web.panel import qr_png


def jpg(kare) -> bytes:
    return cv2.imencode(".jpg", kare)[1].tobytes()


BOS = jpg(np.full((480, 640, 3), 90, np.uint8))


def qr_karesi(metin: str) -> bytes:
    qr = cv2.imdecode(np.frombuffer(qr_png(metin, 8), np.uint8), cv2.IMREAD_COLOR)
    y, g = qr.shape[:2]
    m = cv2.getPerspectiveTransform(np.float32([[0, 0], [g, 0], [g, y], [0, y]]),
                                    np.float32([[420, 170], [760, 205], [735, 545], [400, 500]]))
    return jpg(cv2.warpPerspective(qr, m, (1280, 720), borderValue=(70, 80, 90)))


class Temel(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        db.veritabanini_olustur(self.yol)
        self.simdi = datetime.now()
        self.k = kapi.KapiKamerasi()
        self.kid = db.kullanici_ekle("Furkan", "Alp", "Katılımcı", self.yol)
        self.qr = qr_karesi(config.QR_ONEK + db.qr_kodu_getir(self.kid, db_yolu=self.yol))

    def tearDown(self):
        self.gecici.cleanup()

    def etkinlik(self, gun=0, **ek):
        t = (self.simdi + timedelta(days=gun)).strftime("%Y-%m-%d")
        return db.etkinlik_ekle("Konser", t, "00:00" if not gun else "20:00", "23:59", db_yolu=self.yol, tur="Konser", kayit_acik=True, **ek)

    def hareket(self):
        return [(h["Tip"], h["Yontem"], h["Etkinlik_ID"]) for h in db.yoklamalari_listele(db_yolu=self.yol)]


class QrIleGecis(Temel):
    def test_bileti_olan_gecer_ikinci_kez_gecemez(self):
        e = self.etkinlik()
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        s = self.k.isle(self.qr, db_yolu=self.yol, simdi=100)
        self.assertEqual((s["durum"], s["ad"], s["yontem"]), ("gecti", "Furkan", "QR"))
        self.assertEqual(self.k.isle(self.qr, db_yolu=self.yol, simdi=102)["durum"], "goruldu")
        self.assertEqual(self.k.isle(self.qr, db_yolu=self.yol, simdi=200)["durum"], "iceride")
        self.assertEqual(self.hareket(), [("Giriş", "QR", e)])

    def test_cikis_kapisi(self):
        e = self.etkinlik()
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        self.assertEqual(self.k.isle(self.qr, "cikis", db_yolu=self.yol, simdi=100)["durum"], "disarida")
        self.k.isle(self.qr, "giris", db_yolu=self.yol, simdi=200)
        self.assertEqual(self.k.isle(self.qr, "cikis", db_yolu=self.yol, simdi=300)["durum"], "cikti")
        self.assertEqual(db.etkinlik_icerdekiler(e, self.yol), [])

    def test_biletsiz_gecemez(self):
        e = self.etkinlik()
        self.assertEqual(self.k.isle(self.qr, db_yolu=self.yol, simdi=100)["durum"], "biletsiz")
        self.assertEqual(self.hareket(), [])
        self.assertEqual(db.giris_redleri(e, db_yolu=self.yol)[0]["Sebep"], "Bu etkinliğe bileti yok")

    def test_kapi_kapaliyken_yazmaz_ve_bileti_soyler(self):
        e = self.etkinlik(gun=3)
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        s = self.k.isle(self.qr, db_yolu=self.yol, simdi=100)
        self.assertEqual((s["durum"], s["bilet"]["ad"], s["bilet"]["kapi"]), ("kapali", "Konser", "19:45"))
        self.assertEqual(self.hareket(), [])

    def test_vip_alani(self):
        e = self.etkinlik(bilet_turleri_metni="Normal, VIP")
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol, bilet_turu="Normal")
        self.assertEqual(self.k.isle(self.qr, alan="VIP", db_yolu=self.yol, simdi=100)["durum"], "yetkisiz")

    def test_yabanci_qr_ve_bos_kare(self):
        self.assertEqual(self.k.isle(qr_karesi("https://ornek.com"), db_yolu=self.yol, simdi=100)["durum"], "gecersiz_qr")
        with mock.patch.object(yuz_isleme, "yuzleri_bul", return_value=[]):
            self.assertEqual(self.k.isle(BOS, db_yolu=self.yol)["durum"], "bos")
        self.assertEqual(self.k.isle(b"bozuk", db_yolu=self.yol)["durum"], "bos")


class YuzIleGecis(Temel):
    def kare(self, vektor, simdi):
        with mock.patch.object(yuz_isleme, "yuzleri_bul", return_value=[yuz_isleme.Yuz(100, 300, 300, 100, vektor)]):
            return self.k.isle(BOS, db_yolu=self.yol, simdi=simdi)

    def test_uc_karede_onaylanir(self):
        v = np.random.default_rng(1).normal(0, .1, 128)
        db.yuz_vektoru_kaydet(self.kid, v, self.yol)
        e = self.etkinlik()
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        self.assertEqual([self.kare(v, 100 + i)["durum"] for i in range(3)], ["bakiliyor", "bakiliyor", "gecti"])
        self.assertEqual(self.hareket(), [("Giriş", "Yüz", e)])

    def test_tanimayinca_qr_istenir(self):
        self.etkinlik()
        d = [self.kare(np.full(128, .5), 100 + i)["durum"] for i in range(4)]
        self.assertEqual(d[-1], "taninmadi")
        self.assertEqual(self.hareket(), [])

    def test_eski_bileti_olan_yuzunu_yenilerse_silinmez(self):
        e = db.etkinlik_ekle("Eski", (self.simdi - timedelta(days=20)).strftime("%Y-%m-%d"), "10:00", "11:00", db_yolu=self.yol)
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        db.yuz_vektoru_kaydet(self.kid, np.zeros(128), self.yol)
        self.assertEqual(db.suresi_dolan_yuzleri_sil(db_yolu=self.yol), [])
        self.assertEqual(db.suresi_dolan_yuzleri_sil(self.simdi + timedelta(days=2), db_yolu=self.yol), [self.kid])


class KapiSayfasi(Temel):
    def setUp(self):
        super().setUp()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        self.c = create_app(self.yol, test=True).test_client()

    def _csrf(self, yol):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(yol).get_data(as_text=True)).group(1)

    def _kare(self, csrf, veri):
        return self.c.post("/kapi/kare", data={"csrf": csrf, "yon": "giris", "kare": (io.BytesIO(veri), "k.jpg")}, content_type="multipart/form-data")

    def test_bastan_sona(self):
        e = self.etkinlik(kapasite=50)
        db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        kod = db.qr_kodu_getir(self.kid, db_yolu=self.yol)
        self.assertEqual(self._kare(self._csrf("/giris"), self.qr).status_code, 302)
        self.assertEqual(self.c.get(f"/bilet/{kod}/durum").get_json()["girisler"], {})
        self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "admin", "sifre": "gizli1234"})
        s = self.c.get(f"/kapi?etkinlik={e}").get_data(as_text=True)
        for parca in ("Giriş yapabilirsiniz", "QR kodunuzu okutun", 'id="video"'):
            self.assertIn(parca, s)
        self.assertIn("<title>Konser kapısı", s)
        self.assertEqual(self._kare("yanlis", self.qr).status_code, 400)
        c = self._kare(self._csrf("/etkinlikler"), self.qr).get_json()
        self.assertEqual(c["durum"], "gecti")
        d = self.c.get(f"/kapi/durum?son={c['son']}").get_json()
        self.assertIsNone(d["olay"])
        self.assertEqual((d["etkinlik"]["kayitli"], d["etkinlik"]["gelen"]), (1, 1))
        self.assertIn(str(e), self.c.get(f"/bilet/{kod}/durum").get_json()["girisler"])

    def test_etkinlik_secilir(self):
        a = self.etkinlik()
        b = db.etkinlik_ekle("Aynı Anda Seminer", self.simdi.strftime("%Y-%m-%d"), "00:00", "23:59", db_yolu=self.yol, tur="Seminer", kayit_acik=True)
        g = self.etkinlik(gun=5)
        for e in (b, g):
            db.katilimci_ekle(e, self.kid, db_yolu=self.yol)
        self.c.post("/giris", data={"csrf": self._csrf("/giris"), "kimlik": "admin", "sifre": "gizli1234"})
        s = self.c.get("/kapi").get_data(as_text=True)
        self.assertIn("Hangi etkinliğin kapısı?", s)
        self.assertLess(s.index("Kapıyı aç"), s.index("Şimdi dene"))
        self.assertEqual(self.c.get("/kapi?etkinlik=999").status_code, 404)
        csrf = self._csrf("/etkinlikler")
        def kare(e, **ek):
            return self.c.post("/kapi/kare", data={"csrf": csrf, "etkinlik": e, "kare": (io.BytesIO(self.qr), "k.jpg"), **ek},
                               content_type="multipart/form-data").get_json()
        self.assertEqual(kare(a)["durum"], "biletsiz")
        self.assertEqual((kare(b)["durum"], kare(g)["durum"]), ("gecti", "kapali"))
        self.assertEqual(self.c.get(f"/kapi/durum?etkinlik={a}").get_json()["etkinlik"]["gelen"], 0)
        self.assertEqual(self.c.get(f"/kapi/durum?etkinlik={b}").get_json()["etkinlik"]["gelen"], 1)
        self.k.son.clear()
        self.assertEqual(self.k.isle(self.qr, db_yolu=self.yol, etkinlik_id=g, erken=True)["durum"], "gecti")


if __name__ == "__main__":
    unittest.main()
