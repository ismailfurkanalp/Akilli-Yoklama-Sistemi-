from __future__ import annotations

import argparse
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

import cv2
import numpy as np

from src import config, database as db, ekran, kamera as kmr, yuz_isleme as yi

PENCERE = "Akilli Yoklama"
MODLAR = {"otomatik": None, "giris": "Giriş", "cikis": "Çıkış"}
MOD_ADLARI = {"otomatik": "Otomatik giriş/çıkış", "giris": "Giriş kapısı", "cikis": "Çıkış kapısı"}
ONAY_KARE_SAYISI = 3
TEKRAR_SORGU_SN = 60
QR_HER_KAC_KAREDE = 3


@dataclass
class TanimaDurumu:
    kisiler: list = field(default_factory=list)
    matris: object = None
    ardisik: dict = field(default_factory=dict)
    son_islem: dict = field(default_factory=dict)
    mesajlar: deque = field(default_factory=lambda: deque(maxlen=4))
    mod_tip: str | None = None
    son_qr: dict = field(default_factory=dict)
    alan: str | None = None

    def vektorleri_yukle(self) -> bool:
        try:
            self.kisiler, self.matris = db.tum_yuz_vektorleri()
            return True
        except Exception as e:
            print(f"UYARI: Kayıtlı yüzler yeniden okunamadı ({type(e).__name__}: {e}); "
                  "önceki liste kullanılmaya devam ediliyor.")
            if self.matris is None:
                self.kisiler, self.matris = [], np.empty((0, config.VEKTOR_BOYUTU))
            return False

    def mesaj(self, metin: str, renk) -> None:
        self.mesajlar.append((time.time(), metin, renk))
        print(f"[{datetime.now():%H:%M:%S}] {metin}")


def yuzleri_degerlendir(durum: TanimaDurumu, yuzler: list, simdi: float | None = None) -> list:
    simdi = simdi or time.time()
    sonuc, gorulen = [], set()
    for yuz in yuzler:
        i, mesafe = yi.en_yakin_eslesme(yuz.vektor, durum.matris)
        if i is None:
            sonuc.append((yuz, "Bilinmeyen Kişi", ekran.KIRMIZI))
            continue
        kisi = durum.kisiler[i]
        kid = kisi["Kullanici_ID"]
        ad = f"{kisi['Ad']} {kisi['Soyad']}"
        gorulen.add(kid)
        durum.ardisik[kid] = durum.ardisik.get(kid, 0) + 1

        onceki = durum.son_islem.get(kid)
        if onceki and simdi - onceki[0] < TEKRAR_SORGU_SN:
            etiket, renk = _islenmis_etiket(ad, onceki[1])
        elif durum.ardisik[kid] < ONAY_KARE_SAYISI:
            etiket, renk = f"{ad} ({mesafe:.2f})", ekran.SARI
        else:
            sonuc_turu, bilgi = gecis_dene(durum, kid, ad, "Yüz")
            tip = "Red" if sonuc_turu == "red" else (bilgi[1] if bilgi else None)
            durum.son_islem[kid] = (simdi, tip)
            etiket, renk = _islenmis_etiket(ad, tip)
        sonuc.append((yuz, etiket, renk))

    for kid in list(durum.ardisik):
        if kid not in gorulen:
            del durum.ardisik[kid]
    return sonuc


def gecis_dene(durum: TanimaDurumu, kid: int, ad: str, yontem: str = "Yüz"):
    if durum.alan:
        etkinlik = db.aktif_etkinlik()
        izinli, sebep = db.alan_yetkisi(kid, etkinlik, durum.alan)
        if not izinli:
            db.giris_reddi_ekle(kid, etkinlik["Etkinlik_ID"] if etkinlik else None, durum.alan, sebep)
            durum.mesaj(f"{ad}: {durum.alan} alanına yetkisi yok ({sebep})", ekran.KIRMIZI)
            return "red", sebep
    kayit = db.hareket_ekle(kid, tip=durum.mod_tip, yontem=yontem, alan=durum.alan)
    if kayit:
        tip = kayit[1]
        etiket = f"{tip} (QR): {ad}" if yontem == "QR" else f"{tip}: {ad}"
        durum.mesaj(etiket, ekran.YESIL if tip == "Giriş" else ekran.MAVI)
        _kayit_kontrol(durum, ad, kayit)
        return "kayit", kayit
    durum.mesaj(f"{ad}: son {config.BEKLEME_SURESI_DK} dk içinde zaten kaydedilmiş", ekran.SARI)
    return "bekleme", None


def _kayit_kontrol(durum: TanimaDurumu, ad: str, kayit) -> None:
    if not kayit or kayit[1] != "Giriş":
        return
    try:
        h = db.hareket_ayrintisi(kayit[0])
    except Exception:
        return
    if h and h["kayitli"] is False:
        durum.mesaj(f"{ad}: bu etkinliğe kayıtlı değil", ekran.SARI)


def qr_degerlendir(durum: TanimaDurumu, icerik: str, simdi: float | None = None) -> bool:
    simdi = time.time() if simdi is None else simdi
    if not icerik or simdi - durum.son_qr.get(icerik, -1e9) < TEKRAR_SORGU_SN:
        return False
    durum.son_qr[icerik] = simdi
    kisi = db.qr_ile_kullanici(icerik)
    if kisi is None:
        durum.mesaj("Geçersiz QR kodu", ekran.KIRMIZI)
        return True
    ad = f"{kisi['Ad']} {kisi['Soyad']}"
    gecis_dene(durum, kisi["Kullanici_ID"], ad, "QR")
    return True


def _islenmis_etiket(ad: str, tip: str | None):
    if tip == "Red":
        return f"{ad} · yetkisiz", ekran.KIRMIZI
    if tip == "Giriş":
        return f"{ad} · giriş", ekran.YESIL
    if tip == "Çıkış":
        return f"{ad} · çıkış", ekran.MAVI
    return f"{ad} · kayıtlı", ekran.YESIL


def ciz(kare, sonuclar, durum: TanimaDurumu, fps: float, mod_adi: str = ""):
    yazilar = []
    for yuz, etiket, renk in sonuclar:
        ekran.kutu_ciz(kare, yuz, renk)
        yazilar.append((etiket, (yuz.sol, max(0, yuz.ust - 30)), renk, 18))

    simdi = time.time()
    yazilar.append((f"{datetime.now():%d.%m.%Y %H:%M:%S}  ·  Kayıtlı yüz: {len(durum.kisiler)}  ·  "
                    f"{fps:.0f} FPS" + (f"  ·  {mod_adi}" if mod_adi else ""), (10, 10), ekran.BEYAZ, 16))
    y = kare.shape[0] - 34
    for t, metin, renk in reversed(durum.mesajlar):
        if simdi - t <= config.MESAJ_SURESI_SN:
            yazilar.append((metin, (10, y), renk, 18))
            y -= 32
    yazilar.append(("Çıkış: Q / ESC", (kare.shape[1] - 130, 10), ekran.BEYAZ, 14))
    if not durum.mesajlar or simdi - durum.mesajlar[-1][0] > config.MESAJ_SURESI_SN:
        yazilar.append(("Kameraya bakın ya da QR kodunuzu gösterin", (10, kare.shape[0] - 34), ekran.BEYAZ, 16))
    return ekran.yazilar_ciz(kare, yazilar)


def calistir(mod: str = "otomatik", alan: str | None = None) -> int:
    db.veritabanini_olustur()
    silinen = db.suresi_dolan_yuzleri_sil()
    if silinen:
        print(f"BİLGİ: Etkinliği biten {len(silinen)} kişinin yüz verisi silindi (saklama süresi doldu).")
    durum = TanimaDurumu(mod_tip=MODLAR[mod], alan=alan or None)
    mod_adi = MOD_ADLARI[mod] + (f"  ·  Alan: {alan}" if alan else "")
    durum.vektorleri_yukle()
    if not durum.kisiler:
        print("BİLGİ: Yüzü kayıtlı kimse yok; yalnızca QR kodla giriş yapılabilir.")
    qr_okuyucu = cv2.QRCodeDetector()

    print("Yüz modeli ve kamera açılıyor...")
    kamera = kmr.kamera_ac()
    if kamera is None:
        return 1
    engel = kmr.EngelTakibi()

    son_yukleme = time.time()
    sonuclar, isle, fps, t_onceki, sayac = [], True, 0.0, time.time(), 0
    print(f"Tanıma başladı ({mod_adi}). Çıkmak için pencere seçiliyken Q veya ESC.")
    try:
        while True:
            ok, kare = kamera.read()
            if not ok:
                print("HATA: Kameradan görüntü alınamadı.")
                return 1
            sayac += 1
            if sayac % QR_HER_KAC_KAREDE == 0:
                try:
                    icerik, _, _ = qr_okuyucu.detectAndDecode(kare)
                    if icerik:
                        qr_degerlendir(durum, icerik)
                except cv2.error:
                    pass
            kare = cv2.flip(kare, 1)

            if time.time() - son_yukleme > config.VEKTOR_YENILEME_SN:
                durum.vektorleri_yukle()
                son_yukleme = time.time()

            if isle:
                sonuclar = yuzleri_degerlendir(durum, yi.yuzleri_bul(kare))
            isle = not isle

            simdi = time.time()
            fps = 0.9 * fps + 0.1 / max(simdi - t_onceki, 1e-3)
            t_onceki = simdi

            goruntu = ciz(kare, sonuclar, durum, fps, mod_adi)
            if engel.guncelle(kare):
                goruntu = ekran.yazilar_ciz(goruntu, [(kmr.ENGEL_MESAJI, (10, 50), ekran.SARI, 16)])
            cv2.imshow(PENCERE, goruntu)
            tus = cv2.waitKey(1) & 0xFF
            if tus in (27, ord("q"), ord("Q")):
                break
            if cv2.getWindowProperty(PENCERE, cv2.WND_PROP_VISIBLE) < 1:
                break
    except KeyboardInterrupt:
        pass
    finally:
        kamera.release()
        cv2.destroyAllWindows()
    print("Tanıma durduruldu.")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Akıllı Yoklama - canlı tanıma ve giriş/çıkış kaydı")
    p.add_argument("--mod", choices=list(MODLAR), default="otomatik",
                   help="otomatik (varsayılan) | giris | cikis  - ayrı giriş/çıkış kapısı kameraları için")
    p.add_argument("--alan", default=None,
                   help='kısıtlı alan kapısı, ör. --alan VIP: yalnızca bu bilet türüne sahip olanlar girer')
    a = p.parse_args(argv)
    return calistir(a.mod, a.alan)


if __name__ == "__main__":
    sys.exit(main())
