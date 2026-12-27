from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import cv2
import numpy as np

from src import config, database as db, yuz_isleme as yi

ONAY_KARE_SAYISI = 3
TANINMAYAN_KARE = 4
SESSIZ_SN = 12
EN_BUYUK_KENAR = 1280
YONLER = {"giris": "Giriş", "cikis": "Çıkış"}


def kare_oku(veri: bytes) -> np.ndarray | None:
    if not veri:
        return None
    kare = cv2.imdecode(np.frombuffer(veri, np.uint8), cv2.IMREAD_COLOR)
    if kare is None:
        return None
    oran = EN_BUYUK_KENAR / max(kare.shape[:2])
    return cv2.resize(kare, None, fx=oran, fy=oran, interpolation=cv2.INTER_AREA) if oran < 1 else kare


def qr_oku(kare: np.ndarray) -> str | None:
    gri = cv2.cvtColor(kare, cv2.COLOR_BGR2GRAY)
    okuyucular = [cv2.QRCodeDetector]
    if hasattr(cv2, "QRCodeDetectorAruco"):
        okuyucular.append(cv2.QRCodeDetectorAruco)
    for okuyucu in okuyucular:
        try:
            metin = okuyucu().detectAndDecode(gri)[0]
        except cv2.error:
            continue
        if metin:
            return metin
    return None


def kapi_saati(etkinlik: dict) -> str:
    return (datetime.strptime(etkinlik["Baslangic"], "%H:%M")
            - timedelta(minutes=config.ETKINLIK_ERKEN_GIRIS_DK)).strftime("%H:%M")


def etkinlik_zamani(etkinlik: dict, simdi: datetime | None = None) -> str:
    an = (simdi or datetime.now()).strftime("%Y-%m-%d %H:%M")
    if an > f"{etkinlik['Tarih']} {etkinlik['Bitis']}":
        return "bitti"
    acilis = datetime.strptime(f"{etkinlik['Tarih']} {etkinlik['Baslangic']}", "%Y-%m-%d %H:%M") \
        - timedelta(minutes=config.ETKINLIK_ERKEN_GIRIS_DK)
    return "acik" if an >= acilis.strftime("%Y-%m-%d %H:%M") else "erken"


def siradaki_bilet(kid: int, db_yolu=None) -> dict | None:
    simdi = datetime.now().strftime("%Y-%m-%d %H:%M")
    return next((b for b in db.kisinin_biletleri(kid, db_yolu) if f"{b['Tarih']} {b['Bitis']}" > simdi), None)


def gecis(kisi: dict, yontem: str, yon: str = "giris", alan: str | None = None, db_yolu=None,
          etkinlik_id: int | None = None, erken: bool = False) -> dict:
    kid = kisi["Kullanici_ID"]
    sonuc = {"ad": kisi["Ad"], "soyad": kisi["Soyad"], "yontem": yontem, "saat": datetime.now().strftime("%H:%M")}
    etkinlik = db.etkinlik_getir(etkinlik_id, db_yolu) if etkinlik_id else db.aktif_etkinlik(db_yolu=db_yolu)
    zaman = etkinlik_zamani(etkinlik) if etkinlik else "erken"
    if zaman == "bitti":
        return sonuc | {"durum": "bitti", "etkinlik": etkinlik["Ad"]}
    if not etkinlik or (zaman == "erken" and not erken):
        b = siradaki_bilet(kid, db_yolu)
        return sonuc | {"durum": "kapali", "bilet": {"ad": b["Ad"], "tarih": b["Tarih"], "kapi": kapi_saati(b)} if b else None}
    eid = etkinlik["Etkinlik_ID"]
    sonuc["etkinlik"] = etkinlik["Ad"]
    if db.liste_modu(etkinlik):
        bilet = next((k for k in db.katilimcilar(eid, db_yolu) if k["Kullanici_ID"] == kid), None)
        if not bilet:
            db.giris_reddi_ekle(kid, eid, alan or config.GENEL_ALAN, "Bu etkinliğe bileti yok", db_yolu=db_yolu)
            return sonuc | {"durum": "biletsiz"}
        sonuc["bilet_turu"] = bilet["Bilet_Turu"]
    izinli, sebep = db.alan_yetkisi(kid, etkinlik, alan, db_yolu)
    if not izinli:
        db.giris_reddi_ekle(kid, eid, alan, sebep, db_yolu=db_yolu)
        return sonuc | {"durum": "yetkisiz", "sebep": sebep, "alan": alan}
    iceride = next((k for k in db.etkinlik_icerdekiler(eid, db_yolu) if k["Kullanici_ID"] == kid), None)
    if yon == "giris" and iceride and not alan:
        return sonuc | {"durum": "iceride", "saat": iceride["Saat"]}
    if yon == "cikis" and not iceride:
        return sonuc | {"durum": "disarida"}
    db.hareket_ekle(kid, tip=YONLER[yon], bekleme_kontrol=False, db_yolu=db_yolu, yontem=yontem, etkinlik_id=eid, alan=alan)
    return sonuc | {"durum": "gecti" if yon == "giris" else "cikti"}


class KapiKamerasi:
    def __init__(self):
        self.kilit = threading.Lock()
        self.ardisik: tuple[int | None, int] = (None, 0)
        self.taninmayan = 0
        self.son: dict = {}
        self.secim: dict = {}

    def _sessiz_mi(self, anahtar, simdi: float) -> bool:
        return simdi - self.son.get(anahtar, -1e9) < SESSIZ_SN

    def isle(self, veri: bytes, yon: str = "giris", alan: str | None = None, db_yolu=None, simdi: float | None = None,
             etkinlik_id: int | None = None, erken: bool = False) -> dict:
        kare = kare_oku(veri)
        if kare is None:
            return {"durum": "bos"}
        with self.kilit:
            self.secim = {"etkinlik_id": etkinlik_id, "erken": erken}
            simdi = time.time() if simdi is None else simdi
            self.son = {a: t for a, t in self.son.items() if simdi - t < SESSIZ_SN}
            metin = qr_oku(kare)
            return self._qr(metin, yon, alan, db_yolu, simdi) if metin else self._yuz(kare, yon, alan, db_yolu, simdi)

    def _sonuclandir(self, kisi, yontem, yon, alan, db_yolu, simdi) -> dict:
        anahtar = (kisi["Kullanici_ID"], yon, alan)
        if self._sessiz_mi(anahtar, simdi):
            self.son[anahtar] = simdi
            return {"durum": "goruldu", "ad": kisi["Ad"]}
        self.son[anahtar] = simdi
        self.ardisik, self.taninmayan = (None, 0), 0
        return gecis(kisi, yontem, yon, alan, db_yolu, **self.secim)

    def _qr(self, metin, yon, alan, db_yolu, simdi) -> dict:
        kisi = db.qr_ile_kullanici(metin, db_yolu)
        if kisi:
            return self._sonuclandir(kisi, "QR", yon, alan, db_yolu, simdi)
        if self._sessiz_mi("qr", simdi):
            return {"durum": "bos"}
        self.son["qr"] = simdi
        return {"durum": "gecersiz_qr"}

    def _yuz(self, kare, yon, alan, db_yolu, simdi) -> dict:
        yuzler = yi.yuzleri_bul(kare)
        if not yuzler:
            self.ardisik, self.taninmayan = (None, 0), 0
            return {"durum": "bos"}
        yuz = max(yuzler, key=lambda y: y.alan)
        kutu = [round(v, 4) for v in (yuz.sol / kare.shape[1], yuz.ust / kare.shape[0],
                                      (yuz.sag - yuz.sol) / kare.shape[1], (yuz.alt - yuz.ust) / kare.shape[0])]
        kisiler, matris = db.tum_yuz_vektorleri(db_yolu)
        i, _ = yi.en_yakin_eslesme(yuz.vektor, matris)
        if i is None:
            self.ardisik = (None, 0)
            self.taninmayan += 1
            return {"durum": "taninmadi" if self.taninmayan >= TANINMAYAN_KARE else "bakiliyor", "kutu": kutu}
        kisi, self.taninmayan = kisiler[i], 0
        kid, sayi = self.ardisik
        self.ardisik = (kisi["Kullanici_ID"], sayi + 1 if kid == kisi["Kullanici_ID"] else 1)
        if self.ardisik[1] < ONAY_KARE_SAYISI:
            return {"durum": "bakiliyor", "kutu": kutu}
        return self._sonuclandir(kisi, "Yüz", yon, alan, db_yolu, simdi) | {"kutu": kutu}
