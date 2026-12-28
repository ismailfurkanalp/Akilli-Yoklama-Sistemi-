from __future__ import annotations

from datetime import date

from src.mesai import saat_oku


def _dk(metin: str) -> int:
    t = saat_oku(metin)
    return t.hour * 60 + t.minute


def _etkinlik_dk(etkinlik: dict, h: dict) -> int:
    if not (etkinlik.get("Tarih") and h.get("Tarih")):
        return _dk(h["Saat"])
    return (date.fromisoformat(h["Tarih"]) - date.fromisoformat(etkinlik["Tarih"])).days * 1440 + _dk(h["Saat"])


def etkinlik_katilimi(etkinlik: dict, beklenenler: list[dict], hareketler: list[dict],
                      tolerans_dk: int = 0) -> dict:
    ilk_giris: dict[int, dict] = {}
    kisi_bilgisi: dict[int, dict] = {}
    for h in sorted(hareketler, key=lambda h: (_etkinlik_dk(etkinlik, h), h.get("Log_ID", 0))):
        if h["Tip"] == "Giriş" and h["Kullanici_ID"] not in ilk_giris:
            ilk_giris[h["Kullanici_ID"]] = h
            kisi_bilgisi[h["Kullanici_ID"]] = h
    basla = _dk(etkinlik["Baslangic"])

    def satir(k: dict, beklenen: bool) -> dict:
        h = ilk_giris.get(k["Kullanici_ID"])
        gec = 0
        if h:
            fark = _etkinlik_dk(etkinlik, h) - basla
            gec = fark if fark > tolerans_dk else 0
        return {"Kullanici_ID": k["Kullanici_ID"], "Ad": k["Ad"], "Soyad": k["Soyad"], "Rol": k["Rol"],
                "geldi": h is not None, "saat": h["Saat"] if h else None,
                "yontem": h.get("Yontem") if h else None, "gec_dk": gec, "beklenen": beklenen}

    satirlar = [satir(k, True) for k in beklenenler]
    beklenen_idler = {k["Kullanici_ID"] for k in beklenenler}
    satirlar += [satir(k, False) for kid, k in kisi_bilgisi.items() if kid not in beklenen_idler]
    sira = {kid: _etkinlik_dk(etkinlik, h) for kid, h in ilk_giris.items()}
    satirlar.sort(key=lambda s: (not s["geldi"], sira.get(s["Kullanici_ID"], 0), s["Soyad"], s["Ad"]))
    gelen_beklenen = sum(1 for s in satirlar if s["geldi"] and s["beklenen"])
    return {
        "satirlar": satirlar,
        "beklenen": len(beklenenler),
        "gelen": gelen_beklenen,
        "misafir": sum(1 for s in satirlar if s["geldi"] and not s["beklenen"]),
        "gelmeyen": len(beklenenler) - gelen_beklenen,
        "gec": sum(1 for s in satirlar if s["gec_dk"]),
        "qr": sum(1 for s in satirlar if s["yontem"] == "QR"),
        "oran": round(100 * gelen_beklenen / len(beklenenler)) if beklenenler else None,
    }


def _bekleniyor(etkinlik: dict, kisi: dict) -> bool:
    if etkinlik.get("Beklenen_Idler") is not None:
        return kisi["Kullanici_ID"] in etkinlik["Beklenen_Idler"]
    return etkinlik.get("Katilimci_Rol") is None or etkinlik["Katilimci_Rol"] == kisi["Rol"]


def doluluk(etkinlik: dict, icerdeki_sayisi: int) -> dict:
    kapasite = etkinlik.get("Kapasite")
    if not kapasite:
        return {"icerde": icerdeki_sayisi, "kapasite": None, "oran": None, "durum": None}
    oran = round(100 * icerdeki_sayisi / kapasite)
    durum = "Dolu" if icerdeki_sayisi >= kapasite else ("Dolmak üzere" if oran >= 90 else "Boş yer var")
    return {"icerde": icerdeki_sayisi, "kapasite": kapasite, "oran": min(oran, 100), "durum": durum}


def devamsizlik(etkinlikler: list[dict], kisiler: list[dict], hareketler: list[dict]) -> list[dict]:
    katildigi: dict[int, set] = {}
    for h in hareketler:
        if h["Tip"] == "Giriş" and h.get("Etkinlik_ID") is not None:
            katildigi.setdefault(h["Kullanici_ID"], set()).add(h["Etkinlik_ID"])
    sonuc = []
    for k in kisiler:
        beklenen = [e["Etkinlik_ID"] for e in etkinlikler if _bekleniyor(e, k)]
        if not beklenen:
            continue
        geldi = len(katildigi.get(k["Kullanici_ID"], set()) & set(beklenen))
        oran = round(100 * geldi / len(beklenen))
        sonuc.append({"Kullanici_ID": k["Kullanici_ID"], "Ad": k["Ad"], "Soyad": k["Soyad"], "Rol": k["Rol"],
                      "beklenen": len(beklenen), "katildi": geldi, "katilmadi": len(beklenen) - geldi,
                      "oran": oran})
    sonuc.sort(key=lambda s: (s["oran"], s["Soyad"], s["Ad"]))
    return sonuc


def giris_yogunlugu(etkinlik: dict, hareketler: list[dict], simdi=None, dilim_dk: int | None = None,
                    erken_dk: int = 15) -> dict:
    basla = _dk(etkinlik["Baslangic"])
    bas = max(0, basla - erken_dk)
    son = _dk(etkinlik["Bitis"])
    if son <= basla:
        son += 1440
    if simdi is not None:
        an = _etkinlik_dk(etkinlik, {"Tarih": simdi.strftime("%Y-%m-%d"), "Saat": simdi.strftime("%H:%M")})
        if bas <= an < son or (0 <= an < bas):
            son = an
    if dilim_dk is None:
        dilim_dk = next((d for d in (5, 10, 15, 30) if (son - bas) / d <= 48), 60)
    bas -= bas % dilim_dk
    dilimler = [{"dk": d, "saat": f"{d // 60 % 24:02d}:{d % 60:02d}", "yuz": 0, "qr": 0, "diger": 0}
                for d in range(bas, max(son, bas) + 1, dilim_dk)]
    for h in hareketler:
        if h["Tip"] != "Giriş":
            continue
        i = (_etkinlik_dk(etkinlik, h) - bas) // dilim_dk
        if 0 <= i < len(dilimler):
            anahtar = {"Yüz": "yuz", "QR": "qr"}.get(h.get("Yontem"), "diger")
            dilimler[i][anahtar] += 1
    for d in dilimler:
        d["toplam"] = d["yuz"] + d["qr"] + d["diger"]
    en = max(dilimler, key=lambda d: d["toplam"], default=None)
    toplam = sum(d["toplam"] for d in dilimler)
    yuz = sum(d["yuz"] for d in dilimler)
    return {"dilimler": dilimler, "en_cok": max((d["toplam"] for d in dilimler), default=0),
            "en_yogun": en if en and en["toplam"] else None, "toplam": toplam,
            "yuz_payi": round(100 * yuz / toplam) if toplam else None, "dilim_dk": dilim_dk}
