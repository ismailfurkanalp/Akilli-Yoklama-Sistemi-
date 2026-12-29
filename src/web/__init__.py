from __future__ import annotations

import secrets
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, abort, current_app, redirect, request, session, url_for

from src import config, database as db, mesai


def _gizli_anahtar() -> str:
    yol: Path = config.GIZLI_ANAHTAR_DOSYASI
    if yol.exists():
        anahtar = yol.read_text(encoding="utf-8").strip()
        if len(anahtar) >= 32:
            return anahtar
    yol.parent.mkdir(parents=True, exist_ok=True)
    anahtar = secrets.token_hex(32)
    yol.write_text(anahtar, encoding="utf-8")
    return anahtar


def dbp():
    return current_app.config.get("DB_YOLU")


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def create_app(db_yolu=None, test: bool = False) -> Flask:
    app = Flask(__name__)
    app.config.update(
        DB_YOLU=db_yolu,
        SECRET_KEY=secrets.token_hex(32) if test else _gizli_anahtar(),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        JSON_AS_ASCII=False,
        MAX_CONTENT_LENGTH=25 * 1024 * 1024,
        TESTING=test,
    )
    app.json.ensure_ascii = False
    db.veritabanini_olustur(db_yolu)
    app.config["SON_YUZ_TEMIZLIGI"] = 0.0

    from src.web.api import api
    from src.web import panel as panel_modulu
    from src.web.panel import panel
    panel_modulu._kayit_sayaci.clear()
    panel_modulu._giris_hatalari.clear()
    app.register_blueprint(panel)
    app.register_blueprint(api, url_prefix="/api/v1")

    @app.before_request
    def _yuz_temizligi():
        if time.time() - app.config["SON_YUZ_TEMIZLIGI"] >= config.YUZ_TEMIZLIK_ARALIGI_DK * 60:
            app.config["SON_YUZ_TEMIZLIGI"] = time.time()
            try:
                db.suresi_dolan_yuzleri_sil(db_yolu=dbp())
            except Exception as e:
                app.logger.warning("Yüz verisi temizliği yapılamadı: %s", e)

    @app.before_request
    def _koruma():
        if request.blueprint == "api" or request.endpoint in (None, "static"):
            return None
        if not db.yonetici_var_mi(dbp()):
            if request.endpoint != "panel.kurulum":
                return redirect(url_for("panel.kurulum"))
        if request.method == "POST":
            gelen = request.form.get("csrf", "")
            if not gelen or not secrets.compare_digest(gelen, session.get("csrf", "")):
                abort(400, "Oturum süresi doldu, sayfayı yenileyip tekrar deneyin.")
        return None

    @app.context_processor
    def _sablon_degiskenleri():
        ayar = db.ayarlar(dbp())
        return {"csrf_token": csrf_token, "kurum_adi": ayar["kurum_adi"], "iletisim": ayar["iletisim"],
                "yuz_saklama_saat": int(ayar["yuz_saklama_saat"] or 0),
                "talep_sayisi": len(db.sifre_talepleri(dbp())) if "yonetici_id" in session else 0,
                "yonetici": session.get("kullanici_adi"), "simdi": datetime.now(),
                "oturum_katilimci": _oturum_katilimci()}

    def _oturum_katilimci():
        kid = session.get("katilimci_id")
        k = db.kullanici_getir(kid, dbp()) if kid else None
        if not k or not k["Hesap_Var"]:
            return None
        bugun = datetime.now().strftime("%Y-%m-%d")
        k["bilet_sayisi"] = len({b["Kayit_Kodu"] or b["Etkinlik_ID"] for b in db.kisinin_biletleri(kid, dbp()) if b["Tarih"] >= bugun})
        return k

    AYLAR = ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")
    AYLAR_UZUN = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim",
                  "Kasım", "Aralık")
    GUNLER = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
    GUNLER_UZUN = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")

    app.template_filter("telefon")(db.telefon_goster)

    @app.template_filter("takvim")
    def _takvim(metin: str) -> dict:
        t = datetime.strptime(metin, "%Y-%m-%d")
        return {"gun": f"{t.day:02d}", "ay": AYLAR[t.month - 1], "hg": GUNLER[t.weekday()],
                "uzun": f"{t.day} {AYLAR_UZUN[t.month - 1]} {GUNLER_UZUN[t.weekday()]}",
                "kisa": f"{t.day} {AYLAR[t.month - 1]} {GUNLER[t.weekday()]}"}

    @app.template_filter("tarih")
    def _tarih(metin: str | None) -> str:
        if not metin:
            return "—"
        try:
            return datetime.strptime(metin, "%Y-%m-%d").strftime("%d.%m.%Y")
        except ValueError:
            return metin

    @app.template_filter("tarihsaat")
    def _tarihsaat(metin: str | None) -> str:
        try:
            return datetime.strptime(metin, "%Y-%m-%d %H:%M").strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            return metin or "—"

    app.add_template_filter(mesai.sure_metni, "sure")
    return app
