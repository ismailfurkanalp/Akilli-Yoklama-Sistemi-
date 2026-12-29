from __future__ import annotations

import os
import secrets
import subprocess
import sys
from datetime import date, datetime, timedelta
from functools import wraps

import base64
import socket

import re
from pathlib import Path

from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, send_from_directory,
                   session, url_for)

from src import config, database as db, kapi as kapi_kamera, katilim
from src.web import dbp

panel = Blueprint("panel", __name__)


def giris_gerekli(f):
    @wraps(f)
    def sarmal(*a, **k):
        if "yonetici_id" not in session:
            return redirect(url_for("panel.giris", sonra=request.path))
        return f(*a, **k)
    return sarmal


def oturum_gerekli(f):
    @wraps(f)
    def sarmal(*a, **k):
        if "yonetici_id" not in session and not aktif_katilimci():
            return redirect(url_for("panel.giris", sonra=request.full_path.rstrip("?")))
        return f(*a, **k)
    return sarmal


def _tarih_al(ad: str, varsayilan: date | None = None) -> date | None:
    metin = request.args.get(ad, "").strip()
    if not metin:
        return varsayilan
    try:
        return datetime.strptime(metin, "%Y-%m-%d").date()
    except ValueError:
        flash(f"Geçersiz tarih: {metin}", "hata")
        return varsayilan


def _oturum_ac(yonetici: dict) -> None:
    session.clear()
    session["yonetici_id"] = yonetici["Yonetici_ID"]
    session["kullanici_adi"] = yonetici["Kullanici_Adi"]


def etkinlik_ozeti(etkinlik: dict) -> dict:
    return katilim.etkinlik_katilimi(
        etkinlik, db.etkinlik_beklenenler(etkinlik, dbp()),
        db.yoklamalari_listele(etkinlik_id=etkinlik["Etkinlik_ID"], db_yolu=dbp()),
        int(db.ayar_getir("tolerans_dk", "0", dbp())))


def etkinlik_dolulugu(etkinlik: dict) -> dict:
    return katilim.doluluk(etkinlik, len(db.etkinlik_icerdekiler(etkinlik["Etkinlik_ID"], dbp())))


def qr_png(metin: str, olcek: int = 12) -> bytes:
    import cv2
    resim = cv2.QRCodeEncoder.create().encode(metin)
    resim = cv2.resize(resim, None, fx=olcek, fy=olcek, interpolation=cv2.INTER_NEAREST)
    resim = cv2.copyMakeBorder(resim, 4 * olcek, 4 * olcek, 4 * olcek, 4 * olcek, cv2.BORDER_CONSTANT, value=255)
    return cv2.imencode(".png", resim)[1].tobytes()


def _yerel_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("10.255.255.255", 1))
            return sk.getsockname()[0]
    except OSError:
        return None


def ag_adresi(yol: str) -> dict:
    host = request.host
    yerel = host.split(":")[0] in ("127.0.0.1", "localhost")
    port = host.split(":")[1] if ":" in host else "80"
    ag_ip = _yerel_ip() if yerel else None
    return {"url": (f"http://{ag_ip}:{port}{yol}" if ag_ip else request.host_url.rstrip("/") + yol),
            "yerel_url": request.host_url.rstrip("/") + yol, "ag_gerekli": yerel}


def kayit_baglantisi(kod: str) -> dict:
    return ag_adresi(url_for("panel.online_kayit", kod=kod))


def gunun_ozeti(gun: date | None = None) -> dict:
    gun = gun or date.today()
    hareketler = db.yoklamalari_listele(tarih=gun.isoformat(), db_yolu=dbp())
    girisler = [h for h in hareketler if h["Tip"] == "Giriş"]
    yuzle = sum(1 for h in girisler if h["Yontem"] == "Yüz")
    etkinlikler = db.etkinlikleri_listele(gun.isoformat(), gun.isoformat(), dbp())
    return {
        "gun": gun, "hareketler": hareketler, "etkinlikler": etkinlikler,
        "giris": len(girisler), "kisi": len({h["Kullanici_ID"] for h in girisler}),
        "yuzle": yuzle, "yuz_orani": round(100 * yuzle / len(girisler)) if girisler else None,
        "kayitli": sum(e["Kayitli"] for e in etkinlikler),
    }


@panel.route("/kurulum", methods=["GET", "POST"])
def kurulum():
    if db.yonetici_var_mi(dbp()):
        return redirect(url_for("panel.giris"))
    if request.method == "POST":
        f = request.form
        if f.get("sifre") != f.get("sifre2"):
            flash("Şifreler aynı değil.", "hata")
        else:
            try:
                yid = db.yonetici_ekle(f.get("kullanici_adi", ""), f.get("sifre", ""), dbp())
                if f.get("kurum_adi", "").strip():
                    db.ayar_kaydet("kurum_adi", f["kurum_adi"].strip(), dbp())
                _oturum_ac({"Yonetici_ID": yid, "Kullanici_Adi": f["kullanici_adi"].strip()})
                flash("Kurulum tamamlandı. Hoş geldiniz!", "tamam")
                return redirect(url_for("panel.ana"))
            except ValueError as e:
                flash(str(e), "hata")
    return render_template("kurulum.html")


@panel.route("/giris", methods=["GET", "POST"])
def giris():
    sonra = request.args.get("sonra")
    if request.method == "GET":
        if "yonetici_id" in session:
            return redirect(_site_ici(sonra, url_for("panel.ana")))
        if aktif_katilimci():
            return redirect(_site_ici(sonra, url_for("panel.vitrin")))
        return render_template("giris.html", hata=None)
    f = request.form
    kimlik = (f.get("kimlik") or f.get("kullanici_adi") or f.get("telefon") or "").strip()
    sifre = f.get("sifre", "")
    anahtar = request.remote_addr or "?"
    try:
        _kilit_kontrol(anahtar)
        y = db.yonetici_dogrula(kimlik, sifre, dbp())
        k = None if y else db.hesap_dogrula(kimlik, sifre, dbp())
        if not (y or k):
            _hatali_giris(anahtar)
            raise ValueError("Bilgiler hatalı. Telefon numaranı ya da kullanıcı adını ve şifreni kontrol et.")
        _giris_hatalari.pop(anahtar, None)
        if y:
            _oturum_ac(y)
            return redirect(_site_ici(sonra, url_for("panel.ana")))
        session.clear()
        _katilimci_oturumu(k["Kullanici_ID"])
        flash(f"Hoş geldin, {k['Ad']}!", "tamam")
        return redirect(_site_ici(sonra, url_for("panel.vitrin")))
    except ValueError as e:
        return render_template("giris.html", hata=str(e), kimlik=kimlik)


@panel.route("/sifremi-unuttum", methods=["GET", "POST"])
def sifremi_unuttum():
    f, hata = request.form, None
    if request.method == "POST":
        anahtar = request.remote_addr or "?"
        try:
            _kilit_kontrol(anahtar)
            if f.get("yeni") != f.get("yeni2"):
                raise ValueError("Yeni şifreler aynı değil.")
            sonuc = db.kodla_sifre_yenile(f.get("kimlik", ""), f.get("kod", ""), f.get("yeni", ""), dbp())
            if not sonuc:
                _hatali_giris(anahtar)
                raise ValueError("Bilgiler ya da kod hatalı. Kod bir kez kullanılır; süresi dolmuş da olabilir.")
            _giris_hatalari.pop(anahtar, None)
            if sonuc[0] == "katilimci":
                return _sifre_yenilendi(sonuc[1])
            session.clear()
            flash("Şifren değişti. Yeni şifrenle giriş yap, sonra Ayarlar'dan yeni bir kurtarma kodu al.", "tamam")
            return redirect(url_for("panel.giris"))
        except ValueError as e:
            hata = str(e)
    adim = "kod" if request.method == "POST" else request.args.get("adim", "")
    return render_template("sifremi_unuttum.html", hata=hata, kimlik=f.get("kimlik", ""), adim=adim, talep_no=None)


def _kurtarma_sayfasi(kid: int, baslik: str, devam: str) -> Response:
    return _saklanmaz(render_template("kurtarma_kodu.html", baslik=baslik, devam=devam, kod=db.kurtarma_kodu_olustur(kid, dbp())))


def _sifre_yenilendi(kid: int) -> Response:
    session.clear()
    _katilimci_oturumu(kid)
    return _kurtarma_sayfasi(kid, "Şifren değişti", url_for("panel.hesabim"))


@panel.route("/sifremi-unuttum/yardim", methods=["POST"])
def sifre_yardimi():
    telefon, hata, no = request.form.get("kimlik", ""), None, None
    try:
        _siklik_siniri("talep", 10, 60, "Kısa sürede çok fazla talep gönderildi.")
        no = db.sifre_talebi_ekle(telefon, dbp())
    except ValueError as e:
        hata = str(e)
    return render_template("sifremi_unuttum.html", hata=hata, kimlik=telefon, adim="yardim", talep_no=no)


@panel.route("/sifre-yenile/<token>", methods=["GET", "POST"])
def sifre_yenile(token: str):
    kisi, hata = db.sifre_baglantisi_kisisi(token, dbp()), None
    if request.method == "POST" and kisi:
        try:
            if request.form.get("yeni") != request.form.get("yeni2"):
                raise ValueError("Yeni şifreler aynı değil.")
            kid = db.baglantiyla_sifre_yenile(token, request.form.get("yeni", ""), dbp())
            if kid:
                return _sifre_yenilendi(kid)
            kisi = None
        except ValueError as e:
            hata = str(e)
    cevap = _saklanmaz(render_template("sifre_yenile.html", kisi=kisi, hata=hata))
    cevap.headers["Referrer-Policy"] = "no-referrer"
    return cevap


@panel.route("/sifre-talepleri")
@giris_gerekli
def sifre_talepleri():
    return render_template("sifre_talepleri.html", talepler=db.sifre_talepleri(dbp()))


@panel.route("/sifre-talepleri/<int:kid>/sil", methods=["POST"])
@giris_gerekli
def sifre_talebi_sil(kid: int):
    db.sifre_talebi_sil(kid, dbp())
    flash("Talep silindi. Kişinin şifresi değişmedi.", "tamam")
    return redirect(url_for("panel.sifre_talepleri"))


@panel.route("/cikis", methods=["POST"])
def cikis():
    session.clear()
    flash("Oturum kapatıldı.", "tamam")
    return redirect(url_for("panel.giris"))


@panel.route("/")
def ana():
    if "yonetici_id" not in session:
        return redirect(url_for("panel.vitrin" if aktif_katilimci() else "panel.giris"))
    ozet = gunun_ozeti()
    aktif = db.aktif_etkinlik(db_yolu=dbp())
    aktif_ozet = etkinlik_ozeti(aktif) if aktif else None
    aktif_doluluk = etkinlik_dolulugu(aktif) if aktif else None
    bugun = date.today()
    yaklasan = [e for e in db.etkinlikleri_listele((bugun + timedelta(days=1)).isoformat(),
                                                   (bugun + timedelta(days=30)).isoformat(), dbp())][:6]
    siradaki = next(iter(db.vitrin_etkinlikleri(db_yolu=dbp())), None)
    gelecek_kisi = sum(e["Kayitli"] for e in db.bitmemis_etkinlikler(db_yolu=dbp()))
    return render_template("ana.html", o=ozet, son=ozet["hareketler"][:12], aktif=aktif, aktif_ozet=aktif_ozet,
                           aktif_doluluk=aktif_doluluk, bugunku=ozet["etkinlikler"], yaklasan=yaklasan,
                           siradaki=siradaki, siradaki_kapi=kapi_kamera.kapi_saati(siradaki) if siradaki else None,
                           gelecek_kisi=gelecek_kisi, kurtarma_var=db.sifre_kodu_var_mi("yonetici", session["yonetici_id"], dbp()))


@panel.route("/kisiler", methods=["GET", "POST"])
@giris_gerekli
def kisiler():
    if request.method == "POST":
        f = request.form
        try:
            kid = db.kullanici_ekle(f.get("ad", ""), f.get("soyad", ""), f.get("rol", ""), dbp())
            flash(f"{f['ad'].strip()} {f['soyad'].strip()} eklendi (No {kid}). "
                  "Şimdi “Yüz kaydı” ile yüzünü kaydedin.", "tamam")
        except ValueError as e:
            flash(str(e), "hata")
        return redirect(url_for("panel.kisiler"))
    ara = request.args.get("ara", "").strip().casefold()
    liste = db.kullanicilari_listele(dbp())
    if ara:
        liste = [k for k in liste if ara in f"{k['Ad']} {k['Soyad']}".casefold()]
    return render_template("kisiler.html", kisiler=liste, ara=request.args.get("ara", ""),
                           roller=config.FORM_ROLLER)


@panel.route("/kisiler/<int:kid>/duzenle", methods=["GET", "POST"])
@giris_gerekli
def kisi_duzenle(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    if request.method == "POST":
        f = request.form
        try:
            if not f.get("ad", "").strip() or not f.get("soyad", "").strip():
                raise ValueError("Ad ve soyad boş olamaz.")
            db.kullanici_guncelle(kid, f["ad"], f["soyad"], f.get("rol"), db_yolu=dbp())
            flash("Bilgiler güncellendi.", "tamam")
            return redirect(url_for("panel.kisiler"))
        except ValueError as e:
            flash(str(e), "hata")
    durum = next((k for k in db.kullanicilari_listele(dbp()) if k["Kullanici_ID"] == kid), kisi)
    roller = config.FORM_ROLLER + ((kisi["Rol"],) if kisi["Rol"] not in config.FORM_ROLLER else ())
    return render_template("kisi_duzenle.html", kisi=kisi, durum=durum, roller=roller,
                           hareketler=db.yoklamalari_listele(kullanici_id=kid, limit=10, db_yolu=dbp()))


def _saklanmaz(govde: str) -> Response:
    cevap = Response(govde)
    cevap.headers["Cache-Control"] = "no-store"
    return cevap


@panel.route("/kisiler/<int:kid>/sifre-kodu", methods=["POST"])
@giris_gerekli
def kisi_sifre_kodu(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    try:
        kod, token = db.sifre_baglantisi_olustur(kid, dbp())
    except ValueError as e:
        flash(str(e), "hata")
        return redirect(url_for("panel.kisi_duzenle", kid=kid))
    qr = base64.b64encode(qr_png(ag_adresi(url_for("panel.sifre_yenile", token=token))["url"], 10)).decode()
    return _saklanmaz(render_template("sifre_onay.html", kisi=kisi, kod=kod, qr=qr, kod_dk=db.KATILIMCI_KOD_DK))


@panel.route("/kisiler/<int:kid>/sil", methods=["POST"])
@giris_gerekli
def kisi_sil(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    db.kullanici_sil(kid, dbp())
    flash(f"{kisi['Ad']} {kisi['Soyad']} ve tüm hareketleri silindi.", "tamam")
    return redirect(url_for("panel.kisiler"))


@panel.route("/kisiler/<int:kid>/yuz", methods=["POST"])
@giris_gerekli
def yuz_kaydi(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    if request.remote_addr not in ("127.0.0.1", "::1"):
        flash(f"Yüz kaydı kameranın bağlı olduğu bilgisayardan yapılmalı: kayit.bat --id {kid}", "hata")
        return redirect(url_for("panel.kisiler"))
    komut = [sys.executable, "-m", "src.kayit", "--id", str(kid)]
    ek = {"creationflags": subprocess.CREATE_NEW_CONSOLE} if os.name == "nt" else {}
    try:
        subprocess.Popen(komut, cwd=config.PROJE_KOKU, **ek)
        flash(f"{kisi['Ad']} {kisi['Soyad']} için kamera penceresi açıldı. BOŞLUK ile 5 örnek alın. "
              "Kamera başka programda (ör. yoklama) açıksa önce onu kapatın.", "tamam")
    except OSError as e:
        flash(f"Kayıt penceresi açılamadı: {e}", "hata")
    return redirect(url_for("panel.kisiler"))


@panel.route("/hareketler", methods=["GET", "POST"])
@giris_gerekli
def hareketler():
    if request.method == "POST":
        f = request.form
        try:
            zaman = datetime.strptime(f"{f.get('tarih')} {f.get('saat')}", "%Y-%m-%d %H:%M")
            kid = int(f.get("kisi", ""))
            if not db.kullanici_getir(kid, dbp()):
                raise ValueError("Kişi bulunamadı.")
            eid = int(f["etkinlik"]) if f.get("etkinlik") else db.OTOMATIK
            if eid is not db.OTOMATIK and not db.etkinlik_getir(eid, dbp()):
                raise ValueError("Etkinlik bulunamadı.")
            db.hareket_ekle(kid, zaman, f.get("tip"), bekleme_kontrol=False, db_yolu=dbp(), yontem="Elle", etkinlik_id=eid)
            flash("Hareket elle eklendi.", "tamam")
        except (ValueError, TypeError) as e:
            flash(f"Eklenemedi: {e}", "hata")
        return redirect(url_for("panel.hareketler"))

    bugun = date.today()
    bas = _tarih_al("baslangic", bugun)
    bit = _tarih_al("bitis", bugun)
    kisi = request.args.get("kisi", type=int)
    tip = request.args.get("tip") if request.args.get("tip") in config.TIPLER else None
    liste = db.yoklamalari_listele(baslangic=bas.isoformat(), bitis=bit.isoformat(),
                                   kullanici_id=kisi, tip=tip, limit=1000, db_yolu=dbp())
    return render_template("hareketler.html", liste=liste, bas=bas, bit=bit, kisi=kisi, tip=tip,
                           kisiler=db.kullanicilari_listele(dbp()), tipler=config.TIPLER,
                           etkinlikler=db.etkinlikleri_listele((bugun - timedelta(days=30)).isoformat(), None, dbp()), bugun=bugun, simdi_saat=datetime.now().strftime("%H:%M"))


@panel.route("/hareketler/<int:log_id>/sil", methods=["POST"])
@giris_gerekli
def hareket_sil(log_id: int):
    if db.yoklama_sil(log_id, dbp()):
        flash("Hareket silindi.", "tamam")
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url)
                    else url_for("panel.hareketler"))


def _etkinlik_formu(f) -> dict:
    return {"ad": f.get("ad", ""), "tarih": f.get("tarih", ""), "baslangic": f.get("baslangic", ""),
            "bitis": f.get("bitis", ""), "yer": f.get("yer"), "katilimci_rol": f.get("katilimci_rol") or None,
            "tur": f.get("tur", "Konferans"), "kapasite": f.get("kapasite") or None,
            "bilet_turleri_metni": f.get("bilet_turleri") or "Normal",
            "sanatci": f.get("sanatci"), "aciklama": f.get("aciklama")}


@panel.route("/etkinlikler", methods=["GET", "POST"])
@giris_gerekli
def etkinlikler():
    if request.method == "POST":
        try:
            f = request.form
            tekrar = int(f.get("tekrar") or 1)
            eid = db.etkinlik_ekle(**_etkinlik_formu(f), db_yolu=dbp(), kayit_acik=bool(f.get("kayit_acik")),
                                   tekrar=tekrar)
            flash(("Etkinlik eklendi" if tekrar == 1 else f"{tekrar} haftalık oturum eklendi") +
                  ". Etkinlik sürerken kamera girişleri otomatik olarak buraya yazılır.", "tamam")
            return redirect(url_for("panel.etkinlik", eid=eid))
        except ValueError as e:
            flash(str(e), "hata")
        return redirect(url_for("panel.etkinlikler"))
    bugun = date.today()
    bas = _tarih_al("baslangic", bugun - timedelta(days=7))
    ileri = db.etkinlikleri_listele(bugun.isoformat(), None, dbp())
    son = max([bugun + timedelta(days=30)] + [date.fromisoformat(e["Tarih"]) for e in ileri[-1:]])
    bit = _tarih_al("bitis", son)
    liste = db.etkinlikleri_listele(bas.isoformat(), bit.isoformat(), dbp())
    aktif = db.aktif_etkinlik(db_yolu=dbp())
    return render_template("etkinlikler.html", liste=liste, bas=bas, bit=bit, bugun=bugun,
                           aktif_id=aktif["Etkinlik_ID"] if aktif else None, roller=config.FORM_ROLLER,
                           turler=config.ETKINLIK_TURLERI,
                           erken=config.ETKINLIK_ERKEN_GIRIS_DK)


@panel.route("/etkinlikler/<int:eid>", methods=["GET", "POST"])
@giris_gerekli
def etkinlik(eid: int):
    e = db.etkinlik_getir(eid, dbp()) or abort(404)
    if request.method == "POST":
        try:
            db.etkinlik_guncelle(eid, **_etkinlik_formu(request.form), db_yolu=dbp())
            flash("Etkinlik güncellendi.", "tamam")
        except ValueError as hata:
            flash(str(hata), "hata")
        return redirect(url_for("panel.etkinlik", eid=eid))
    aktif = db.aktif_etkinlik(db_yolu=dbp())
    seri = db.etkinlik_serisi(e["Kayit_Kodu"], dbp()) if e["Kayit_Kodu"] else [e]
    katilimci_listesi = db.katilimcilar(eid, dbp())
    listedekiler = {k["Kullanici_ID"] for k in katilimci_listesi}
    biletler = {k["Kullanici_ID"]: k["Bilet_Turu"] for k in katilimci_listesi}
    eklenebilir = [k for k in db.kullanicilari_listele(dbp()) if k["Kullanici_ID"] not in listedekiler]
    yogunluk = katilim.giris_yogunlugu(e, db.yoklamalari_listele(etkinlik_id=eid, db_yolu=dbp()), datetime.now())
    turler = config.ETKINLIK_TURLERI + ((e["Tur"],) if e["Tur"] not in config.ETKINLIK_TURLERI else ())
    return render_template("etkinlik.html", e=e, k=etkinlik_ozeti(e), roller=config.FORM_ROLLER,
                           turler=turler, aktif=bool(aktif and aktif["Etkinlik_ID"] == eid),
                           doluluk=etkinlik_dolulugu(e), liste=db.liste_modu(e), seri=seri,
                           baglanti=kayit_baglantisi(e["Kayit_Kodu"]) if e["Kayit_Kodu"] else None,
                           eklenebilir=eklenebilir, biletler=biletler, bilet_turleri=db.bilet_turleri(e),
                           bekleyenler=db.bekleme_listesi(e["Kayit_Kodu"], dbp()), yogunluk=yogunluk, redler=db.giris_redleri(eid, db_yolu=dbp())[:8])


@panel.route("/etkinlikler/<int:eid>/kayit", methods=["POST"])
@giris_gerekli
def etkinlik_kayit(eid: int):
    acik = request.form.get("acik") == "1"
    db.etkinlik_kayit_ayarla(eid, acik, dbp())
    flash("Online kayıt açıldı. Bağlantıyı ya da QR'ı katılımcılarla paylaşın." if acik
          else "Online kayıt kapatıldı.", "tamam")
    return redirect(url_for("panel.etkinlik", eid=eid))


@panel.route("/etkinlikler/<int:eid>/kayit-qr.png")
@giris_gerekli
def kayit_qr(eid: int):
    e = db.etkinlik_getir(eid, dbp()) or abort(404)
    if not e["Kayit_Kodu"]:
        abort(404)
    return Response(qr_png(kayit_baglantisi(e["Kayit_Kodu"])["url"], 10), mimetype="image/png")


@panel.route("/etkinlikler/<int:eid>/katilimci", methods=["POST"])
@giris_gerekli
def katilimci_ekle(eid: int):
    db.etkinlik_getir(eid, dbp()) or abort(404)
    try:
        kid = int(request.form.get("kisi", ""))
        if db.katilimci_ekle(eid, kid, "Panel", dbp(), bilet_turu=request.form.get("bilet_turu")):
            flash("Kişi katılımcı listesine eklendi.", "tamam")
    except ValueError:
        flash("Kişi eklenemedi.", "hata")
    return redirect(url_for("panel.etkinlik", eid=eid))


@panel.route("/etkinlikler/<int:eid>/katilimci/<int:kid>/bilet", methods=["POST"])
@giris_gerekli
def katilimci_bilet(eid: int, kid: int):
    try:
        db.katilimci_bilet_degistir(eid, kid, request.form.get("bilet_turu", ""), dbp())
        flash("Bilet türü güncellendi.", "tamam")
    except ValueError as e:
        flash(str(e), "hata")
    return redirect(url_for("panel.etkinlik", eid=eid))


@panel.route("/etkinlikler/<int:eid>/katilimci/<int:kid>/sil", methods=["POST"])
@giris_gerekli
def katilimci_cikar(eid: int, kid: int):
    e = db.etkinlik_getir(eid, dbp()) or abort(404)
    once = db.bekleme_listesi(e["Kayit_Kodu"], dbp())
    db.katilimci_sil(eid, kid, dbp())
    kalan = {b["Kullanici_ID"] for b in db.bekleme_listesi(e["Kayit_Kodu"], dbp())}
    yerlesen = ", ".join(f"{b['Ad']} {b['Soyad']}" for b in once if b["Kullanici_ID"] not in kalan)
    flash("Kişi katılımcı listesinden çıkarıldı." + (f" Yeri bekleme listesinden {yerlesen} adlı kişiye verildi." if yerlesen else ""), "tamam")
    return redirect(url_for("panel.etkinlik", eid=eid))


KAYIT_SINIR_DK, KAYIT_SINIR_TARAYICI, KAYIT_SINIR_AG = 10, 20, 150
_kayit_sayaci: dict[str, list] = {}


def _siklik_siniri(is_adi: str, tarayici: int, ag: int, mesaj: str) -> None:
    simdi = datetime.now()
    sinir = simdi - timedelta(minutes=KAYIT_SINIR_DK)
    for anahtar in [a for a, z in _kayit_sayaci.items() if z[-1] <= sinir]:
        del _kayit_sayaci[anahtar]
    anahtarlar = ((f"{is_adi}:tarayici:{session.get('csrf')}", tarayici), (f"{is_adi}:ag:{request.remote_addr}", ag))
    for anahtar, en_cok in anahtarlar:
        if len([z for z in _kayit_sayaci.get(anahtar, []) if z > sinir]) >= en_cok:
            raise ValueError(f"{mesaj} {KAYIT_SINIR_DK} dakika sonra tekrar deneyin.")
    for anahtar, _ in anahtarlar:
        _kayit_sayaci[anahtar] = [z for z in _kayit_sayaci.get(anahtar, []) if z > sinir] + [simdi]


def _kayit_siniri() -> None:
    _siklik_siniri("kayit", KAYIT_SINIR_TARAYICI, KAYIT_SINIR_AG, "Kısa sürede çok fazla kayıt yapıldı.")


@panel.route("/kayit/<kod>", methods=["GET", "POST"])
def online_kayit(kod: str):
    seri = db.acik_seri(kod, dbp())
    if not db.etkinlik_serisi(kod, dbp()):
        abort(404)
    hata = None
    k = aktif_katilimci()
    if k and request.method == "POST" and request.form.get("hizli"):
        try:
            db.hesapla_kayit(kod, k["Kullanici_ID"], request.form.get("bilet_turu"), dbp())
            flash("Kaydın tamam! Biletin aşağıda.", "tamam")
            return redirect(url_for("panel.hesabim"))
        except ValueError as e:
            hata = str(e)
    elif request.method == "POST":
        f = request.form
        if f.get("web_sitesi"):
            abort(400)
        if not f.get("aydinlatma"):
            hata = "Devam etmek için aydınlatma metnini onaylayın."
        else:
            try:
                form_no = f.get("form_no", "")[:64] or None
                if not db.form_sahibi(kod, form_no, f.get("ad"), f.get("soyad"), dbp()):
                    _kayit_siniri()
                kid, qr = db.online_kayit(kod, f.get("ad", ""), f.get("soyad", ""), dbp(),
                                          bilet_turu=f.get("bilet_turu"), form_no=form_no)
                kisi = db.kullanici_getir(kid, dbp())
                seri = db.acik_seri(kod, dbp())
                resim = base64.b64encode(qr_png(config.QR_ONEK + qr, 10)).decode()
                return render_template("kayit_tamam.html", kisi=kisi, seri=seri, qr_resmi=resim,
                                       yuz_istiyor=bool(f.get("yuz")), kod=db.baglanti_kodu_getir(kid, dbp()))
            except ValueError as e:
                hata = str(e)
    zaten = bool(k and seri and any(x["Kullanici_ID"] == k["Kullanici_ID"] for x in db.katilimcilar(seri[0]["Etkinlik_ID"], dbp())))
    return render_template("kayit_formu.html", seri=seri, kod=kod, hata=hata, katilimci=k, zaten=zaten,
                           form_no=request.form.get("form_no") or secrets.token_urlsafe(16),
                           bilet_turleri=db.bilet_turleri(seri[0]) if seri else ["Normal"],
                           acik=bool(seri and seri[0]["Kayit_Acik"]),
                           sira=db.bekleme_sirasi(kod, k["Kullanici_ID"], dbp()) if k else None, dolu=db.seri_dolu(seri))


@panel.route("/kayit/<kod>/bekle", methods=["POST"])
def beklemeye_gir(kod: str):
    k = aktif_katilimci()
    if not k:
        return redirect(url_for("panel.giris", sonra=url_for("panel.online_kayit", kod=kod)))
    try:
        sira = db.beklemeye_ekle(kod, k["Kullanici_ID"], request.form.get("bilet_turu"), dbp())
        flash(f"Bekleme listesindesin, sıran: {sira}. Yer açılırsa biletin burada kendiliğinden görünür.", "tamam")
        return redirect(url_for("panel.hesabim"))
    except ValueError as e:
        flash(str(e), "hata")
        return redirect(url_for("panel.online_kayit", kod=kod))


@panel.route("/kayit/<kod>/bekleme-cik", methods=["POST"])
def beklemeden_cik(kod: str):
    k = aktif_katilimci()
    if k and db.beklemeden_cik(kod, k["Kullanici_ID"], dbp()):
        flash("Bekleme listesinden çıktın.", "tamam")
    return redirect(url_for("panel.hesabim"))


def _sayfa_sahibi(kod: str) -> dict:
    return db.baglanti_ile_kullanici(kod, dbp()) or abort(404)


@panel.route("/yuz/<kod>")
def yuz_tanit(kod: str):
    kisi = _sayfa_sahibi(kod)
    durum = next((k for k in db.kullanicilari_listele(dbp()) if k["Kullanici_ID"] == kisi["Kullanici_ID"]), kisi)
    return render_template("yuz_tanit.html", kisi=kisi, kayitli=bool(durum.get("Yuz_Kayitli")), kod=kod,
                           foto_sayisi=config.ON_KAYIT_FOTO_SAYISI)


@panel.route("/yuz/<kod>", methods=["POST"])
def yuz_tanit_gonder(kod: str):
    from src import yuz_on_kayit
    kisi = _sayfa_sahibi(kod)
    if request.form.get("riza") != "1":
        return jsonify(tamam=False, mesaj="Devam etmek için açık rıza kutusunu işaretleyin."), 400
    fotograflar = [f.read() for f in request.files.getlist("foto")]
    try:
        vektor, durumlar = yuz_on_kayit.on_kayit_vektoru(fotograflar)
    except yuz_on_kayit.OnKayitHatasi as e:
        return jsonify(tamam=False, mesaj=e.mesaj, durumlar=e.durumlar), 422
    db.yuz_vektoru_kaydet(kisi["Kullanici_ID"], vektor, dbp())
    return jsonify(tamam=True, durumlar=durumlar,
                   mesaj=f"Teşekkürler {kisi['Ad']}! Yüzünüz tanıtıldı; kapıda hızlı geçiş şeridinden kameraya bakarak girebilirsiniz.")


@panel.route("/yuz/<kod>/sil", methods=["POST"])
def yuz_verimi_sil(kod: str):
    kisi = _sayfa_sahibi(kod)
    db.yuz_vektoru_sil(kisi["Kullanici_ID"], dbp())
    flash("Yüz veriniz silindi. Girişte QR kodunuzu kullanabilirsiniz.", "tamam")
    return redirect(url_for("panel.yuz_tanit", kod=kod))


AFIS_MAX_PIKSEL = 1600
_AFIS_ADI = re.compile(r"^[A-Za-z0-9_-]+\.jpg$")


def afis_klasoru() -> Path:
    return Path(dbp() or config.DB_YOLU).parent / "afisler"


def afis_kaydet(etkinlik_id: int, veri: bytes) -> str:
    from io import BytesIO
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 60_000_000
    try:
        with Image.open(BytesIO(veri)) as resim:
            resim.verify()
        with Image.open(BytesIO(veri)) as resim:
            resim = ImageOps.exif_transpose(resim).convert("RGB")
            resim.thumbnail((AFIS_MAX_PIKSEL, AFIS_MAX_PIKSEL))
            cikti = BytesIO()
            resim.save(cikti, "JPEG", quality=85, optimize=True, progressive=True)
    except Exception:
        raise ValueError("Afiş okunamadı. JPG, PNG ya da WEBP bir görsel seçin.") from None
    klasor = afis_klasoru()
    klasor.mkdir(parents=True, exist_ok=True)
    ad = f"{etkinlik_id}-{secrets.token_hex(4)}.jpg"
    (klasor / ad).write_bytes(cikti.getvalue())
    return ad


def _afis_dosyalarini_sil(adlar) -> None:
    for ad in adlar:
        if _AFIS_ADI.match(ad or ""):
            (afis_klasoru() / ad).unlink(missing_ok=True)


@panel.route("/etkinlikler/<int:eid>/afis", methods=["POST"])
@giris_gerekli
def etkinlik_afis(eid: int):
    db.etkinlik_getir(eid, dbp()) or abort(404)
    try:
        if request.form.get("kaldir"):
            _afis_dosyalarini_sil(db.etkinlik_afis_ayarla(eid, None, dbp()))
            flash("Afiş kaldırıldı.", "tamam")
        else:
            dosya = request.files.get("afis")
            if not dosya or not dosya.filename:
                raise ValueError("Bir görsel seçin.")
            ad = afis_kaydet(eid, dosya.read())
            _afis_dosyalarini_sil(db.etkinlik_afis_ayarla(eid, ad, dbp()))
            flash("Afiş yüklendi; vitrinde ve kapı ekranında görünür.", "tamam")
    except ValueError as e:
        flash(str(e), "hata")
    return redirect(url_for("panel.etkinlik", eid=eid))


@panel.route("/afis/<ad>")
def afis(ad: str):
    if not _AFIS_ADI.match(ad):
        abort(404)
    cevap = send_from_directory(afis_klasoru(), ad, max_age=86400)
    return cevap


VITRIN_SEKMELERI = {"tumu": ("Tümü", None), "hafta": ("Bu hafta", 7), "ay": ("Bu ay", 31)}


def yer_durumu(e: dict) -> dict:
    if not e.get("Kapasite"):
        return {"kalan": None, "oran": None, "metin": "Kontenjan sınırsız", "az": False, "dolu": False}
    kalan = max(e["Kapasite"] - e["Kayitli"], 0)
    oran = min(100, round(100 * e["Kayitli"] / e["Kapasite"]))
    az = 0 < kalan <= max(5, e["Kapasite"] // 10)
    metin = "Kontenjan doldu" if kalan == 0 else (f"Son {kalan} yer" if az else f"{kalan} yer var")
    return {"kalan": kalan, "oran": oran, "metin": metin, "az": az, "dolu": kalan == 0}


def _kucuk(metin: str | None) -> str:
    return (metin or "").replace("İ", "i").replace("I", "ı").lower()


@panel.route("/vitrin")
@oturum_gerekli
def vitrin():
    sekme = request.args.get("zaman", "tumu")
    sekme = sekme if sekme in VITRIN_SEKMELERI else "tumu"
    tur = request.args.get("tur") or None
    tur = tur if tur in config.ETKINLIK_TURLERI else None
    q = (request.args.get("q") or "").strip()[:60]
    hepsi = db.vitrin_etkinlikleri(db_yolu=dbp())
    liste = db.vitrin_etkinlikleri(gun=VITRIN_SEKMELERI[sekme][1], tur=tur, db_yolu=dbp())
    if q:
        aranan = _kucuk(q)
        liste = [e for e in liste if aranan in _kucuk(" ".join(x for x in (e["Ad"], e.get("Sanatci"), e.get("Yer"), e["Tur"]) if x))]
    for e in liste + hepsi:
        e["yer"] = yer_durumu(e)
    filtreli = bool(q or tur or sekme != "tumu")
    one_cikan = None if filtreli else next((e for e in liste if e.get("Afis")), liste[0] if liste else None)
    raylar = {}
    if not filtreli:
        raylar["hafta"] = [e for e in db.vitrin_etkinlikleri(gun=7, db_yolu=dbp())]
        for e in raylar["hafta"]:
            e["yer"] = yer_durumu(e)
        raylar["populer"] = sorted((e for e in hepsi if e.get("Kayitli")), key=lambda e: -e["Kayitli"])[:5]
        raylar["yeni"] = sorted(hepsi, key=lambda e: -e["Etkinlik_ID"])[:10] if len(hepsi) > 8 else []
    return render_template("vitrin.html", liste=liste, one_cikan=one_cikan, sekme=sekme, sekmeler=VITRIN_SEKMELERI,
                           tur=tur, q=q, filtreli=filtreli, raylar=raylar, toplam=len(hepsi),
                           turler=[t for t in config.ETKINLIK_TURLERI if any(e["Tur"] == t for e in hepsi)],
                           aktif=db.aktif_etkinlik(db_yolu=dbp()))


@panel.route("/vitrin/<int:eid>")
@oturum_gerekli
def vitrin_detay(eid: int):
    e = db.etkinlik_getir(eid, dbp()) or abort(404)
    seri = db.etkinlik_serisi(e["Kayit_Kodu"], dbp()) if e["Kayit_Kodu"] else [e]
    an = datetime.now().strftime("%Y-%m-%d %H:%M")
    kalan_oturumlar = [o for o in seri if o["Bitis_Ani"] > an]
    sonraki = kalan_oturumlar[0] if kalan_oturumlar else e
    bitti = not kalan_oturumlar
    kapi = (datetime.strptime(sonraki["Baslangic"], "%H:%M") - timedelta(minutes=config.ETKINLIK_ERKEN_GIRIS_DK)).strftime("%H:%M")
    k = aktif_katilimci()
    zaten = bool(k and any(x["Kullanici_ID"] == k["Kullanici_ID"] for x in db.katilimcilar(sonraki["Etkinlik_ID"], dbp())))
    return render_template("vitrin_detay.html", e=sonraki, zaten=zaten, katilimci=k, kod=sonraki["Kayit_Kodu"],
                           dolu=db.seri_dolu(kalan_oturumlar), sira=db.bekleme_sirasi(sonraki["Kayit_Kodu"], k["Kullanici_ID"], dbp()) if k else None, seri=seri, kalan_oturumlar=kalan_oturumlar, bitti=bitti,
                           yer=yer_durumu(sonraki), bilet_turleri=db.bilet_turleri(sonraki), kapi=kapi,
                           kayit_acik=bool(sonraki["Kayit_Acik"] and sonraki["Kayit_Kodu"] and not bitti),
                           baslangic_iso=f"{sonraki['Tarih']}T{sonraki['Baslangic']}:00")


@panel.route("/bilet/<kod>")
def biletim(kod: str):
    kisi = _sayfa_sahibi(kod)
    if aktif_katilimci() and aktif_katilimci()["Kullanici_ID"] == kisi["Kullanici_ID"]:
        return redirect(url_for("panel.hesabim"))
    return render_template("biletim.html", yeni_yerler=db.yeni_yerlesenler(kisi["Kullanici_ID"], dbp()), **bilet_sayfasi(kisi["Kullanici_ID"]))


@panel.route("/bilet/<kod>/iptal", methods=["POST"])
def bilet_iptal(kod: str):
    kid = _sayfa_sahibi(kod)["Kullanici_ID"]
    try:
        e = db.etkinlik_getir(request.form.get("etkinlik", 0, type=int), dbp())
        if not e:
            raise ValueError("Etkinlik bulunamadı.")
        db.bilet_iptal(e["Etkinlik_ID"], kid, dbp())
        flash(f"{e['Ad']} biletin iptal edildi. Haber verdiğin için teşekkürler.", "tamam")
    except ValueError as hata:
        flash(str(hata), "hata")
    return redirect(url_for("panel.biletim", kod=kod))


@panel.route("/bilet/<kod>/durum")
def bilet_durumu(kod: str):
    kid = _sayfa_sahibi(kod)["Kullanici_ID"]
    dun = (date.today() - timedelta(days=1)).isoformat()
    girisler = {h["Etkinlik_ID"]: h["Saat"] for h in db.yoklamalari_listele(baslangic=dun, kullanici_id=kid, tip="Giriş", db_yolu=dbp())
                if h["Etkinlik_ID"]}
    return jsonify(girisler=girisler, surum=_bilet_surumu(kid))


def _bilet_surumu(kid: int) -> str:
    return "|".join([",".join(str(b["Etkinlik_ID"]) for b in db.kisinin_biletleri(kid, dbp())),
                     ",".join(f"{b['Etkinlik_ID']}:{b['Sira']}" for b in db.kisinin_beklemeleri(kid, dbp()))])


def bilet_sayfasi(kid: int) -> dict:
    durum = next(k for k in db.kullanicilari_listele(dbp()) if k["Kullanici_ID"] == kid)
    simdi = datetime.now()
    sinir = simdi.strftime("%Y-%m-%d %H:%M")
    yaklasan, gecmis, seriler = [], [], {}
    for b in db.kisinin_biletleri(kid, dbp()):
        (gecmis if b["Bitis_Ani"] < sinir else yaklasan).append(b)
        b["kapi"] = (datetime.strptime(b["Baslangic"], "%H:%M") - timedelta(minutes=config.ETKINLIK_ERKEN_GIRIS_DK)).strftime("%H:%M")
        b["simdi_acik"] = kapi_kamera.etkinlik_zamani(b, simdi) == "acik"
        if f"{b['Tarih']} {b['Baslangic']}" > sinir and not b["Geldi"]:
            ilk = seriler.setdefault(b["Kayit_Kodu"] or b["Etkinlik_ID"], b)
            ilk["birakilacak"] = ilk.get("birakilacak", 0) + 1
    resim = base64.b64encode(qr_png(config.QR_ONEK + db.qr_kodu_getir(kid, db_yolu=dbp()), 10)).decode()
    return {"kisi": durum, "kod": db.baglanti_kodu_getir(kid, dbp()), "qr_resmi": resim, "yaklasan": yaklasan, "gecmis": gecmis[::-1],
            "beklemeler": db.kisinin_beklemeleri(kid, dbp()), "surum": _bilet_surumu(kid),
            "yuz_kayitli": bool(durum.get("Yuz_Kayitli")), "hesap_var": bool(durum.get("Hesap_Var"))}


GIRIS_HATA_SINIRI, GIRIS_KILIT_DK = 5, 5
_giris_hatalari: dict[str, list] = {}


def _kilit_kontrol(anahtar: str) -> None:
    kayit = _giris_hatalari.get(anahtar)
    if kayit and kayit[1] and kayit[1] > datetime.now():
        kalan = int((kayit[1] - datetime.now()).total_seconds() // 60) + 1
        raise ValueError(f"Çok fazla hatalı deneme. {kalan} dakika sonra tekrar deneyin.")


def _hatali_giris(anahtar: str) -> None:
    kayit = _giris_hatalari.setdefault(anahtar, [0, None])
    kayit[0] += 1
    if kayit[0] >= GIRIS_HATA_SINIRI:
        _giris_hatalari[anahtar] = [0, datetime.now() + timedelta(minutes=GIRIS_KILIT_DK)]


def aktif_katilimci() -> dict | None:
    kid = session.get("katilimci_id")
    if not kid:
        return None
    k = db.kullanici_getir(kid, dbp())
    if not k or not k["Hesap_Var"]:
        session.pop("katilimci_id", None)
        return None
    return k


def katilimci_gerekli(f):
    @wraps(f)
    def sarmal(*a, **kw):
        if not aktif_katilimci():
            return redirect(url_for("panel.giris", sonra=request.path))
        return f(*a, **kw)
    return sarmal


def _katilimci_oturumu(kid: int) -> None:
    session["katilimci_id"] = kid
    session.permanent = True


def _site_ici(adres: str | None, varsayilan: str) -> str:
    return adres if adres and adres.startswith("/") and not adres.startswith("//") else varsayilan


@panel.route("/hesap/giris", methods=["GET", "POST"])
def hesap_giris():
    if request.method == "POST":
        return giris()
    return redirect(url_for("panel.giris", sonra=request.args.get("sonra")))


@panel.route("/hesap/kayit", methods=["GET", "POST"])
def hesap_kayit():
    if aktif_katilimci():
        return redirect(url_for("panel.vitrin"))
    hata = None
    if request.method == "POST":
        f = request.form
        try:
            if f.get("web_sitesi"):
                abort(400)
            if f.get("sifre") != f.get("sifre2"):
                raise ValueError("Şifreler aynı değil.")
            if not f.get("aydinlatma"):
                raise ValueError("Devam etmek için aydınlatma metnini onaylayın.")
            kid = db.hesap_olustur(f.get("ad", ""), f.get("soyad", ""), f.get("telefon", ""), f.get("sifre", ""), dbp())
            session.clear()
            _katilimci_oturumu(kid)
            return _kurtarma_sayfasi(kid, "Hesabın hazır", _site_ici(request.args.get("sonra"), url_for("panel.vitrin")))
        except ValueError as e:
            hata = str(e)
    return render_template("hesap_kayit.html", hata=hata)


@panel.route("/hesap/cikis", methods=["POST"])
def hesap_cikis():
    session.pop("katilimci_id", None)
    flash("Çıkış yaptın.", "tamam")
    return redirect(url_for("panel.giris"))


@panel.route("/hesap")
@katilimci_gerekli
def hesabim():
    k = aktif_katilimci()
    veri = bilet_sayfasi(k["Kullanici_ID"])
    sekme = request.args.get("bolum", "biletler")
    yeni = [] if sekme in ("yuz", "ayarlar") else db.yeni_yerlesenler(k["Kullanici_ID"], dbp())
    return render_template("hesabim.html", telefon=db.telefon_goster(k["Telefon"]), sekme=sekme, yeni_yerler=yeni,
                           kurtarma_var=db.kurtarma_var_mi(k["Kullanici_ID"], dbp()), **veri)


@panel.route("/hesap/<islem>", methods=["POST"])
@katilimci_gerekli
def hesap_islem(islem: str):
    k, f = aktif_katilimci(), request.form
    try:
        if islem == "profil":
            db.hesap_bilgi_guncelle(k["Kullanici_ID"], f.get("ad", ""), f.get("soyad", ""), dbp())
            flash("Bilgilerin güncellendi.", "tamam")
        elif islem == "sifre":
            if f.get("yeni") != f.get("yeni2"):
                raise ValueError("Yeni şifreler aynı değil.")
            db.hesap_sifre_degistir(k["Kullanici_ID"], f.get("eski", ""), f.get("yeni", ""), dbp())
            flash("Şifren değiştirildi.", "tamam")
        elif islem == "kurtarma":
            if not db.hesap_dogrula(k["Telefon"], f.get("sifre", ""), dbp()):
                raise ValueError("Şifre hatalı, kurtarma kodu oluşturulmadı.")
            return _kurtarma_sayfasi(k["Kullanici_ID"], "Yeni kodun hazır", url_for("panel.hesabim", bolum="ayarlar"))
        elif islem == "yuz-sil":
            db.yuz_vektoru_sil(k["Kullanici_ID"], dbp())
            flash("Yüz verin silindi. Girişte QR kodunu kullanabilirsin.", "tamam")
        elif islem == "sil":
            if not db.hesap_dogrula(k["Telefon"], f.get("sifre", ""), dbp()):
                raise ValueError("Hesabı silmek için şifreni doğru gir.")
            db.kullanici_sil(k["Kullanici_ID"], dbp())
            session.pop("katilimci_id", None)
            flash("Hesabın, biletlerin ve yüz verin silindi.", "tamam")
            return redirect(url_for("panel.giris"))
        else:
            abort(404)
    except ValueError as e:
        flash(str(e), "hata")
    return redirect(url_for("panel.hesabim", bolum="ayarlar" if islem != "yuz-sil" else "yuz"))


@panel.route("/bilet/<kod>/hesap", methods=["POST"])
def bilet_hesap(kod: str):
    kisi = _sayfa_sahibi(kod)
    f = request.form
    try:
        if f.get("sifre") != f.get("sifre2"):
            raise ValueError("Şifreler aynı değil.")
        db.hesap_bagla(kisi["Kullanici_ID"], f.get("telefon", ""), f.get("sifre", ""), dbp())
        _katilimci_oturumu(kisi["Kullanici_ID"])
        return _kurtarma_sayfasi(kisi["Kullanici_ID"], "Hesabın hazır", url_for("panel.hesabim"))
    except ValueError as e:
        flash(str(e), "hata")
        return redirect(url_for("panel.biletim", kod=kod))


@panel.route("/kapi")
@giris_gerekli
def kapi():
    alan = request.args.get("alan", "").strip()
    eid = request.args.get("etkinlik", type=int)
    if not eid:
        bugun = date.today().isoformat()
        liste = [e | {"zaman": kapi_kamera.etkinlik_zamani(e), "kapi": kapi_kamera.kapi_saati(e)}
                 for e in db.bitmemis_etkinlikler(db_yolu=dbp())]
        liste = sorted(liste, key=lambda e: e["zaman"] != "acik")
        return render_template("kapi_sec.html", liste=liste, bugun=bugun, alan=alan)
    e = db.etkinlik_getir(eid, dbp()) or abort(404)
    yon = request.args.get("yon", "giris")
    return render_template("kapi.html", son=db.son_log_id(dbp()), son_red=db.son_red_id(dbp()),
                           alan=alan, yon=yon if yon in kapi_kamera.YONLER else "giris", e=e, erken=bool(request.args.get("erken")))


@panel.route("/kapi/kare", methods=["POST"])
@giris_gerekli
def kapi_kare():
    dosya = request.files.get("kare")
    yon = request.form.get("yon", "giris")
    yon = yon if yon in kapi_kamera.YONLER else "giris"
    alan = request.form.get("alan", "").strip() or None
    eid = request.form.get("etkinlik", type=int)
    if eid and not db.etkinlik_getir(eid, dbp()):
        abort(404)
    kamera = current_app.extensions.setdefault("kapilar", {}).setdefault((eid, yon, alan), kapi_kamera.KapiKamerasi())
    sonuc = kamera.isle(dosya.read() if dosya else b"", yon, alan, dbp(), etkinlik_id=eid,
                        erken=request.form.get("erken") == "1")
    return jsonify(sonuc | {"son": db.son_log_id(dbp()), "son_red": db.son_red_id(dbp())})


@panel.route("/kapi/durum")
@giris_gerekli
def kapi_durum():
    onceki = request.args.get("son", type=int) or 0
    onceki_red = request.args.get("son_red", type=int) or 0
    alan = request.args.get("alan", "").strip() or None
    eid = request.args.get("etkinlik", type=int)
    aktif = db.etkinlik_getir(eid, dbp()) if eid else db.aktif_etkinlik(db_yolu=dbp())
    son, son_red = db.son_log_id(dbp()), db.son_red_id(dbp())
    olay = None
    redler = [r for r in db.giris_redleri(son_id=onceki_red, db_yolu=dbp())
             if (not alan or r["Alan"] == alan) and (not eid or r["Etkinlik_ID"] == eid)]
    if redler:
        r = redler[0]
        olay = {"ad": r["Ad"], "soyad": r["Soyad"], "tip": "Red", "sebep": r["Sebep"], "alan": r["Alan"], "saat": r["Saat"]}
    elif son > onceki:
        h = db.hareket_ayrintisi(son, dbp())
        if h and (not alan or h["Alan"] == alan) and (not eid or h["Etkinlik_ID"] == eid):
            olay = {"ad": h["Ad"], "soyad": h["Soyad"], "tip": h["Tip"], "yontem": h["Yontem"],
                    "kayitli": h["kayitli"], "saat": h["Saat"],
                    "etkinlik": h["etkinlik"]["Ad"] if h["etkinlik"] else None}
    cevap = {"son": son, "son_red": son_red, "olay": olay, "saat": datetime.now().strftime("%H:%M"), "etkinlik": None}
    if aktif:
        cevap["etkinlik"] = {"ad": aktif["Ad"], "tur": aktif["Tur"], "yer": aktif["Yer"], "sanatci": aktif.get("Sanatci"),
                             "afis": url_for("panel.afis", ad=aktif["Afis"]) if aktif.get("Afis") else None,
                             "baslangic": aktif["Baslangic"], "bitis": aktif["Bitis"],
                             "doluluk": etkinlik_dolulugu(aktif), "kayitli": aktif["Kayitli"], "gelen": aktif["Katilan"],
                             "tarih": aktif["Tarih"], "kapi": kapi_kamera.kapi_saati(aktif), "zaman": kapi_kamera.etkinlik_zamani(aktif)}
    else:
        s = next(iter(db.vitrin_etkinlikleri(db_yolu=dbp())), None)
        if s:
            cevap["siradaki"] = {"ad": s["Ad"], "tarih": s["Tarih"], "kapi": kapi_kamera.kapi_saati(s), "kayitli": s["Kayitli"]}
    return jsonify(cevap)


@panel.route("/etkinlikler/<int:eid>/sil", methods=["POST"])
@giris_gerekli
def etkinlik_sil(eid: int):
    e = db.etkinlik_getir(eid, dbp()) or abort(404)
    db.etkinlik_sil(eid, dbp())
    flash(f"“{e['Ad']}” silindi. Giriş/çıkış kayıtları korunur.", "tamam")
    return redirect(url_for("panel.etkinlikler"))


@panel.route("/katilim")
@giris_gerekli
def katilim_raporu():
    bugun = date.today()
    bas = _tarih_al("baslangic", bugun - timedelta(days=60))
    bit = _tarih_al("bitis", bugun)
    rol = request.args.get("rol") if request.args.get("rol") in config.ROLLER else None
    ad = request.args.get("ad", "").strip()
    etk = [e for e in db.etkinlikleri_listele(bas.isoformat(), bit.isoformat(), dbp())
           if (not ad or e["Ad"] == ad) and (e["Tarih"], e["Baslangic"]) <= (bugun.isoformat(), datetime.now().strftime("%H:%M"))]
    for e in etk:
        if db.liste_modu(e):
            e["Beklenen_Idler"] = {k["Kullanici_ID"] for k in db.katilimcilar(e["Etkinlik_ID"], dbp())}
    kisiler = [k for k in db.kullanicilari_listele(dbp()) if not rol or k["Rol"] == rol]
    hareketler = db.yoklamalari_listele(baslangic=bas.isoformat(), bitis=bit.isoformat(), tip="Giriş", db_yolu=dbp())
    satirlar = katilim.devamsizlik(etk, kisiler, hareketler)
    adlar = sorted({e["Ad"] for e in db.etkinlikleri_listele(db_yolu=dbp())})
    return render_template("katilim.html", satirlar=satirlar, etkinlik_sayisi=len(etk), bas=bas, bit=bit,
                           rol=rol, roller=config.FORM_ROLLER, ad=ad, adlar=adlar)


@panel.route("/kisiler/<int:kid>/qr.png")
@giris_gerekli
def qr_resmi(kid: int):
    import cv2
    db.kullanici_getir(kid, dbp()) or abort(404)
    kod = db.qr_kodu_getir(kid, db_yolu=dbp())
    resim = cv2.QRCodeEncoder.create().encode(config.QR_ONEK + kod)
    resim = cv2.resize(resim, None, fx=12, fy=12, interpolation=cv2.INTER_NEAREST)
    resim = cv2.copyMakeBorder(resim, 48, 48, 48, 48, cv2.BORDER_CONSTANT, value=255)
    ok, png = cv2.imencode(".png", resim)
    return Response(png.tobytes(), mimetype="image/png", headers={"Cache-Control": "no-store"})


@panel.route("/kisiler/<int:kid>/kart")
@giris_gerekli
def qr_karti(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    db.qr_kodu_getir(kid, db_yolu=dbp())
    return render_template("kart.html", kisi=kisi)


@panel.route("/kisiler/<int:kid>/qr-yenile", methods=["POST"])
@giris_gerekli
def qr_yenile(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    db.qr_kodu_yenile(kid, dbp())
    flash(f"{kisi['Ad']} {kisi['Soyad']} için yeni QR kodu üretildi; eski kart artık geçersiz.", "tamam")
    return redirect(url_for("panel.kisi_duzenle", kid=kid))


@panel.route("/kisiler/<int:kid>/riza")
@giris_gerekli
def riza_formu(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    return render_template("riza.html", kisi=kisi)


@panel.route("/kisiler/<int:kid>/yuz-sil", methods=["POST"])
@giris_gerekli
def yuz_sil(kid: int):
    kisi = db.kullanici_getir(kid, dbp()) or abort(404)
    if db.yuz_vektoru_sil(kid, dbp()):
        flash(f"{kisi['Ad']} {kisi['Soyad']} kişisinin yüz verisi silindi (rıza geri çekildi). "
              "Giriş için QR kartını kullanabilir.", "tamam")
    return redirect(url_for("panel.kisi_duzenle", kid=kid))


@panel.route("/ayarlar", methods=["GET", "POST"])
@giris_gerekli
def ayarlar():
    if request.method == "POST":
        f, islem = request.form, request.form.get("islem")
        try:
            if islem == "genel":
                tol = int(f.get("tolerans_dk", "0"))
                if not 0 <= tol <= 120:
                    raise ValueError("Tolerans 0–120 dakika olmalı.")
                ad = f.get("kurum_adi", "").strip() or config.VARSAYILAN_AYARLAR["kurum_adi"]
                iletisim = " ".join(f.get("iletisim", "").split())
                if len(iletisim) > 200:
                    raise ValueError("İletişim bilgisi en çok 200 karakter olabilir.")
                for k, v in (("kurum_adi", ad), ("tolerans_dk", str(tol)), ("iletisim", iletisim)):
                    db.ayar_kaydet(k, v, dbp())
                flash("Ayarlar kaydedildi.", "tamam")
            elif islem == "gizlilik":
                saat = int(f.get("yuz_saklama_saat", "24"))
                if not 0 <= saat <= 720:
                    raise ValueError("Saklama süresi 0–720 saat olmalı.")
                db.ayar_kaydet("yuz_saklama_saat", str(saat), dbp())
                silinen = db.suresi_dolan_yuzleri_sil(db_yolu=dbp())
                flash("Gizlilik ayarı kaydedildi." + (f" Süresi dolan {len(silinen)} kişinin yüz verisi silindi." if silinen else ""), "tamam")
            elif islem == "api_anahtari":
                yeni = secrets.token_urlsafe(32)
                db.ayar_kaydet("api_anahtari", yeni, dbp())
                return _saklanmaz(_ayar_sayfasi(yeni_anahtar=yeni))
            elif islem == "kurtarma":
                if not db.yonetici_dogrula(session["kullanici_adi"], f.get("sifre", ""), dbp()):
                    raise ValueError("Şifre hatalı, kurtarma kodu oluşturulmadı.")
                return _saklanmaz(_ayar_sayfasi(yeni_kod=db.sifre_kodu_olustur("yonetici", session["yonetici_id"], dbp())))
            elif islem == "sifre":
                if not db.yonetici_dogrula(session["kullanici_adi"], f.get("eski", ""), dbp()):
                    raise ValueError("Mevcut şifre hatalı.")
                if f.get("yeni") != f.get("yeni2"):
                    raise ValueError("Yeni şifreler aynı değil.")
                db.yonetici_sifre_degistir(session["yonetici_id"], f.get("yeni", ""), dbp())
                flash("Şifre değiştirildi.", "tamam")
            elif islem == "kullanici_adi":
                if not db.yonetici_dogrula(session["kullanici_adi"], f.get("sifre", ""), dbp()):
                    raise ValueError("Şifre hatalı.")
                session["kullanici_adi"] = db.yonetici_adi_degistir(session["yonetici_id"], f.get("yeni_ad", ""), dbp())
                flash(f"Kullanıcı adınız artık “{session['kullanici_adi']}”. Bir sonraki girişte bu adı kullanın.", "tamam")
            elif islem == "yonetici":
                db.yonetici_ekle(f.get("kullanici_adi", ""), f.get("sifre", ""), dbp())
                flash(f"Yönetici eklendi: {f['kullanici_adi'].strip()}", "tamam")
        except (ValueError, KeyError) as e:
            flash(str(e) if isinstance(e, ValueError) else "Eksik bilgi.", "hata")
        return redirect(url_for("panel.ayarlar"))
    return _ayar_sayfasi()


def _ayar_sayfasi(**ek) -> str:
    return render_template("ayarlar.html", ayar=db.ayarlar(dbp()), api_url=request.host_url + "api/v1",
                           kurtarma_var=db.sifre_kodu_var_mi("yonetici", session["yonetici_id"], dbp()), **ek)


@panel.app_errorhandler(404)
def bulunamadi(e):
    if request.path.startswith("/api/"):
        return {"hata": "Bulunamadı"}, 404
    return render_template("hata.html", kod=404, mesaj="Aradığınız sayfa bulunamadı."), 404


@panel.app_errorhandler(400)
def hatali_istek(e):
    if request.path.startswith("/api/"):
        return {"hata": getattr(e, "description", "Hatalı istek")}, 400
    return render_template("hata.html", kod=400, mesaj=getattr(e, "description", "Hatalı istek")), 400
