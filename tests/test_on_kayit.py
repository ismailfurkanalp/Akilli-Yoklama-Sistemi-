import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from src import config, database as db, yuz_isleme, yuz_on_kayit
from src.web import create_app

RNG = np.random.default_rng(3)
KISI = RNG.normal(0, 0.1, 128)


def jpeg(etiket: int) -> bytes:
    im = np.full((800, 600, 3), 200, np.uint8)
    im[:40, :40] = etiket
    return cv2.imencode(".png", im)[1].tobytes()


def sahte_bul(kare, vektor_cikar=True, olcek=1.0):
    e = int(kare[5, 5, 0])
    h = kare.shape[0]
    buyuk = yuz_isleme.Yuz(100, 400, 100 + int(h * .4), 200, KISI + RNG.normal(0, 0.02, 128))
    if e == 10:  return [buyuk]
    if e == 20:  return []
    if e == 30:  return [buyuk, buyuk]
    if e == 40:  return [yuz_isleme.Yuz(100, 140, 140, 100, KISI)]
    if e == 50:  return [yuz_isleme.Yuz(100, 400, 100 + int(h * .4), 200, -KISI * 8)]
    return []


@mock.patch.object(yuz_isleme, "yuzleri_bul", sahte_bul)
class Modul(unittest.TestCase):
    def test_bes_iyi_fotograf(self):
        v, d = yuz_on_kayit.on_kayit_vektoru([jpeg(10)] * 5)
        self.assertEqual(v.shape, (128,))
        self.assertEqual(d, ["Tamam"] * 5)
        self.assertLess(float(np.linalg.norm(v - KISI)), 0.15)

    def test_bir_kotu_fotograf_tolere_edilir(self):
        _, d = yuz_on_kayit.on_kayit_vektoru([jpeg(10)] * 4 + [jpeg(20)])
        self.assertIn("Yüz bulunamadı", d[4])

    def test_yetersiz_ve_hatali_fotograflar(self):
        with self.assertRaises(yuz_on_kayit.OnKayitHatasi) as h:
            yuz_on_kayit.on_kayit_vektoru([jpeg(10)] * 3 + [jpeg(30), jpeg(40)])
        self.assertIn("birden fazla", h.exception.durumlar[3])
        self.assertIn("küçük", h.exception.durumlar[4])
        with self.assertRaises(yuz_on_kayit.OnKayitHatasi):
            yuz_on_kayit.on_kayit_vektoru([b"bozuk"] * 5)

    def test_baska_kisinin_fotografi_reddedilir(self):
        with self.assertRaisesRegex(yuz_on_kayit.OnKayitHatasi, "aynı kişiye"):
            yuz_on_kayit.on_kayit_vektoru([jpeg(10)] * 4 + [jpeg(50)])

    def test_fotograf_listesi_bellekten_temizlenir(self):
        liste = [jpeg(10)] * 5
        yuz_on_kayit.on_kayit_vektoru(liste)
        self.assertEqual(liste, [])


@mock.patch.object(yuz_isleme, "yuzleri_bul", sahte_bul)
class Web(unittest.TestCase):
    def setUp(self):
        self.gecici = tempfile.TemporaryDirectory()
        self.yol = Path(self.gecici.name) / "t.db"
        self.app = create_app(self.yol, test=True)
        self.c = self.app.test_client()
        db.yonetici_ekle("admin", "gizli1234", self.yol)
        eid = db.etkinlik_ekle("Bahar Konseri", "2099-05-01", "20:00", "23:00", db_yolu=self.yol, tur="Konser",
                               kayit_acik=True)
        self.kid, self.qr = db.online_kayit(db.etkinlik_getir(eid, self.yol)["Kayit_Kodu"], "Ayşe", "Demir", self.yol)
        self.adres = db.baglanti_kodu_getir(self.kid, self.yol)

    def tearDown(self):
        self.gecici.cleanup()

    def _gonder(self, fotolar, riza="1"):
        sayfa = self.c.get(f"/yuz/{self.adres}").get_data(as_text=True)
        t = re.search(r'name="csrf" value="([^"]+)"', sayfa).group(1)
        veri = {"csrf": t, "riza": riza, "foto": [(__import__("io").BytesIO(f), f"f{i}.jpg") for i, f in enumerate(fotolar)]}
        return self.c.post(f"/yuz/{self.adres}", data=veri, content_type="multipart/form-data")

    def test_sayfa_ve_gecersiz_kod(self):
        self.assertIn("Yüzünü tanıt", self.c.get(f"/yuz/{self.adres}").get_data(as_text=True))
        self.assertEqual(self.c.get("/yuz/uydurma-kod").status_code, 404)

    def test_rizasiz_kaydedilmez(self):
        r = self._gonder([jpeg(10)] * 5, riza="")
        self.assertEqual(r.status_code, 400)
        self.assertIsNone(db.yuz_vektoru_getir(self.kid, self.yol))

    def test_basarili_tanitma_ve_silme(self):
        r = self._gonder([jpeg(10)] * 5)
        self.assertTrue(r.get_json()["tamam"], r.get_json())
        self.assertIsNotNone(db.yuz_vektoru_getir(self.kid, self.yol))
        k = next(k for k in db.kullanicilari_listele(self.yol) if k["Kullanici_ID"] == self.kid)
        self.assertIsNotNone(k["Izin_Tarihi"])
        self.assertIn("zaten tanıtılmış", self.c.get(f"/yuz/{self.adres}").get_data(as_text=True))
        sayfa = self.c.get(f"/yuz/{self.adres}").get_data(as_text=True)
        t = re.search(r'name="csrf" value="([^"]+)"', sayfa).group(1)
        self.c.post(f"/yuz/{self.adres}/sil", data={"csrf": t})
        self.assertIsNone(db.yuz_vektoru_getir(self.kid, self.yol))

    def test_hatali_fotograflar_isaretlenir(self):
        r = self._gonder([jpeg(10)] * 3 + [jpeg(20), jpeg(30)])
        self.assertEqual(r.status_code, 422)
        j = r.get_json()
        self.assertFalse(j["tamam"])
        self.assertEqual(j["durumlar"][:3], ["Tamam"] * 3)
        self.assertIsNone(db.yuz_vektoru_getir(self.kid, self.yol))

    def test_kayit_sonrasi_sayfada_baglanti(self):
        e = db.etkinlik_ekle("Festival", "2099-06-01", "12:00", "23:00", db_yolu=self.yol, tur="Festival", kayit_acik=True)
        kod = db.etkinlik_getir(e, self.yol)["Kayit_Kodu"]
        sayfa = self.c.get(f"/kayit/{kod}").get_data(as_text=True)
        t = re.search(r'name="csrf" value="([^"]+)"', sayfa).group(1)
        r = self.c.post(f"/kayit/{kod}", data={"ad": "Can", "soyad": "Kaya", "aydinlatma": "1", "yuz": "1", "csrf": t})
        self.assertRegex(r.get_data(as_text=True), r'href="/yuz/[^"]+"')


if __name__ == "__main__":
    unittest.main()
