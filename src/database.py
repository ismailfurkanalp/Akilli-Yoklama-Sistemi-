from __future__ import annotations

import hashlib
import sqlite3
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from src import config

VEKTOR_DTYPE = np.float64


def baglanti_ac(db_yolu: Path | str | None = None) -> sqlite3.Connection:
    db_yolu = Path(db_yolu or config.DB_YOLU)
    db_yolu.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_yolu, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def baglanti(db_yolu=None):
    conn = baglanti_ac(db_yolu)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SEMA_SURUMU = 12

_EK_SUTUNLAR = [
    ("YOKLAMA", "Tip", "TEXT NOT NULL DEFAULT 'Giriş' CHECK (Tip IN ('Giriş', 'Çıkış'))"),
    ("YOKLAMA", "Etkinlik_ID", "INTEGER REFERENCES ETKINLIK(Etkinlik_ID) ON DELETE SET NULL"),
    ("YOKLAMA", "Yontem", "TEXT NOT NULL DEFAULT 'Yüz' CHECK (Yontem IN ('Yüz', 'QR', 'Elle', 'API'))"),
    ("YUZ_VEKTORU", "Izin_Tarihi", "TEXT"),
    ("ETKINLIK", "Tur", "TEXT NOT NULL DEFAULT 'Ders'"),
    ("ETKINLIK", "Kapasite", "INTEGER"),
    ("ETKINLIK", "Kayit_Kodu", "TEXT"),
    ("ETKINLIK", "Kayit_Acik", "INTEGER NOT NULL DEFAULT 0"),
    ("ETKINLIK", "Bilet_Turleri", "TEXT NOT NULL DEFAULT 'Normal'"),
    ("YOKLAMA", "Alan", "TEXT"),
    ("KATILIMCI", "Bilet_Turu", "TEXT NOT NULL DEFAULT 'Normal'"),
    ("ETKINLIK", "Sanatci", "TEXT"),
    ("ETKINLIK", "Aciklama", "TEXT"),
    ("ETKINLIK", "Afis", "TEXT"),
    ("KULLANICI", "Telefon", "TEXT"),
    ("KULLANICI", "Sifre_Ozeti", "TEXT"),
    ("QR_KODU", "Baglanti", "TEXT"),
    ("SIFRE_KODU", "Baglanti_Ozeti", "TEXT"),
]

_YENIDEN_KURULACAK = [
    ("KULLANICI", lambda sql: "'Katılımcı'" not in sql),
    ("ETKINLIK", lambda sql: "Katilimci_Rol IS NULL OR" in sql),
]


def _tablo_tanimi(sema: str, tablo: str) -> str:
    eslesme = re.search(rf"CREATE TABLE IF NOT EXISTS {tablo} \((.*?)\n\);", sema, re.S)
    return eslesme.group(1)


def _tablolari_yeniden_kur(db_yolu, sema: str) -> None:
    conn = sqlite3.connect(db_yolu or config.DB_YOLU, timeout=10, isolation_level=None)
    try:
        kurulacak = []
        for tablo, eski_mi in _YENIDEN_KURULACAK:
            satir = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tablo,)).fetchone()
            if satir and eski_mi(satir[0]):
                kurulacak.append(tablo)
        if not kurulacak:
            return
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN")
        try:
            for tablo in kurulacak:
                sutunlar = ", ".join(r[1] for r in conn.execute(f"PRAGMA table_info({tablo})"))
                conn.execute(f"CREATE TABLE {tablo}_yeni ({_tablo_tanimi(sema, tablo)}\n)")
                conn.execute(f"INSERT INTO {tablo}_yeni ({sutunlar}) SELECT {sutunlar} FROM {tablo}")
                conn.execute(f"DROP TABLE {tablo}")
                conn.execute(f"ALTER TABLE {tablo}_yeni RENAME TO {tablo}")
            if conn.execute("PRAGMA foreign_key_check").fetchall():
                raise sqlite3.IntegrityError("Yeniden kurulumda yabancı anahtar hatası")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


def veritabanini_olustur(db_yolu=None) -> None:
    sema = config.SEMA_DOSYASI.read_text(encoding="utf-8")
    with baglanti(db_yolu) as conn:
        conn.executescript(sema)
        for tablo, sutun, tanim in _EK_SUTUNLAR:
            if sutun not in {r["name"] for r in conn.execute(f"PRAGMA table_info({tablo})")}:
                conn.execute(f"ALTER TABLE {tablo} ADD COLUMN {sutun} {tanim}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_yoklama_etkinlik ON YOKLAMA (Etkinlik_ID)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_etkinlik_kayit ON ETKINLIK (Kayit_Kodu)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_qr_baglanti ON QR_KODU (Baglanti)")
        conn.executemany("INSERT OR IGNORE INTO AYAR (Anahtar, Deger) VALUES (?, ?)",
                         config.VARSAYILAN_AYARLAR.items())
    _tablolari_yeniden_kur(db_yolu, sema)
    with baglanti(db_yolu) as conn:
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_kullanici_telefon ON KULLANICI (Telefon) WHERE Telefon IS NOT NULL")
        conn.execute(f"PRAGMA user_version = {SEMA_SURUMU}")
    conn = baglanti_ac(db_yolu)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    finally:
        conn.close()


_K = "K.Kullanici_ID, K.Ad, K.Soyad, K.Rol, K.Telefon, (K.Sifre_Ozeti IS NOT NULL) AS Hesap_Var"


def _rol_kontrol(rol: str) -> None:
    if rol not in config.ROLLER:
        raise ValueError(f"Geçersiz rol: {rol!r}. Geçerli roller: {', '.join(config.ROLLER)}")


def kullanici_ekle(ad: str, soyad: str, rol: str, db_yolu=None) -> int:
    ad, soyad = ad.strip(), soyad.strip()
    if not ad or not soyad:
        raise ValueError("Ad ve soyad boş olamaz.")
    _rol_kontrol(rol)
    with baglanti(db_yolu) as conn:
        cur = conn.execute(
            "INSERT INTO KULLANICI (Ad, Soyad, Rol) VALUES (?, ?, ?)", (ad, soyad, rol)
        )
        return cur.lastrowid


def kullanici_getir(kullanici_id: int, db_yolu=None) -> dict | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute(
            f"SELECT {_K} FROM KULLANICI K WHERE K.Kullanici_ID = ?", (kullanici_id,)
        ).fetchone()
        return dict(satir) if satir else None


def kullanicilari_listele(db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        satirlar = conn.execute(
            f"""SELECT {_K}, (V.Vektor_ID IS NOT NULL) AS Yuz_Kayitli, V.Izin_Tarihi,
                      (Q.Kod IS NOT NULL) AS QR_Var
               FROM KULLANICI K LEFT JOIN YUZ_VEKTORU V ON V.Kullanici_ID = K.Kullanici_ID
                                LEFT JOIN QR_KODU Q ON Q.Kullanici_ID = K.Kullanici_ID
               ORDER BY K.Soyad, K.Ad"""
        ).fetchall()
        return [dict(s) for s in satirlar]


def kullanici_guncelle(kullanici_id: int, ad=None, soyad=None, rol=None, db_yolu=None) -> bool:
    alanlar, degerler = [], []
    if ad is not None:
        alanlar.append("Ad = ?"); degerler.append(ad.strip())
    if soyad is not None:
        alanlar.append("Soyad = ?"); degerler.append(soyad.strip())
    if rol is not None:
        _rol_kontrol(rol); alanlar.append("Rol = ?"); degerler.append(rol)
    if not alanlar:
        return kullanici_getir(kullanici_id, db_yolu) is not None
    with baglanti(db_yolu) as conn:
        cur = conn.execute(
            f"UPDATE KULLANICI SET {', '.join(alanlar)} WHERE Kullanici_ID = ?",
            (*degerler, kullanici_id),
        )
        return cur.rowcount == 1


def kullanici_sil(kullanici_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        kodlar = [r[0] for r in conn.execute("""SELECT DISTINCT E.Kayit_Kodu FROM KATILIMCI KT JOIN ETKINLIK E
                  ON E.Etkinlik_ID = KT.Etkinlik_ID WHERE KT.Kullanici_ID = ?""", (kullanici_id,))]
        cur = conn.execute("DELETE FROM KULLANICI WHERE Kullanici_ID = ?", (kullanici_id,))
        conn.execute("DELETE FROM SIFRE_KODU WHERE Tur = 'katilimci' AND Sahip_ID = ?", (kullanici_id,))
        for kod in kodlar:
            _sira_ilerlet(conn, kod)
        return cur.rowcount == 1


def _vektor_to_blob(vektor) -> bytes:
    dizi = np.asarray(vektor, dtype=VEKTOR_DTYPE).ravel()
    if dizi.size != config.VEKTOR_BOYUTU:
        raise ValueError(f"Yüz vektörü {config.VEKTOR_BOYUTU} boyutlu olmalı, gelen: {dizi.size}")
    return dizi.tobytes()


def _blob_to_vektor(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=VEKTOR_DTYPE).copy()


def _simdi_metin() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def yuz_vektoru_kaydet(kullanici_id: int, vektor, db_yolu=None) -> None:
    blob = _vektor_to_blob(vektor)
    with baglanti(db_yolu) as conn:
        conn.execute(
            """INSERT INTO YUZ_VEKTORU (Vektor_Verisi, Kullanici_ID, Izin_Tarihi) VALUES (?, ?, ?)
               ON CONFLICT(Kullanici_ID) DO UPDATE SET Vektor_Verisi = excluded.Vektor_Verisi,
                                                       Izin_Tarihi = excluded.Izin_Tarihi""",
            (blob, kullanici_id, _simdi_metin()),
        )


def kullanici_ve_yuz_ekle(ad: str, soyad: str, rol: str, vektor, db_yolu=None) -> int:
    ad, soyad = ad.strip(), soyad.strip()
    if not ad or not soyad:
        raise ValueError("Ad ve soyad boş olamaz.")
    _rol_kontrol(rol)
    blob = _vektor_to_blob(vektor)
    with baglanti(db_yolu) as conn:
        kid = conn.execute(
            "INSERT INTO KULLANICI (Ad, Soyad, Rol) VALUES (?, ?, ?)", (ad, soyad, rol)
        ).lastrowid
        conn.execute(
            "INSERT INTO YUZ_VEKTORU (Vektor_Verisi, Kullanici_ID, Izin_Tarihi) VALUES (?, ?, ?)",
            (blob, kid, _simdi_metin())
        )
        return kid


def yuz_vektoru_getir(kullanici_id: int, db_yolu=None) -> np.ndarray | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute(
            "SELECT Vektor_Verisi FROM YUZ_VEKTORU WHERE Kullanici_ID = ?", (kullanici_id,)
        ).fetchone()
        return _blob_to_vektor(satir[0]) if satir else None


def tum_yuz_vektorleri(db_yolu=None) -> tuple[list[dict], np.ndarray]:
    with baglanti(db_yolu) as conn:
        satirlar = conn.execute(
            """SELECT K.Kullanici_ID, K.Ad, K.Soyad, K.Rol, V.Vektor_Verisi
               FROM YUZ_VEKTORU V JOIN KULLANICI K ON K.Kullanici_ID = V.Kullanici_ID
               ORDER BY K.Kullanici_ID"""
        ).fetchall()
    kisiler, vektorler = [], []
    beklenen = config.VEKTOR_BOYUTU * np.dtype(VEKTOR_DTYPE).itemsize
    for s in satirlar:
        blob = s["Vektor_Verisi"]
        v = _blob_to_vektor(blob) if isinstance(blob, bytes) and len(blob) == beklenen else None
        if v is None or not np.isfinite(v).all():
            print(f"UYARI: Kullanıcı {s['Kullanici_ID']} için yüz vektörü bozuk, atlandı. "
                  f"Yeniden kayıt: python -m src.kayit --id {s['Kullanici_ID']}")
            continue
        kisiler.append({k: s[k] for k in ("Kullanici_ID", "Ad", "Soyad", "Rol")})
        vektorler.append(v)
    if not vektorler:
        return kisiler, np.empty((0, config.VEKTOR_BOYUTU), dtype=VEKTOR_DTYPE)
    return kisiler, np.vstack(vektorler)


def yuz_vektoru_sil(kullanici_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        cur = conn.execute("DELETE FROM YUZ_VEKTORU WHERE Kullanici_ID = ?", (kullanici_id,))
        return cur.rowcount == 1


ZAMAN_BICIMI = "%Y-%m-%d %H:%M"


def _zaman(satir) -> datetime:
    return datetime.strptime(f"{satir['Tarih']} {satir['Saat']}", ZAMAN_BICIMI)


def son_hareket(kullanici_id: int, once: datetime | None = None, db_yolu=None) -> dict | None:
    sql = "SELECT Log_ID, Tarih, Saat, Tip FROM YOKLAMA WHERE Kullanici_ID = ?"
    degerler: list = [kullanici_id]
    if once is not None:
        sql += " AND (Tarih || ' ' || Saat) <= ?"
        degerler.append(once.strftime(ZAMAN_BICIMI))
    sql += " ORDER BY Tarih DESC, Saat DESC, Log_ID DESC LIMIT 1"
    with baglanti(db_yolu) as conn:
        satir = conn.execute(sql, degerler).fetchone()
    if not satir:
        return None
    return {"Log_ID": satir["Log_ID"], "zaman": _zaman(satir), "Tip": satir["Tip"]}


def son_yoklama_zamani(kullanici_id: int, db_yolu=None) -> datetime | None:
    son = son_hareket(kullanici_id, db_yolu=db_yolu)
    return son["zaman"] if son else None


def siradaki_tip(son: dict | None, zaman: datetime) -> str:
    if son and son["Tip"] == "Giriş" and zaman - son["zaman"] < timedelta(hours=config.VARDIYA_MAX_SAAT):
        return "Çıkış"
    return "Giriş"


OTOMATIK = object()


def hareket_ekle(kullanici_id: int, zaman: datetime | None = None, tip: str | None = None,
                 bekleme_kontrol: bool = True, db_yolu=None, yontem: str = "Yüz",
                 etkinlik_id=OTOMATIK, alan: str | None = None) -> tuple[int, str] | None:
    if tip is not None and tip not in config.TIPLER:
        raise ValueError(f"Geçersiz hareket tipi: {tip!r}")
    if yontem not in config.YONTEMLER:
        raise ValueError(f"Geçersiz yöntem: {yontem!r}")
    zaman = (zaman or datetime.now()).replace(second=0, microsecond=0)
    son = son_hareket(kullanici_id, once=zaman, db_yolu=db_yolu)
    if bekleme_kontrol and son is not None and \
            abs((zaman - son["zaman"]).total_seconds()) < config.BEKLEME_SURESI_DK * 60:
        return None
    tip = tip or siradaki_tip(son, zaman)
    if etkinlik_id is OTOMATIK:
        etkinlik = aktif_etkinlik(zaman, db_yolu)
        etkinlik_id = etkinlik["Etkinlik_ID"] if etkinlik else None
    with baglanti(db_yolu) as conn:
        cur = conn.execute(
            """INSERT INTO YOKLAMA (Tarih, Saat, Kullanici_ID, Tip, Etkinlik_ID, Yontem, Alan)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (zaman.strftime("%Y-%m-%d"), zaman.strftime("%H:%M"), kullanici_id, tip, etkinlik_id, yontem,
             alan if alan and alan != config.GENEL_ALAN else None),
        )
        return cur.lastrowid, tip


def yoklama_ekle(kullanici_id: int, zaman: datetime | None = None, db_yolu=None) -> int | None:
    sonuc = hareket_ekle(kullanici_id, zaman, db_yolu=db_yolu)
    return sonuc[0] if sonuc else None


def yoklamalari_listele(tarih: str | None = None, kullanici_id: int | None = None,
                        db_yolu=None, baslangic: str | None = None, bitis: str | None = None,
                        tip: str | None = None, limit: int | None = None,
                        etkinlik_id: int | None = None) -> list[dict]:
    sql = """SELECT Y.Log_ID, Y.Tarih, Y.Saat, Y.Tip, Y.Yontem, Y.Alan, Y.Etkinlik_ID, E.Ad AS Etkinlik_Ad,
                    K.Kullanici_ID, K.Ad, K.Soyad, K.Rol
             FROM YOKLAMA Y JOIN KULLANICI K ON K.Kullanici_ID = Y.Kullanici_ID
                            LEFT JOIN ETKINLIK E ON E.Etkinlik_ID = Y.Etkinlik_ID"""
    kosullar, degerler = [], []
    if tarih:
        kosullar.append("Y.Tarih = ?"); degerler.append(tarih)
    if baslangic:
        kosullar.append("Y.Tarih >= ?"); degerler.append(baslangic)
    if bitis:
        kosullar.append("Y.Tarih <= ?"); degerler.append(bitis)
    if kullanici_id is not None:
        kosullar.append("Y.Kullanici_ID = ?"); degerler.append(kullanici_id)
    if tip:
        kosullar.append("Y.Tip = ?"); degerler.append(tip)
    if etkinlik_id is not None:
        kosullar.append("Y.Etkinlik_ID = ?"); degerler.append(etkinlik_id)
    if kosullar:
        sql += " WHERE " + " AND ".join(kosullar)
    sql += " ORDER BY Y.Tarih DESC, Y.Saat DESC, Y.Log_ID DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(sql, degerler).fetchall()]


def icerdekiler(simdi: datetime | None = None, db_yolu=None) -> list[dict]:
    simdi = simdi or datetime.now()
    sinir = (simdi - timedelta(hours=config.VARDIYA_MAX_SAAT)).strftime(ZAMAN_BICIMI)
    with baglanti(db_yolu) as conn:
        satirlar = conn.execute(
            """SELECT K.Kullanici_ID, K.Ad, K.Soyad, K.Rol, Y.Tarih, Y.Saat, Y.Tip
               FROM YOKLAMA Y JOIN KULLANICI K ON K.Kullanici_ID = Y.Kullanici_ID
               WHERE Y.Log_ID = (SELECT Y2.Log_ID FROM YOKLAMA Y2 WHERE Y2.Kullanici_ID = Y.Kullanici_ID
                                 AND (Y2.Tarih || ' ' || Y2.Saat) <= ?
                                 ORDER BY Y2.Tarih DESC, Y2.Saat DESC, Y2.Log_ID DESC LIMIT 1)
                 AND Y.Tip = 'Giriş' AND (Y.Tarih || ' ' || Y.Saat) >= ?
               ORDER BY Y.Tarih DESC, Y.Saat DESC""",
            (simdi.strftime(ZAMAN_BICIMI), sinir),
        ).fetchall()
    return [dict(s) for s in satirlar]


def yoklama_sil(log_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        cur = conn.execute("DELETE FROM YOKLAMA WHERE Log_ID = ?", (log_id,))
        return cur.rowcount == 1


def _saat_dogrula(metin: str, ad: str) -> str:
    try:
        return datetime.strptime(str(metin).strip(), "%H:%M").strftime("%H:%M")
    except ValueError:
        raise ValueError(f"{ad} 'SS:DD' biçiminde olmalı.") from None


GECE_EN_COK_DK = 12 * 60


def _sure_dk(baslangic: str, bitis: str) -> int:
    dk = lambda s: int(s[:2]) * 60 + int(s[3:])
    return (dk(bitis) - dk(baslangic)) % 1440


def bilet_turlerini_ayikla(metin) -> list[str]:
    turler = []
    for t in str(metin or "").split(","):
        t = " ".join(t.split())
        if t and t.casefold() not in {x.casefold() for x in turler}:
            turler.append(t[:30])
    return turler or ["Normal"]


def bilet_turleri(etkinlik: dict) -> list[str]:
    return bilet_turlerini_ayikla(etkinlik.get("Bilet_Turleri"))


def _etkinlik_alanlari(ad, tarih, baslangic, bitis, yer, katilimci_rol, tur, kapasite) -> tuple:
    ad = (ad or "").strip()
    if not ad:
        raise ValueError("Etkinlik adı boş olamaz.")
    try:
        tarih = datetime.strptime(str(tarih).strip(), "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ValueError("Tarih 'YYYY-AA-GG' biçiminde olmalı.") from None
    baslangic, bitis = _saat_dogrula(baslangic, "Başlangıç"), _saat_dogrula(bitis, "Bitiş")
    if baslangic >= bitis and not 0 < _sure_dk(baslangic, bitis) <= GECE_EN_COK_DK:
        raise ValueError("Bitiş saati başlangıçtan sonra olmalı. Gece yarısını geçen etkinlik en çok 12 saat sürebilir.")
    katilimci_rol = katilimci_rol or None
    if katilimci_rol is not None:
        _rol_kontrol(katilimci_rol)
    if tur not in config.ETKINLIK_TURLERI + config.ESKI_ETKINLIK_TURLERI:
        raise ValueError(f"Geçersiz etkinlik türü: {tur!r}")
    if kapasite in (None, ""):
        kapasite = None
    else:
        try:
            kapasite = int(kapasite)
        except (TypeError, ValueError):
            raise ValueError("Kapasite bir sayı olmalı.") from None
        if kapasite <= 0:
            raise ValueError("Kapasite 1 veya daha büyük olmalı.")
    return ad, tarih, baslangic, bitis, (yer or "").strip() or None, katilimci_rol, tur, kapasite


def etkinlik_ekle(ad: str, tarih: str, baslangic: str, bitis: str, yer: str | None = None,
                  katilimci_rol: str | None = None, db_yolu=None, tur: str = "Konferans",
                  kapasite: int | None = None, kayit_acik: bool = False, tekrar: int = 1,
                  bilet_turleri_metni: str = "Normal", sanatci: str | None = None,
                  aciklama: str | None = None) -> int:
    alanlar = list(_etkinlik_alanlari(ad, tarih, baslangic, bitis, yer, katilimci_rol, tur, kapasite))
    tekrar = int(tekrar or 1)
    if not 1 <= tekrar <= 52:
        raise ValueError("Tekrar sayısı 1–52 olmalı.")
    kod = secrets.token_urlsafe(8)
    ilk = datetime.strptime(alanlar[1], "%Y-%m-%d")
    idler = []
    with baglanti(db_yolu) as conn:
        for hafta in range(tekrar):
            alanlar[1] = (ilk + timedelta(weeks=hafta)).strftime("%Y-%m-%d")
            idler.append(conn.execute(
                """INSERT INTO ETKINLIK (Ad, Tarih, Baslangic, Bitis, Yer, Katilimci_Rol, Tur, Kapasite,
                                         Kayit_Kodu, Kayit_Acik, Bilet_Turleri) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*alanlar, kod, int(bool(kayit_acik)), ",".join(bilet_turlerini_ayikla(bilet_turleri_metni)))).lastrowid)
        conn.executemany("UPDATE ETKINLIK SET Sanatci = ?, Aciklama = ? WHERE Etkinlik_ID = ?",
                         [(*_vitrin_metinleri(sanatci, aciklama), i) for i in idler])
    return idler[0]


def _vitrin_metinleri(sanatci, aciklama) -> tuple:
    sanatci = " ".join(str(sanatci or "").split())[:80] or None
    aciklama = str(aciklama or "").strip().replace("\r\n", "\n")[:2000] or None
    return sanatci, aciklama


def etkinlik_guncelle(etkinlik_id: int, ad: str, tarih: str, baslangic: str, bitis: str,
                      yer: str | None = None, katilimci_rol: str | None = None, db_yolu=None,
                      tur: str = "Konferans", kapasite: int | None = None,
                      bilet_turleri_metni: str | None = None, sanatci: str | None = None,
                      aciklama: str | None = None) -> bool:
    alanlar = _etkinlik_alanlari(ad, tarih, baslangic, bitis, yer, katilimci_rol, tur, kapasite)
    with baglanti(db_yolu) as conn:
        cur = conn.execute("""UPDATE ETKINLIK SET Ad = ?, Tarih = ?, Baslangic = ?, Bitis = ?, Yer = ?,
                              Katilimci_Rol = ?, Tur = ?, Kapasite = ? WHERE Etkinlik_ID = ?""",
                           (*alanlar, etkinlik_id))
        if bilet_turleri_metni is not None:
            conn.execute("UPDATE ETKINLIK SET Bilet_Turleri = ? WHERE Etkinlik_ID = ?",
                         (",".join(bilet_turlerini_ayikla(bilet_turleri_metni)), etkinlik_id))
        conn.execute("UPDATE ETKINLIK SET Sanatci = ?, Aciklama = ? WHERE Etkinlik_ID = ?",
                     (*_vitrin_metinleri(sanatci, aciklama), etkinlik_id))
        _sira_ilerlet(conn, _kayit_kodu(conn, etkinlik_id))
        return cur.rowcount == 1


def etkinlik_afis_ayarla(etkinlik_id: int, dosya_adi: str | None, db_yolu=None) -> list[str]:
    e = etkinlik_getir(etkinlik_id, db_yolu)
    if not e:
        raise ValueError("Etkinlik bulunamadı.")
    with baglanti(db_yolu) as conn:
        if e["Kayit_Kodu"]:
            eskiler = {r[0] for r in conn.execute("SELECT Afis FROM ETKINLIK WHERE Kayit_Kodu = ? AND Afis IS NOT NULL",
                                                  (e["Kayit_Kodu"],))}
            conn.execute("UPDATE ETKINLIK SET Afis = ? WHERE Kayit_Kodu = ?", (dosya_adi, e["Kayit_Kodu"]))
        else:
            eskiler = {e["Afis"]} if e["Afis"] else set()
            conn.execute("UPDATE ETKINLIK SET Afis = ? WHERE Etkinlik_ID = ?", (dosya_adi, etkinlik_id))
        hala = {r[0] for r in conn.execute("SELECT DISTINCT Afis FROM ETKINLIK WHERE Afis IS NOT NULL")}
    return sorted(eskiler - hala)


def vitrin_etkinlikleri(simdi: datetime | None = None, gun: int | None = None, tur: str | None = None,
                        db_yolu=None) -> list[dict]:
    simdi = simdi or datetime.now()
    bitis = (simdi + timedelta(days=gun)).strftime("%Y-%m-%d") if gun else None
    sonuc, gorulen = [], {}
    for e in bitmemis_etkinlikler(simdi, db_yolu):
        anahtar = e["Kayit_Kodu"] or f"tek-{e['Etkinlik_ID']}"
        if anahtar in gorulen:
            gorulen[anahtar]["Oturum_Sayisi"] += 1
            continue
        e["Oturum_Sayisi"] = 1
        gorulen[anahtar] = e
        if bitis and e["Tarih"] > bitis:
            continue
        if tur and e["Tur"] != tur:
            continue
        sonuc.append(e)
    return sonuc


def kisinin_biletleri(kullanici_id: int, db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(
            f"""SELECT {_ETKINLIK_SAYILARI}, KT.Bilet_Turu,
                       EXISTS(SELECT 1 FROM YOKLAMA Y WHERE Y.Etkinlik_ID = E.Etkinlik_ID
                              AND Y.Kullanici_ID = KT.Kullanici_ID AND Y.Tip = 'Giriş') AS Geldi
                FROM KATILIMCI KT JOIN ETKINLIK E ON E.Etkinlik_ID = KT.Etkinlik_ID
                WHERE KT.Kullanici_ID = ? ORDER BY E.Tarih, E.Baslangic""", (kullanici_id,)).fetchall()]


def bitmemis_etkinlikler(simdi: datetime | None = None, db_yolu=None) -> list[dict]:
    simdi = simdi or datetime.now()
    dun = (simdi - timedelta(days=1)).strftime("%Y-%m-%d")
    return [e for e in etkinlikleri_listele(dun, None, db_yolu) if e["Bitis_Ani"] > simdi.strftime(ZAMAN_BICIMI)]


def etkinlik_getir(etkinlik_id: int, db_yolu=None) -> dict | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute(f"SELECT {_ETKINLIK_SAYILARI} FROM ETKINLIK E WHERE Etkinlik_ID = ?",
                             (etkinlik_id,)).fetchone()
    return dict(satir) if satir else None


_BITIS_ANI = "(CASE WHEN E.Bitis <= E.Baslangic THEN date(E.Tarih, '+1 day') ELSE E.Tarih END || ' ' || E.Bitis)"
_ETKINLIK_SAYILARI = f"""E.*, {_BITIS_ANI} AS Bitis_Ani,
    (SELECT COUNT(DISTINCT Y.Kullanici_ID) FROM YOKLAMA Y
      WHERE Y.Etkinlik_ID = E.Etkinlik_ID AND Y.Tip = 'Giriş') AS Katilan,
    (SELECT COUNT(*) FROM KATILIMCI K WHERE K.Etkinlik_ID = E.Etkinlik_ID) AS Kayitli"""


def etkinlikleri_listele(baslangic: str | None = None, bitis: str | None = None,
                         db_yolu=None) -> list[dict]:
    sql = f"SELECT {_ETKINLIK_SAYILARI} FROM ETKINLIK E"
    kosullar, degerler = [], []
    if baslangic:
        kosullar.append("E.Tarih >= ?"); degerler.append(baslangic)
    if bitis:
        kosullar.append("E.Tarih <= ?"); degerler.append(bitis)
    if kosullar:
        sql += " WHERE " + " AND ".join(kosullar)
    sql += " ORDER BY E.Tarih, E.Baslangic"
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(sql, degerler).fetchall()]


def etkinlik_serisi(kayit_kodu: str, db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(
            f"SELECT {_ETKINLIK_SAYILARI} FROM ETKINLIK E WHERE Kayit_Kodu = ? ORDER BY Tarih, Baslangic",
            (kayit_kodu,)).fetchall()]


def etkinlik_kayit_ayarla(etkinlik_id: int, acik: bool, db_yolu=None) -> None:
    e = etkinlik_getir(etkinlik_id, db_yolu)
    if not e:
        raise ValueError("Etkinlik bulunamadı.")
    with baglanti(db_yolu) as conn:
        if not e["Kayit_Kodu"]:
            conn.execute("UPDATE ETKINLIK SET Kayit_Kodu = ? WHERE Etkinlik_ID = ?",
                         (secrets.token_urlsafe(8), etkinlik_id))
        conn.execute("""UPDATE ETKINLIK SET Kayit_Acik = ? WHERE Kayit_Kodu =
                        (SELECT Kayit_Kodu FROM ETKINLIK WHERE Etkinlik_ID = ?)""", (int(acik), etkinlik_id))
        _sira_ilerlet(conn, _kayit_kodu(conn, etkinlik_id))


def etkinlik_sil(etkinlik_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        kod = _kayit_kodu(conn, etkinlik_id)
        silindi = conn.execute("DELETE FROM ETKINLIK WHERE Etkinlik_ID = ?", (etkinlik_id,)).rowcount == 1
        conn.execute("DELETE FROM BEKLEME WHERE Kayit_Kodu NOT IN (SELECT Kayit_Kodu FROM ETKINLIK WHERE Kayit_Kodu IS NOT NULL)")
        _sira_ilerlet(conn, kod)
        return silindi


def aktif_etkinlik(zaman: datetime | None = None, db_yolu=None) -> dict | None:
    zaman = zaman or datetime.now()
    an = zaman.strftime(ZAMAN_BICIMI)
    erken = (zaman + timedelta(minutes=config.ETKINLIK_ERKEN_GIRIS_DK)).strftime(ZAMAN_BICIMI)
    with baglanti(db_yolu) as conn:
        satir = conn.execute(
            f"""SELECT {_ETKINLIK_SAYILARI} FROM ETKINLIK E
               WHERE E.Tarih >= ? AND E.Tarih || ' ' || E.Baslangic <= ? AND {_BITIS_ANI} >= ?
               ORDER BY (E.Tarih || ' ' || E.Baslangic <= ?) DESC, E.Tarih DESC, E.Baslangic DESC LIMIT 1""",
            ((zaman - timedelta(days=1)).strftime("%Y-%m-%d"), erken, an, an),
        ).fetchone()
    return dict(satir) if satir else None


def liste_modu(etkinlik: dict) -> bool:
    return bool(etkinlik.get("Kayit_Acik")) or bool(etkinlik.get("Kayitli"))


def etkinlik_beklenenler(etkinlik: dict, db_yolu=None) -> list[dict]:
    if liste_modu(etkinlik):
        return katilimcilar(etkinlik["Etkinlik_ID"], db_yolu)
    kisiler = kullanicilari_listele(db_yolu)
    rol = etkinlik.get("Katilimci_Rol")
    return [k for k in kisiler if rol is None or k["Rol"] == rol]


def _bilet_turu_dogrula(etkinlik_id: int, bilet_turu: str | None, db_yolu=None) -> str:
    e = etkinlik_getir(etkinlik_id, db_yolu)
    turler = bilet_turleri(e) if e else ["Normal"]
    if not bilet_turu:
        return turler[0]
    eslesen = next((t for t in turler if t.casefold() == str(bilet_turu).strip().casefold()), None)
    if not eslesen:
        raise ValueError(f"Geçersiz bilet türü. Bu etkinlikte: {', '.join(turler)}")
    return eslesen


def katilimci_ekle(etkinlik_id: int, kullanici_id: int, kaynak: str = "Panel", db_yolu=None,
                   bilet_turu: str | None = None) -> bool:
    bilet_turu = _bilet_turu_dogrula(etkinlik_id, bilet_turu, db_yolu)
    with baglanti(db_yolu) as conn:
        try:
            conn.execute("""INSERT INTO KATILIMCI (Etkinlik_ID, Kullanici_ID, Kayit_Zamani, Kaynak, Bilet_Turu)
                            VALUES (?, ?, ?, ?, ?)""", (etkinlik_id, kullanici_id, _simdi_metin(), kaynak, bilet_turu))
            _sira_ilerlet(conn, _kayit_kodu(conn, etkinlik_id))
            return True
        except sqlite3.IntegrityError as e:
            if "UNIQUE" in str(e) or "PRIMARY KEY" in str(e):
                return False
            raise ValueError("Etkinlik ya da kişi bulunamadı.") from None


def katilimci_bilet_degistir(etkinlik_id: int, kullanici_id: int, bilet_turu: str, db_yolu=None) -> bool:
    bilet_turu = _bilet_turu_dogrula(etkinlik_id, bilet_turu, db_yolu)
    with baglanti(db_yolu) as conn:
        return conn.execute("UPDATE KATILIMCI SET Bilet_Turu = ? WHERE Etkinlik_ID = ? AND Kullanici_ID = ?",
                            (bilet_turu, etkinlik_id, kullanici_id)).rowcount == 1


def bilet_turu_getir(etkinlik_id: int, kullanici_id: int, db_yolu=None) -> str | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute("SELECT Bilet_Turu FROM KATILIMCI WHERE Etkinlik_ID = ? AND Kullanici_ID = ?",
                             (etkinlik_id, kullanici_id)).fetchone()
    return satir[0] if satir else None


def katilimci_sil(etkinlik_id: int, kullanici_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        silindi = conn.execute("DELETE FROM KATILIMCI WHERE Etkinlik_ID = ? AND Kullanici_ID = ?",
                               (etkinlik_id, kullanici_id)).rowcount == 1
        _sira_ilerlet(conn, _kayit_kodu(conn, etkinlik_id))
        return silindi


def katilimcilar(etkinlik_id: int, db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(
            f"""SELECT {_K}, KT.Kayit_Zamani, KT.Kaynak, KT.Bilet_Turu, (V.Vektor_ID IS NOT NULL) AS Yuz_Kayitli
               FROM KATILIMCI KT JOIN KULLANICI K ON K.Kullanici_ID = KT.Kullanici_ID
               LEFT JOIN YUZ_VEKTORU V ON V.Kullanici_ID = K.Kullanici_ID
               WHERE KT.Etkinlik_ID = ? ORDER BY K.Soyad, K.Ad""", (etkinlik_id,)).fetchall()]


def acik_seri(kayit_kodu: str, db_yolu=None) -> list[dict]:
    an = datetime.now().strftime(ZAMAN_BICIMI)
    return [e for e in etkinlik_serisi(kayit_kodu, db_yolu) if e["Bitis_Ani"] > an]


def _kayda_acik_seri(kayit_kodu: str, db_yolu=None) -> list[dict]:
    seri = acik_seri(kayit_kodu, db_yolu)
    if not seri or not seri[0]["Kayit_Acik"]:
        raise ValueError("Bu etkinliğin online kaydı kapalı.")
    return seri


def _bilet_kes(seri: list[dict], kullanici_id: int | None, yeni_kisi: tuple | None, bilet_turu: str, db_yolu,
               form_no: str | None = None) -> tuple[int, int]:
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if yeni_kisi:
            onceki = _form_sahibi(conn, seri[0]["Kayit_Kodu"], form_no, *yeni_kisi)
            if onceki:
                return onceki, 0
            kullanici_id = conn.execute("INSERT INTO KULLANICI (Ad, Soyad, Rol) VALUES (?, ?, 'Katılımcı')", yeni_kisi).lastrowid
            if form_no:
                conn.execute("DELETE FROM FORM_GONDERIMI WHERE Zaman < ?",
                             ((datetime.now() - timedelta(days=1)).strftime(ZAMAN_BICIMI),))
                conn.execute("INSERT INTO FORM_GONDERIMI (Form_No, Kayit_Kodu, Kullanici_ID, Zaman) VALUES (?, ?, ?, ?)",
                             (form_no, seri[0]["Kayit_Kodu"], kullanici_id, _simdi_metin()))
        alinmis = {r[0] for r in conn.execute("SELECT Etkinlik_ID FROM KATILIMCI WHERE Kullanici_ID = ?", (kullanici_id,))}
        eksik = [e["Etkinlik_ID"] for e in seri if e["Etkinlik_ID"] not in alinmis]
        for eid in eksik:
            kapasite, kayitli = conn.execute("""SELECT Kapasite, (SELECT COUNT(*) FROM KATILIMCI WHERE Etkinlik_ID = E.Etkinlik_ID)
                                                FROM ETKINLIK E WHERE Etkinlik_ID = ?""", (eid,)).fetchone() or (0, 0)
            if kapasite is not None and kayitli >= kapasite:
                raise ValueError("Üzgünüz, kontenjan doldu.")
        conn.executemany("""INSERT INTO KATILIMCI (Etkinlik_ID, Kullanici_ID, Kayit_Zamani, Kaynak, Bilet_Turu)
                            VALUES (?, ?, ?, 'Form', ?)""", [(eid, kullanici_id, _simdi_metin(), bilet_turu) for eid in eksik])
        conn.execute("DELETE FROM BEKLEME WHERE Kayit_Kodu = ? AND Kullanici_ID = ?", (seri[0]["Kayit_Kodu"], kullanici_id))
        return kullanici_id, len(eksik)


def _form_sahibi(conn, kayit_kodu: str, form_no: str | None, ad: str, soyad: str) -> int | None:
    if not form_no:
        return None
    satir = conn.execute("""SELECT F.Kullanici_ID FROM FORM_GONDERIMI F JOIN KULLANICI K ON K.Kullanici_ID = F.Kullanici_ID
                            WHERE F.Form_No = ? AND F.Kayit_Kodu = ? AND K.Ad = ? AND K.Soyad = ?""",
                         (form_no, kayit_kodu, ad, soyad)).fetchone()
    return satir[0] if satir else None


def form_sahibi(kayit_kodu: str, form_no: str | None, ad: str, soyad: str, db_yolu=None) -> int | None:
    with baglanti(db_yolu) as conn:
        return _form_sahibi(conn, kayit_kodu, form_no, (ad or "").strip(), (soyad or "").strip())


def online_kayit(kayit_kodu: str, ad: str, soyad: str, db_yolu=None, bilet_turu: str | None = None,
                 form_no: str | None = None) -> tuple[int, str]:
    seri = _kayda_acik_seri(kayit_kodu, db_yolu)
    ad, soyad = (ad or "").strip(), (soyad or "").strip()
    if not ad or not soyad or len(ad) > 60 or len(soyad) > 60:
        raise ValueError("Ad ve soyad girin.")
    bilet_turu = _bilet_turu_dogrula(seri[0]["Etkinlik_ID"], bilet_turu, db_yolu)
    kid, _ = _bilet_kes(seri, None, (ad, soyad), bilet_turu, db_yolu, form_no)
    return kid, qr_kodu_getir(kid, db_yolu=db_yolu)


def hesapla_kayit(kayit_kodu: str, kullanici_id: int, bilet_turu: str | None = None, db_yolu=None) -> int:
    seri = _kayda_acik_seri(kayit_kodu, db_yolu)
    bilet_turu = _bilet_turu_dogrula(seri[0]["Etkinlik_ID"], bilet_turu, db_yolu)
    _, eklenen = _bilet_kes(seri, kullanici_id, None, bilet_turu, db_yolu)
    if not eklenen:
        raise ValueError("Bu etkinliğe zaten kayıtlısın.")
    return eklenen


def _kayit_kodu(conn, etkinlik_id: int) -> str | None:
    satir = conn.execute("SELECT Kayit_Kodu FROM ETKINLIK WHERE Etkinlik_ID = ?", (etkinlik_id,)).fetchone()
    return satir[0] if satir else None


def _sira_ilerlet(conn, kayit_kodu: str | None) -> int:
    if not kayit_kodu:
        return 0
    seri = conn.execute(f"""SELECT Etkinlik_ID, Kapasite, Bilet_Turleri FROM ETKINLIK E
                            WHERE Kayit_Kodu = ? AND Kayit_Acik = 1 AND {_BITIS_ANI} > ?""", (kayit_kodu, _simdi_metin())).fetchall()
    if not seri:
        return 0
    verilen, dolu = 0, False
    for b in conn.execute("SELECT * FROM BEKLEME WHERE Kayit_Kodu = ? AND Yerlesme IS NULL ORDER BY Bekleme_ID", (kayit_kodu,)).fetchall():
        kid = b["Kullanici_ID"]
        alinmis = {r[0] for r in conn.execute("SELECT Etkinlik_ID FROM KATILIMCI WHERE Kullanici_ID = ?", (kid,))}
        eksik = [e for e in seri if e["Etkinlik_ID"] not in alinmis]
        if not eksik:
            conn.execute("DELETE FROM BEKLEME WHERE Bekleme_ID = ?", (b["Bekleme_ID"],))
            continue
        dolu = dolu or any(e["Kapasite"] is not None and e["Kapasite"] <= conn.execute(
            "SELECT COUNT(*) FROM KATILIMCI WHERE Etkinlik_ID = ?", (e["Etkinlik_ID"],)).fetchone()[0] for e in eksik)
        if dolu:
            continue
        for e in eksik:
            turler = bilet_turleri(dict(e))
            conn.execute("""INSERT INTO KATILIMCI (Etkinlik_ID, Kullanici_ID, Kayit_Zamani, Kaynak, Bilet_Turu)
                            VALUES (?, ?, ?, 'Form', ?)""",
                         (e["Etkinlik_ID"], kid, _simdi_metin(), b["Bilet_Turu"] if b["Bilet_Turu"] in turler else turler[0]))
        conn.execute("UPDATE BEKLEME SET Yerlesme = ?, Goruldu = 0 WHERE Bekleme_ID = ?", (_simdi_metin(), b["Bekleme_ID"]))
        verilen += 1
    return verilen


def bilet_iptal(etkinlik_id: int, kullanici_id: int, db_yolu=None) -> int:
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        kod = _kayit_kodu(conn, etkinlik_id)
        birakilan = [r[0] for r in conn.execute(
            """SELECT E.Etkinlik_ID FROM KATILIMCI KT JOIN ETKINLIK E ON E.Etkinlik_ID = KT.Etkinlik_ID
               WHERE KT.Kullanici_ID = ? AND (E.Etkinlik_ID = ? OR E.Kayit_Kodu = ?) AND E.Tarih || ' ' || E.Baslangic > ?
                     AND NOT EXISTS (SELECT 1 FROM YOKLAMA Y WHERE Y.Etkinlik_ID = E.Etkinlik_ID
                                     AND Y.Kullanici_ID = KT.Kullanici_ID AND Y.Tip = 'Giriş')""",
            (kullanici_id, etkinlik_id, kod, _simdi_metin()))]
        if etkinlik_id not in birakilan:
            raise ValueError("Bu bilet iptal edilemez: etkinlik başladı, giriş yaptın ya da biletin yok.")
        conn.executemany("DELETE FROM KATILIMCI WHERE Etkinlik_ID = ? AND Kullanici_ID = ?", [(e, kullanici_id) for e in birakilan])
        conn.execute("DELETE FROM BEKLEME WHERE Kayit_Kodu = ? AND Kullanici_ID = ?", (kod, kullanici_id))
        _sira_ilerlet(conn, kod)
        return len(birakilan)


def seri_dolu(seri: list[dict]) -> bool:
    return any(e["Kapasite"] is not None and e["Kayitli"] >= e["Kapasite"] for e in seri)


def beklemeye_ekle(kayit_kodu: str, kullanici_id: int, bilet_turu: str | None = None, db_yolu=None) -> int:
    seri = _kayda_acik_seri(kayit_kodu, db_yolu)
    bilet_turu = _bilet_turu_dogrula(seri[0]["Etkinlik_ID"], bilet_turu, db_yolu)
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        eksik = [e["Etkinlik_ID"] for e in seri if not conn.execute(
            "SELECT 1 FROM KATILIMCI WHERE Etkinlik_ID = ? AND Kullanici_ID = ?", (e["Etkinlik_ID"], kullanici_id)).fetchone()]
        if not eksik:
            raise ValueError("Bu etkinliğe zaten kayıtlısın.")
        if not any(conn.execute("""SELECT Kapasite IS NOT NULL AND Kapasite <= (SELECT COUNT(*) FROM KATILIMCI
                   WHERE Etkinlik_ID = E.Etkinlik_ID) FROM ETKINLIK E WHERE Etkinlik_ID = ?""", (e,)).fetchone()[0] for e in eksik):
            raise ValueError("Yer açıldı, beklemene gerek yok. Biletini şimdi alabilirsin.")
        conn.execute("DELETE FROM BEKLEME WHERE Kayit_Kodu = ? AND Kullanici_ID = ? AND Yerlesme IS NOT NULL", (kayit_kodu, kullanici_id))
        conn.execute("INSERT OR IGNORE INTO BEKLEME (Kayit_Kodu, Kullanici_ID, Bilet_Turu, Zaman) VALUES (?, ?, ?, ?)",
                     (kayit_kodu, kullanici_id, bilet_turu, _simdi_metin()))
    return bekleme_sirasi(kayit_kodu, kullanici_id, db_yolu)


def beklemeden_cik(kayit_kodu: str, kullanici_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        return conn.execute("DELETE FROM BEKLEME WHERE Kayit_Kodu = ? AND Kullanici_ID = ? AND Yerlesme IS NULL",
                            (kayit_kodu, kullanici_id)).rowcount == 1


def bekleme_listesi(kayit_kodu: str | None, db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute("""SELECT B.Kullanici_ID, K.Ad, K.Soyad, B.Bilet_Turu, B.Zaman FROM BEKLEME B
                    JOIN KULLANICI K ON K.Kullanici_ID = B.Kullanici_ID
                    WHERE B.Kayit_Kodu = ? AND B.Yerlesme IS NULL ORDER BY B.Bekleme_ID""", (kayit_kodu,))]


def bekleme_sirasi(kayit_kodu: str | None, kullanici_id: int, db_yolu=None) -> int | None:
    return next((i for i, b in enumerate(bekleme_listesi(kayit_kodu, db_yolu), 1) if b["Kullanici_ID"] == kullanici_id), None)


def kisinin_beklemeleri(kullanici_id: int, db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        kodlar = [r[0] for r in conn.execute("SELECT Kayit_Kodu FROM BEKLEME WHERE Kullanici_ID = ? AND Yerlesme IS NULL", (kullanici_id,))]
    seriler = [(k, acik_seri(k, db_yolu)) for k in kodlar]
    return [s[0] | {"Sira": bekleme_sirasi(k, kullanici_id, db_yolu)} for k, s in seriler if s]


def yeni_yerlesenler(kullanici_id: int, db_yolu=None) -> list[str]:
    with baglanti(db_yolu) as conn:
        adlar = [r[0] for r in conn.execute("""SELECT DISTINCT E.Ad FROM BEKLEME B JOIN ETKINLIK E ON E.Kayit_Kodu = B.Kayit_Kodu
                 WHERE B.Kullanici_ID = ? AND B.Yerlesme IS NOT NULL AND B.Goruldu = 0
                       AND EXISTS (SELECT 1 FROM KATILIMCI KT WHERE KT.Etkinlik_ID = E.Etkinlik_ID
                                   AND KT.Kullanici_ID = B.Kullanici_ID)""", (kullanici_id,))]
        conn.execute("UPDATE BEKLEME SET Goruldu = 1 WHERE Kullanici_ID = ? AND Yerlesme IS NOT NULL", (kullanici_id,))
        return adlar


def telefon_normallestir(metin: str) -> str:
    rakam = re.sub(r"\D", "", metin or "")
    if len(rakam) == 12 and rakam.startswith("90"):
        rakam = rakam[2:]
    elif len(rakam) == 11 and rakam.startswith("0"):
        rakam = rakam[1:]
    if len(rakam) != 10 or not rakam.startswith("5"):
        raise ValueError("Geçerli bir cep telefonu numarası girin (05xx xxx xx xx).")
    return rakam


def telefon_goster(telefon: str | None) -> str:
    t = telefon or ""
    return f"0{t[:3]} {t[3:6]} {t[6:8]} {t[8:]}" if len(t) == 10 else t


def _sifre_ozeti(sifre: str) -> str:
    from werkzeug.security import generate_password_hash
    if len(sifre or "") < 8:
        raise ValueError("Şifre en az 8 karakter olmalı.")
    return generate_password_hash(sifre)


def hesap_olustur(ad: str, soyad: str, telefon: str, sifre: str, db_yolu=None) -> int:
    ad, soyad = " ".join((ad or "").split()), " ".join((soyad or "").split())
    if not ad or not soyad or len(ad) > 60 or len(soyad) > 60:
        raise ValueError("Ad ve soyad girin.")
    telefon, ozet = telefon_normallestir(telefon), _sifre_ozeti(sifre)
    with baglanti(db_yolu) as conn:
        try:
            return conn.execute("INSERT INTO KULLANICI (Ad, Soyad, Rol, Telefon, Sifre_Ozeti) VALUES (?, ?, 'Katılımcı', ?, ?)",
                                (ad, soyad, telefon, ozet)).lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Bu telefon numarasıyla zaten bir hesap var. Giriş yapın.") from None


def hesap_bagla(kullanici_id: int, telefon: str, sifre: str, db_yolu=None) -> None:
    telefon, ozet = telefon_normallestir(telefon), _sifre_ozeti(sifre)
    with baglanti(db_yolu) as conn:
        try:
            n = conn.execute("UPDATE KULLANICI SET Telefon = ?, Sifre_Ozeti = ? WHERE Kullanici_ID = ? AND Sifre_Ozeti IS NULL",
                             (telefon, ozet, kullanici_id)).rowcount
        except sqlite3.IntegrityError:
            raise ValueError("Bu telefon numarasıyla zaten bir hesap var. O hesapla giriş yapın.") from None
    if not n:
        raise ValueError("Bu kayda zaten bir hesap bağlı. Giriş yapın.")


def hesap_dogrula(telefon: str, sifre: str, db_yolu=None) -> dict | None:
    from werkzeug.security import check_password_hash
    try:
        telefon = telefon_normallestir(telefon)
    except ValueError:
        return None
    with baglanti(db_yolu) as conn:
        satir = conn.execute("SELECT Kullanici_ID, Sifre_Ozeti FROM KULLANICI WHERE Telefon = ? AND Sifre_Ozeti IS NOT NULL",
                             (telefon,)).fetchone()
    if satir and check_password_hash(satir["Sifre_Ozeti"], sifre or ""):
        return kullanici_getir(satir["Kullanici_ID"], db_yolu)
    return None


def hesap_sifre_degistir(kullanici_id: int, eski: str | None, yeni: str, db_yolu=None) -> None:
    from werkzeug.security import check_password_hash
    with baglanti(db_yolu) as conn:
        k = conn.execute("SELECT Sifre_Ozeti FROM KULLANICI WHERE Kullanici_ID = ?", (kullanici_id,)).fetchone()
    if not k or not k["Sifre_Ozeti"]:
        raise ValueError("Bu kişinin hesabı yok.")
    if eski is not None and not check_password_hash(k["Sifre_Ozeti"], eski):
        raise ValueError("Mevcut şifre hatalı.")
    with baglanti(db_yolu) as conn:
        conn.execute("UPDATE KULLANICI SET Sifre_Ozeti = ? WHERE Kullanici_ID = ?", (_sifre_ozeti(yeni), kullanici_id))


def hesap_bilgi_guncelle(kullanici_id: int, ad: str, soyad: str, db_yolu=None) -> None:
    ad, soyad = " ".join((ad or "").split()), " ".join((soyad or "").split())
    if not ad or not soyad or len(ad) > 60 or len(soyad) > 60:
        raise ValueError("Ad ve soyad girin.")
    with baglanti(db_yolu) as conn:
        conn.execute("UPDATE KULLANICI SET Ad = ?, Soyad = ? WHERE Kullanici_ID = ?", (ad, soyad, kullanici_id))


def etkinlik_icerdekiler(etkinlik_id: int, db_yolu=None) -> list[dict]:
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(
            """SELECT K.Kullanici_ID, K.Ad, K.Soyad, K.Rol, Y.Saat FROM YOKLAMA Y
               JOIN KULLANICI K ON K.Kullanici_ID = Y.Kullanici_ID
               WHERE Y.Etkinlik_ID = ? AND Y.Tip = 'Giriş' AND Y.Log_ID = (
                   SELECT Y2.Log_ID FROM YOKLAMA Y2 WHERE Y2.Kullanici_ID = Y.Kullanici_ID
                     AND Y2.Etkinlik_ID = Y.Etkinlik_ID
                   ORDER BY Y2.Tarih DESC, Y2.Saat DESC, Y2.Log_ID DESC LIMIT 1)
               ORDER BY Y.Saat DESC""", (etkinlik_id,)).fetchall()]


def hareket_ayrintisi(log_id: int, db_yolu=None) -> dict | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute(
            """SELECT Y.Log_ID, Y.Tarih, Y.Saat, Y.Tip, Y.Yontem, Y.Alan, Y.Etkinlik_ID, K.Kullanici_ID, K.Ad, K.Soyad,
                      (SELECT 1 FROM KATILIMCI KT WHERE KT.Etkinlik_ID = Y.Etkinlik_ID
                        AND KT.Kullanici_ID = Y.Kullanici_ID) AS Listede
               FROM YOKLAMA Y JOIN KULLANICI K ON K.Kullanici_ID = Y.Kullanici_ID WHERE Y.Log_ID = ?""",
            (log_id,)).fetchone()
    if not satir:
        return None
    sonuc = dict(satir)
    e = etkinlik_getir(sonuc["Etkinlik_ID"], db_yolu) if sonuc["Etkinlik_ID"] else None
    sonuc["etkinlik"] = e
    sonuc["kayitli"] = (bool(sonuc.pop("Listede")) if e and liste_modu(e) else None)
    return sonuc


def son_log_id(db_yolu=None) -> int:
    with baglanti(db_yolu) as conn:
        return conn.execute("SELECT COALESCE(MAX(Log_ID), 0) FROM YOKLAMA").fetchone()[0]


BILETSIZ = "Bu etkinliğe bileti yok"


def giris_yetkisi(kullanici_id: int, etkinlik: dict | None, alan: str | None = None, db_yolu=None) -> tuple[bool, str | None]:
    if etkinlik and liste_modu(etkinlik):
        with baglanti(db_yolu) as conn:
            if not conn.execute("SELECT 1 FROM KATILIMCI WHERE Etkinlik_ID = ? AND Kullanici_ID = ?",
                                (etkinlik["Etkinlik_ID"], kullanici_id)).fetchone():
                return False, BILETSIZ
    return alan_yetkisi(kullanici_id, etkinlik, alan, db_yolu)


def alan_yetkisi(kullanici_id: int, etkinlik: dict | None, alan: str | None, db_yolu=None) -> tuple[bool, str | None]:
    if not alan or alan == config.GENEL_ALAN:
        return True, None
    if not etkinlik:
        return False, "Şu an süren etkinlik yok"
    with baglanti(db_yolu) as conn:
        satir = conn.execute("SELECT Bilet_Turu FROM KATILIMCI WHERE Etkinlik_ID = ? AND Kullanici_ID = ?",
                             (etkinlik["Etkinlik_ID"], kullanici_id)).fetchone()
    if not satir:
        return False, "Bu etkinliğe kayıtlı değil"
    if satir["Bilet_Turu"].casefold() != alan.casefold():
        return False, f"Bileti {satir['Bilet_Turu']}, bu alan {alan}"
    return True, None


def giris_reddi_ekle(kullanici_id: int, etkinlik_id: int | None, alan: str, sebep: str,
                     zaman: datetime | None = None, db_yolu=None) -> int:
    zaman = zaman or datetime.now()
    with baglanti(db_yolu) as conn:
        return conn.execute("""INSERT INTO GIRIS_REDDI (Tarih, Saat, Kullanici_ID, Etkinlik_ID, Alan, Sebep)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            (zaman.strftime("%Y-%m-%d"), zaman.strftime("%H:%M"), kullanici_id, etkinlik_id,
                             alan, sebep)).lastrowid


def giris_redleri(etkinlik_id: int | None = None, son_id: int = 0, db_yolu=None) -> list[dict]:
    sql = """SELECT R.*, K.Ad, K.Soyad, K.Rol FROM GIRIS_REDDI R JOIN KULLANICI K ON K.Kullanici_ID = R.Kullanici_ID
             WHERE R.Red_ID > ?"""
    degerler: list = [son_id]
    if etkinlik_id is not None:
        sql += " AND R.Etkinlik_ID = ?"; degerler.append(etkinlik_id)
    with baglanti(db_yolu) as conn:
        return [dict(s) for s in conn.execute(sql + " ORDER BY R.Red_ID DESC", degerler).fetchall()]


def son_red_id(db_yolu=None) -> int:
    with baglanti(db_yolu) as conn:
        return conn.execute("SELECT COALESCE(MAX(Red_ID), 0) FROM GIRIS_REDDI").fetchone()[0]


def suresi_dolan_yuzleri_sil(simdi: datetime | None = None, saat: int | None = None, db_yolu=None) -> list[int]:
    simdi = simdi or datetime.now()
    if saat is None:
        saat = int(ayar_getir("yuz_saklama_saat", "24", db_yolu) or 0)
    if saat <= 0:
        return []
    sinir = (simdi - timedelta(hours=saat)).strftime(ZAMAN_BICIMI)
    with baglanti(db_yolu) as conn:
        idler = [r[0] for r in conn.execute(
            f"""SELECT V.Kullanici_ID FROM YUZ_VEKTORU V
               JOIN KULLANICI K ON K.Kullanici_ID = V.Kullanici_ID
               LEFT JOIN KATILIMCI KT ON KT.Kullanici_ID = V.Kullanici_ID
               LEFT JOIN ETKINLIK E ON E.Etkinlik_ID = KT.Etkinlik_ID
               GROUP BY V.Kullanici_ID
               HAVING CASE WHEN COUNT(E.Etkinlik_ID) = 0 THEN K.Rol = 'Katılımcı' ELSE MAX({_BITIS_ANI}) < ? END
                      AND COALESCE(MAX(V.Izin_Tarihi), '') < ?""",
            (sinir, sinir)).fetchall()]
        if idler:
            conn.executemany("DELETE FROM YUZ_VEKTORU WHERE Kullanici_ID = ?", [(i,) for i in idler])
    if idler:
        ayar_kaydet("son_yuz_temizligi", f"{simdi.strftime(ZAMAN_BICIMI)} · {len(idler)} kişi", db_yolu)
    return idler


def qr_kodu_getir(kullanici_id: int, olustur: bool = True, db_yolu=None) -> str | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute("SELECT Kod FROM QR_KODU WHERE Kullanici_ID = ?", (kullanici_id,)).fetchone()
    if satir:
        return satir["Kod"]
    return qr_kodu_yenile(kullanici_id, db_yolu) if olustur else None


def qr_kodu_yenile(kullanici_id: int, db_yolu=None) -> str:
    kod = secrets.token_urlsafe(12)
    with baglanti(db_yolu) as conn:
        conn.execute("""INSERT INTO QR_KODU (Kullanici_ID, Kod, Olusturma, Baglanti) VALUES (?, ?, ?, ?)
                        ON CONFLICT(Kullanici_ID) DO UPDATE SET Kod = excluded.Kod, Olusturma = excluded.Olusturma,
                                                                Baglanti = excluded.Baglanti""",
                     (kullanici_id, kod, _simdi_metin(), secrets.token_urlsafe(18)))
    return kod


def baglanti_kodu_getir(kullanici_id: int, db_yolu=None) -> str:
    qr_kodu_getir(kullanici_id, db_yolu=db_yolu)
    with baglanti(db_yolu) as conn:
        conn.execute("UPDATE QR_KODU SET Baglanti = ? WHERE Kullanici_ID = ? AND Baglanti IS NULL",
                     (secrets.token_urlsafe(18), kullanici_id))
        return conn.execute("SELECT Baglanti FROM QR_KODU WHERE Kullanici_ID = ?", (kullanici_id,)).fetchone()[0]


def baglanti_ile_kullanici(kod: str, db_yolu=None) -> dict | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute(f"""SELECT {_K} FROM QR_KODU Q JOIN KULLANICI K ON K.Kullanici_ID = Q.Kullanici_ID
                                WHERE Q.Baglanti = ?""", (kod,)).fetchone()
    return dict(satir) if satir else None


def qr_ile_kullanici(icerik: str, db_yolu=None) -> dict | None:
    icerik = (icerik or "").strip()
    if not icerik.startswith(config.QR_ONEK):
        return None
    kod = icerik[len(config.QR_ONEK):]
    with baglanti(db_yolu) as conn:
        satir = conn.execute(f"""SELECT {_K} FROM QR_KODU Q JOIN KULLANICI K ON K.Kullanici_ID = Q.Kullanici_ID
                                WHERE Q.Kod = ?""", (kod,)).fetchone()
    return dict(satir) if satir else None


def ayarlar(db_yolu=None) -> dict:
    with baglanti(db_yolu) as conn:
        kayitli = {r["Anahtar"]: r["Deger"] for r in conn.execute("SELECT * FROM AYAR")}
    return {**config.VARSAYILAN_AYARLAR, **kayitli}


def ayar_getir(anahtar: str, varsayilan: str | None = None, db_yolu=None) -> str | None:
    with baglanti(db_yolu) as conn:
        satir = conn.execute("SELECT Deger FROM AYAR WHERE Anahtar = ?", (anahtar,)).fetchone()
    if satir:
        return satir["Deger"]
    return config.VARSAYILAN_AYARLAR.get(anahtar, varsayilan)


def ayar_kaydet(anahtar: str, deger: str, db_yolu=None) -> None:
    with baglanti(db_yolu) as conn:
        conn.execute("""INSERT INTO AYAR (Anahtar, Deger) VALUES (?, ?)
                        ON CONFLICT(Anahtar) DO UPDATE SET Deger = excluded.Deger""",
                     (anahtar, str(deger)))


def yonetici_var_mi(db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        return conn.execute("SELECT 1 FROM YONETICI LIMIT 1").fetchone() is not None


def yonetici_ekle(kullanici_adi: str, sifre: str, db_yolu=None) -> int:
    from werkzeug.security import generate_password_hash
    kullanici_adi = kullanici_adi.strip()
    if not kullanici_adi:
        raise ValueError("Kullanıcı adı boş olamaz.")
    if len(sifre) < 8:
        raise ValueError("Şifre en az 8 karakter olmalı.")
    with baglanti(db_yolu) as conn:
        try:
            return conn.execute("INSERT INTO YONETICI (Kullanici_Adi, Sifre_Ozeti) VALUES (?, ?)",
                                (kullanici_adi, generate_password_hash(sifre))).lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Bu kullanıcı adı zaten var.") from None


def yonetici_dogrula(kullanici_adi: str, sifre: str, db_yolu=None) -> dict | None:
    from werkzeug.security import check_password_hash
    with baglanti(db_yolu) as conn:
        satir = conn.execute("SELECT * FROM YONETICI WHERE Kullanici_Adi = ?",
                             (kullanici_adi.strip(),)).fetchone()
    if satir and check_password_hash(satir["Sifre_Ozeti"], sifre):
        return {"Yonetici_ID": satir["Yonetici_ID"], "Kullanici_Adi": satir["Kullanici_Adi"]}
    return None


def yonetici_adi_degistir(yonetici_id: int, yeni_ad: str, db_yolu=None) -> str:
    yeni_ad = (yeni_ad or "").strip()
    if not yeni_ad:
        raise ValueError("Kullanıcı adı boş olamaz.")
    with baglanti(db_yolu) as conn:
        try:
            conn.execute("UPDATE YONETICI SET Kullanici_Adi = ? WHERE Yonetici_ID = ?", (yeni_ad, yonetici_id))
        except sqlite3.IntegrityError:
            raise ValueError("Bu kullanıcı adı zaten var.") from None
    return yeni_ad


def yonetici_sifre_degistir(yonetici_id: int, yeni_sifre: str, db_yolu=None) -> None:
    from werkzeug.security import generate_password_hash
    if len(yeni_sifre) < 8:
        raise ValueError("Şifre en az 8 karakter olmalı.")
    with baglanti(db_yolu) as conn:
        conn.execute("UPDATE YONETICI SET Sifre_Ozeti = ? WHERE Yonetici_ID = ?",
                     (generate_password_hash(yeni_sifre), yonetici_id))


KOD_HARFLERI = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
KATILIMCI_KOD_DK = 30


def _kod_uret(uzunluk: int) -> str:
    return "".join(secrets.choice(KOD_HARFLERI) for _ in range(uzunluk))


def sifre_kodu_olustur(tur: str, sahip_id: int, db_yolu=None) -> str:
    from werkzeug.security import generate_password_hash
    yonetici = tur == "yonetici"
    kod = _kod_uret(16 if yonetici else 8)
    bitis = None if yonetici else (datetime.now() + timedelta(minutes=KATILIMCI_KOD_DK)).strftime(ZAMAN_BICIMI)
    with baglanti(db_yolu) as conn:
        if not yonetici and not conn.execute("SELECT 1 FROM KULLANICI WHERE Kullanici_ID = ? AND Sifre_Ozeti IS NOT NULL",
                                             (sahip_id,)).fetchone():
            raise ValueError("Bu kişinin hesabı yok.")
        conn.execute("INSERT OR REPLACE INTO SIFRE_KODU (Tur, Sahip_ID, Kod_Ozeti, Bitis) VALUES (?, ?, ?, ?)",
                     (tur, sahip_id, generate_password_hash(kod), bitis))
    return _kod_yaz(kod)


def _kod_yaz(kod: str) -> str:
    return "-".join(kod[i:i + 4] for i in range(0, len(kod), 4))


def _token_ozeti(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def sifre_baglantisi_olustur(kullanici_id: int, db_yolu=None) -> tuple[str, str]:
    kod, token = sifre_kodu_olustur("katilimci", kullanici_id, db_yolu), secrets.token_urlsafe(24)
    with baglanti(db_yolu) as conn:
        conn.execute("UPDATE SIFRE_KODU SET Baglanti_Ozeti = ? WHERE Tur = 'katilimci' AND Sahip_ID = ?", (_token_ozeti(token), kullanici_id))
    return kod, token


def _baglanti_kisisi(conn, token: str) -> int | None:
    satir = conn.execute("""SELECT S.Sahip_ID FROM SIFRE_KODU S JOIN KULLANICI K ON K.Kullanici_ID = S.Sahip_ID
                            WHERE S.Tur = 'katilimci' AND S.Baglanti_Ozeti = ? AND S.Bitis > ?""",
                         (_token_ozeti(token), _simdi_metin())).fetchone()
    return satir[0] if satir else None


def sifre_baglantisi_kisisi(token: str, db_yolu=None) -> dict | None:
    with baglanti(db_yolu) as conn:
        kid = _baglanti_kisisi(conn, token)
    return kullanici_getir(kid, db_yolu) if kid else None


def baglantiyla_sifre_yenile(token: str, yeni: str, db_yolu=None) -> int | None:
    ozet = _sifre_ozeti(yeni)
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        kid = _baglanti_kisisi(conn, token)
        if kid:
            _katilimci_sifresi_yaz(conn, kid, ozet)
        return kid


def _katilimci_sifresi_yaz(conn, kullanici_id: int, ozet: str) -> None:
    conn.execute("UPDATE KULLANICI SET Sifre_Ozeti = ? WHERE Kullanici_ID = ?", (ozet, kullanici_id))
    conn.execute("DELETE FROM SIFRE_KODU WHERE Tur = 'katilimci' AND Sahip_ID = ?", (kullanici_id,))
    conn.execute("DELETE FROM KURTARMA_KODU WHERE Kullanici_ID = ?", (kullanici_id,))
    conn.execute("DELETE FROM SIFRE_TALEBI WHERE Kullanici_ID = ?", (kullanici_id,))


def kurtarma_kodu_olustur(kullanici_id: int, db_yolu=None) -> str:
    from werkzeug.security import generate_password_hash
    kod = _kod_uret(12)
    with baglanti(db_yolu) as conn:
        conn.execute("INSERT OR REPLACE INTO KURTARMA_KODU (Kullanici_ID, Kod_Ozeti, Zaman) VALUES (?, ?, ?)",
                     (kullanici_id, generate_password_hash(kod), _simdi_metin()))
    return _kod_yaz(kod)


def kurtarma_var_mi(kullanici_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        return conn.execute("SELECT 1 FROM KURTARMA_KODU WHERE Kullanici_ID = ?", (kullanici_id,)).fetchone() is not None


def sifre_talebi_ekle(telefon: str, db_yolu=None) -> str:
    telefon, no = telefon_normallestir(telefon), f"{secrets.randbelow(9000) + 1000}"
    with baglanti(db_yolu) as conn:
        conn.execute("""INSERT OR REPLACE INTO SIFRE_TALEBI (Kullanici_ID, Talep_No, Zaman)
                        SELECT Kullanici_ID, ?, ? FROM KULLANICI WHERE Telefon = ? AND Sifre_Ozeti IS NOT NULL""",
                     (no, _simdi_metin(), telefon))
    return no


def sifre_talepleri(db_yolu=None) -> list[dict]:
    sinir = (datetime.now() - timedelta(days=1)).strftime(ZAMAN_BICIMI)
    with baglanti(db_yolu) as conn:
        conn.execute("DELETE FROM SIFRE_TALEBI WHERE Zaman < ?", (sinir,))
        return [dict(s) for s in conn.execute("""SELECT T.*, K.Ad, K.Soyad, K.Telefon FROM SIFRE_TALEBI T
                    JOIN KULLANICI K ON K.Kullanici_ID = T.Kullanici_ID ORDER BY T.Zaman, T.rowid""")]


def sifre_talebi_sil(kullanici_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        return conn.execute("DELETE FROM SIFRE_TALEBI WHERE Kullanici_ID = ?", (kullanici_id,)).rowcount == 1


def sifre_kodu_var_mi(tur: str, sahip_id: int, db_yolu=None) -> bool:
    with baglanti(db_yolu) as conn:
        return conn.execute("SELECT 1 FROM SIFRE_KODU WHERE Tur = ? AND Sahip_ID = ?", (tur, sahip_id)).fetchone() is not None


def kodla_sifre_yenile(kimlik: str, kod: str, yeni: str, db_yolu=None) -> tuple[str, int] | None:
    from werkzeug.security import check_password_hash
    ozet = _sifre_ozeti(yeni)
    kod = "".join(c for c in (kod or "").upper() if c.isalnum())
    try:
        telefon = telefon_normallestir(kimlik)
    except ValueError:
        telefon = None
    with baglanti(db_yolu) as conn:
        conn.execute("BEGIN IMMEDIATE")
        y = conn.execute("SELECT Yonetici_ID FROM YONETICI WHERE Kullanici_Adi = ?", ((kimlik or "").strip(),)).fetchone()
        k = None if y or not telefon else conn.execute(
            "SELECT Kullanici_ID FROM KULLANICI WHERE Telefon = ? AND Sifre_Ozeti IS NOT NULL", (telefon,)).fetchone()
        if not (y or k):
            return None
        tur, sahip = ("yonetici", y[0]) if y else ("katilimci", k[0])
        ozetler = [r[0] for r in conn.execute("""SELECT Kod_Ozeti FROM SIFRE_KODU WHERE Tur = ? AND Sahip_ID = ?
                                                 AND (Bitis IS NULL OR Bitis > ?)""", (tur, sahip, _simdi_metin()))]
        if k:
            ozetler += [r[0] for r in conn.execute("SELECT Kod_Ozeti FROM KURTARMA_KODU WHERE Kullanici_ID = ?", (sahip,))]
        if not any(check_password_hash(o, kod) for o in ozetler):
            return None
        if y:
            conn.execute("DELETE FROM SIFRE_KODU WHERE Tur = 'yonetici' AND Sahip_ID = ?", (sahip,))
            conn.execute("UPDATE YONETICI SET Sifre_Ozeti = ? WHERE Yonetici_ID = ?", (ozet, sahip))
        else:
            _katilimci_sifresi_yaz(conn, sahip, ozet)
        return tur, sahip


if __name__ == "__main__":
    veritabanini_olustur()
    print(f"Veri tabanı hazır: {config.DB_YOLU}")
