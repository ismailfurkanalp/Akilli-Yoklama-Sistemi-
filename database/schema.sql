CREATE TABLE IF NOT EXISTS KULLANICI (
    Kullanici_ID  INTEGER PRIMARY KEY AUTOINCREMENT,
    Ad            TEXT NOT NULL,
    Soyad         TEXT NOT NULL,
    Rol           TEXT NOT NULL
                  CHECK (Rol IN ('Öğrenci', 'Hoca', 'Personel', 'Katılımcı')),
    Telefon       TEXT,
    Sifre_Ozeti   TEXT
);

CREATE TABLE IF NOT EXISTS YUZ_VEKTORU (
    Vektor_ID     INTEGER PRIMARY KEY AUTOINCREMENT,
    Vektor_Verisi BLOB NOT NULL,
    Kullanici_ID  INTEGER NOT NULL UNIQUE,
    Izin_Tarihi   TEXT,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ETKINLIK (
    Etkinlik_ID   INTEGER PRIMARY KEY AUTOINCREMENT,
    Ad            TEXT NOT NULL,
    Tarih         TEXT NOT NULL,
    Baslangic     TEXT NOT NULL,
    Bitis         TEXT NOT NULL,
    Yer           TEXT,
    Katilimci_Rol TEXT,
    Tur           TEXT NOT NULL DEFAULT 'Ders',
    Kapasite      INTEGER,
    Kayit_Kodu    TEXT,
    Kayit_Acik    INTEGER NOT NULL DEFAULT 0,
    Bilet_Turleri TEXT NOT NULL DEFAULT 'Normal',
    Sanatci       TEXT,
    Aciklama      TEXT,
    Afis          TEXT
);

CREATE TABLE IF NOT EXISTS YOKLAMA (
    Log_ID        INTEGER PRIMARY KEY AUTOINCREMENT,
    Tarih         TEXT NOT NULL,
    Saat          TEXT NOT NULL,
    Kullanici_ID  INTEGER NOT NULL,
    Tip           TEXT NOT NULL DEFAULT 'Giriş'
                  CHECK (Tip IN ('Giriş', 'Çıkış')),
    Etkinlik_ID   INTEGER,
    Yontem        TEXT NOT NULL DEFAULT 'Yüz'
                  CHECK (Yontem IN ('Yüz', 'QR', 'Elle', 'API')),
    Alan          TEXT,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID)
        ON DELETE CASCADE,
    FOREIGN KEY (Etkinlik_ID) REFERENCES ETKINLIK(Etkinlik_ID)
        ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_yoklama_kisi_tarih ON YOKLAMA (Kullanici_ID, Tarih, Saat);
CREATE INDEX IF NOT EXISTS idx_yoklama_tarih ON YOKLAMA (Tarih);

CREATE TABLE IF NOT EXISTS QR_KODU (
    Kullanici_ID  INTEGER PRIMARY KEY,
    Kod           TEXT NOT NULL UNIQUE,
    Olusturma     TEXT NOT NULL,
    Baglanti      TEXT,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS KATILIMCI (
    Etkinlik_ID   INTEGER NOT NULL,
    Kullanici_ID  INTEGER NOT NULL,
    Kayit_Zamani  TEXT NOT NULL,
    Kaynak        TEXT NOT NULL DEFAULT 'Panel' CHECK (Kaynak IN ('Panel', 'Form')),
    Bilet_Turu    TEXT NOT NULL DEFAULT 'Normal',
    PRIMARY KEY (Etkinlik_ID, Kullanici_ID),
    FOREIGN KEY (Etkinlik_ID) REFERENCES ETKINLIK(Etkinlik_ID) ON DELETE CASCADE,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS GIRIS_REDDI (
    Red_ID        INTEGER PRIMARY KEY AUTOINCREMENT,
    Tarih         TEXT NOT NULL,
    Saat          TEXT NOT NULL,
    Kullanici_ID  INTEGER NOT NULL,
    Etkinlik_ID   INTEGER,
    Alan          TEXT NOT NULL,
    Sebep         TEXT NOT NULL,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE,
    FOREIGN KEY (Etkinlik_ID) REFERENCES ETKINLIK(Etkinlik_ID) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS FORM_GONDERIMI (
    Form_No       TEXT NOT NULL,
    Kayit_Kodu    TEXT NOT NULL,
    Kullanici_ID  INTEGER NOT NULL,
    Zaman         TEXT NOT NULL,
    PRIMARY KEY (Form_No, Kullanici_ID),
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS SIFRE_KODU (
    Tur           TEXT NOT NULL CHECK (Tur IN ('yonetici', 'katilimci')),
    Sahip_ID      INTEGER NOT NULL,
    Kod_Ozeti     TEXT NOT NULL,
    Bitis         TEXT,
    Baglanti_Ozeti TEXT,
    PRIMARY KEY (Tur, Sahip_ID)
);

CREATE TABLE IF NOT EXISTS KURTARMA_KODU (
    Kullanici_ID  INTEGER PRIMARY KEY,
    Kod_Ozeti     TEXT NOT NULL,
    Zaman         TEXT NOT NULL,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS SIFRE_TALEBI (
    Kullanici_ID  INTEGER PRIMARY KEY,
    Talep_No      TEXT NOT NULL,
    Zaman         TEXT NOT NULL,
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS BEKLEME (
    Bekleme_ID    INTEGER PRIMARY KEY AUTOINCREMENT,
    Kayit_Kodu    TEXT NOT NULL,
    Kullanici_ID  INTEGER NOT NULL,
    Bilet_Turu    TEXT NOT NULL DEFAULT 'Normal',
    Zaman         TEXT NOT NULL,
    Yerlesme      TEXT,
    Goruldu       INTEGER NOT NULL DEFAULT 0,
    UNIQUE (Kayit_Kodu, Kullanici_ID),
    FOREIGN KEY (Kullanici_ID) REFERENCES KULLANICI(Kullanici_ID) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS AYAR (
    Anahtar       TEXT PRIMARY KEY,
    Deger         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS YONETICI (
    Yonetici_ID   INTEGER PRIMARY KEY AUTOINCREMENT,
    Kullanici_Adi TEXT NOT NULL UNIQUE,
    Sifre_Ozeti   TEXT NOT NULL
);
