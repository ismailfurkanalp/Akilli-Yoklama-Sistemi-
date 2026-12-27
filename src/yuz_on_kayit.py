from __future__ import annotations

import cv2
import numpy as np

from src import config, yuz_isleme

EN_BUYUK_KENAR = 1000
ARKA_PLAN_ORANI = 0.4
TUTARLILIK_ESIGI = 0.55


class OnKayitHatasi(ValueError):
    def __init__(self, mesaj: str, durumlar: list[str] | None = None):
        super().__init__(mesaj)
        self.mesaj = mesaj
        self.durumlar = list(durumlar or [])


def _resmi_oku(veri: bytes) -> np.ndarray | None:
    if not veri:
        return None
    kare = cv2.imdecode(np.frombuffer(veri, np.uint8), cv2.IMREAD_COLOR)
    if kare is None:
        return None
    h, w = kare.shape[:2]
    oran = EN_BUYUK_KENAR / max(h, w)
    return cv2.resize(kare, None, fx=oran, fy=oran, interpolation=cv2.INTER_AREA) if oran < 1 else kare


def fotograf_degerlendir(veri: bytes) -> tuple[np.ndarray | None, str]:
    kare = _resmi_oku(veri)
    if kare is None:
        return None, "Fotoğraf okunamadı"
    yuzler = yuz_isleme.yuzleri_bul(kare, vektor_cikar=True, olcek=1.0)
    if not yuzler:
        return None, "Yüz bulunamadı (ışığa dönün, yüzünüz tam görünsün)"
    yuzler = sorted(yuzler, key=lambda y: y.alan, reverse=True)
    yuz = yuzler[0]
    if len(yuzler) > 1 and yuzler[1].alan > ARKA_PLAN_ORANI * yuz.alan:
        return None, "Fotoğrafta birden fazla yüz var"
    if (yuz.alt - yuz.ust) < config.ON_KAYIT_MIN_YUZ_ORANI * kare.shape[0]:
        return None, "Yüz çok küçük (telefonu biraz yaklaştırın)"
    if yuz.vektor is None:
        return None, "Yüz işlenemedi"
    return np.asarray(yuz.vektor, dtype=np.float64), "Tamam"


def on_kayit_vektoru(fotograflar: list[bytes]) -> tuple[np.ndarray, list[str]]:
    if len(fotograflar) < config.ON_KAYIT_MIN_GECERLI:
        raise OnKayitHatasi(f"En az {config.ON_KAYIT_MIN_GECERLI} fotoğraf gerekli.")
    vektorler, durumlar = [], []
    try:
        for veri in fotograflar[:config.ON_KAYIT_FOTO_SAYISI]:
            vektor, durum = fotograf_degerlendir(veri)
            durumlar.append(durum)
            if vektor is not None:
                vektorler.append(vektor)
    finally:
        fotograflar.clear()
    if len(vektorler) < config.ON_KAYIT_MIN_GECERLI:
        raise OnKayitHatasi(f"{len(vektorler)} fotoğrafta yüz net bulunabildi, en az "
                            f"{config.ON_KAYIT_MIN_GECERLI} gerekli. İşaretli fotoğrafları yeniden çekin.", durumlar)
    ortalama = yuz_isleme.ortalama_vektor(vektorler)
    uzakliklar = yuz_isleme.mesafeler(ortalama, np.vstack(vektorler))
    if float(np.max(uzakliklar)) > TUTARLILIK_ESIGI:
        raise OnKayitHatasi("Fotoğraflar aynı kişiye ait görünmüyor. Bütün fotoğrafları kendiniz çekin.", durumlar)
    return ortalama, durumlar
