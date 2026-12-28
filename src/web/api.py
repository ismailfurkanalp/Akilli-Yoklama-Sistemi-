from __future__ import annotations

import secrets
from datetime import date, datetime

from flask import Blueprint, request

from src import config, database as db
from src.web import dbp

api = Blueprint("api", __name__)


def _hata(mesaj: str, kod: int):
    return {"hata": mesaj}, kod


@api.before_request
def _anahtar_kontrol():
    beklenen = db.ayar_getir("api_anahtari", db_yolu=dbp())
    if not beklenen:
        return _hata("API kapalı: önce panelde Ayarlar > API anahtarı oluşturun.", 503)
    gelen = request.headers.get("X-API-Key", "")
    if not gelen or not secrets.compare_digest(gelen, beklenen):
        return _hata("Geçersiz ya da eksik API anahtarı (X-API-Key başlığı).", 401)
    return None


def _kisi(k: dict) -> dict:
    return {"id": k["Kullanici_ID"], "ad": k["Ad"], "soyad": k["Soyad"], "rol": k["Rol"]}


def _hareket(h: dict) -> dict:
    return {"id": h["Log_ID"], "kisi": _kisi(h), "tarih": h["Tarih"], "saat": h["Saat"], "tip": h["Tip"],
            "yontem": h.get("Yontem"), "alan": h.get("Alan"), "etkinlik_id": h.get("Etkinlik_ID"), "etkinlik": h.get("Etkinlik_Ad")}


def _etkinlik(e: dict) -> dict:
    return {"id": e["Etkinlik_ID"], "ad": e["Ad"], "tarih": e["Tarih"], "baslangic": e["Baslangic"],
            "bitis": e["Bitis"], "yer": e["Yer"], "katilimci_rol": e["Katilimci_Rol"], "tur": e.get("Tur"),
            "kapasite": e.get("Kapasite"), "kayitli": e.get("Kayitli"), "kayit_acik": bool(e.get("Kayit_Acik")),
            "bilet_turleri": db.bilet_turleri(e)}


def _tarih(ad: str) -> str | None:
    metin = request.args.get(ad)
    if metin is None:
        return None
    datetime.strptime(metin, "%Y-%m-%d")
    return metin


@api.errorhandler(ValueError)
def _deger_hatasi(e):
    return _hata(str(e) or "Geçersiz değer.", 400)


@api.get("/durum")
def durum():
    from src.web.panel import etkinlik_dolulugu, gunun_ozeti
    o = gunun_ozeti()
    aktif = db.aktif_etkinlik(db_yolu=dbp())
    return {"kurum": db.ayar_getir("kurum_adi", db_yolu=dbp()), "zaman": datetime.now().isoformat(timespec="seconds"),
            "kayitli_kisi": len(db.kullanicilari_listele(dbp())), "bugun_giris_yapan": o["kisi"],
            "bugun_etkinlik": len(o["etkinlikler"]), "yuzle_gecis_orani": o["yuz_orani"],
            "aktif_etkinlik": ({**_etkinlik(aktif), "doluluk": etkinlik_dolulugu(aktif)} if aktif else None)}


@api.get("/kisiler")
def kisiler():
    return {"kisiler": [{**_kisi(k), "yuz_kayitli": bool(k["Yuz_Kayitli"]), "qr_var": bool(k["QR_Var"])}
                        for k in db.kullanicilari_listele(dbp())]}


@api.get("/icerdekiler")
def icerdekiler():
    return {"icerdekiler": [{**_kisi(k), "giris": f"{k['Tarih']} {k['Saat']}"}
                            for k in db.icerdekiler(db_yolu=dbp())]}


@api.get("/hareketler")
def hareketler():
    tip = request.args.get("tip")
    if tip and tip not in config.TIPLER:
        raise ValueError(f"tip şunlardan biri olmalı: {', '.join(config.TIPLER)}")
    bugun = date.today().isoformat()
    liste = db.yoklamalari_listele(baslangic=_tarih("baslangic") or bugun, bitis=_tarih("bitis") or bugun,
                                   kullanici_id=request.args.get("kisi_id", type=int), tip=tip,
                                   limit=min(request.args.get("limit", 1000, type=int), 5000), db_yolu=dbp())
    return {"hareketler": [_hareket(h) for h in liste]}


@api.post("/hareketler")
def hareket_ekle():
    veri = request.get_json(silent=True) or {}
    kid = veri.get("kisi_id")
    yontem = "API"
    if veri.get("qr"):
        kisi = db.qr_ile_kullanici(str(veri["qr"]), dbp())
        if not kisi:
            return _hata("Geçersiz QR kodu.", 404)
        kid, yontem = kisi["Kullanici_ID"], "QR"
    if not isinstance(kid, int) or not db.kullanici_getir(kid, dbp()):
        return _hata("Geçerli bir kisi_id ya da qr verin.", 400)
    tip = veri.get("tip")
    if tip is not None and tip not in config.TIPLER:
        raise ValueError(f"tip şunlardan biri olmalı: {', '.join(config.TIPLER)}")
    zaman = datetime.strptime(veri["zaman"], "%Y-%m-%d %H:%M") if veri.get("zaman") else None
    alan = str(veri.get("alan") or "").strip() or None
    if tip != "Çıkış":
        etkinlik = db.aktif_etkinlik(zaman, dbp())
        izinli, sebep = db.giris_yetkisi(kid, etkinlik, alan, dbp())
        if not izinli:
            db.giris_reddi_ekle(kid, etkinlik["Etkinlik_ID"] if etkinlik else None, alan or config.GENEL_ALAN, sebep, zaman, dbp())
            return _hata(f"Giriş yetkisi yok: {sebep}", 403)
    sonuc = db.hareket_ekle(kid, zaman, tip, db_yolu=dbp(), yontem=yontem, alan=alan)
    if sonuc is None:
        return _hata(f"Bu kişinin son {config.BEKLEME_SURESI_DK} dk içinde zaten kaydı var.", 409)
    log_id, tip = sonuc
    h = next(h for h in db.yoklamalari_listele(kullanici_id=kid, limit=50, db_yolu=dbp()) if h["Log_ID"] == log_id)
    return _hareket(h), 201


@api.get("/etkinlikler")
def etkinlikler():
    return {"etkinlikler": [{**_etkinlik(e), "katilan": e["Katilan"]} for e in
                            db.etkinlikleri_listele(_tarih("baslangic"), _tarih("bitis"), dbp())]}


@api.get("/etkinlikler/<int:eid>/katilim")
def etkinlik_katilim(eid: int):
    from src.web.panel import etkinlik_dolulugu, etkinlik_ozeti
    e = db.etkinlik_getir(eid, dbp())
    if not e:
        return _hata("Etkinlik bulunamadı.", 404)
    k = etkinlik_ozeti(e)
    return {"etkinlik": _etkinlik(e),
            "ozet": {"beklenen": k["beklenen"], "gelen": k["gelen"], "misafir": k["misafir"], "gelmeyen": k["gelmeyen"],
                     "gec_kalan": k["gec"], "oran": k["oran"]},
            "doluluk": etkinlik_dolulugu(e),
            "kisiler": [{"id": r["Kullanici_ID"], "ad": r["Ad"], "soyad": r["Soyad"], "rol": r["Rol"],
                         "geldi": r["geldi"], "saat": r["saat"], "yontem": r["yontem"], "gec_dk": r["gec_dk"],
                         "beklenen": r["beklenen"]} for r in k["satirlar"]]}
