import getpass
import sys

from src import database as db


def main() -> int:
    db.veritabanini_olustur()
    with db.baglanti() as conn:
        yoneticiler = [dict(r) for r in conn.execute("SELECT Yonetici_ID, Kullanici_Adi FROM YONETICI")]
    if not yoneticiler:
        print("Henüz yönetici yok. panel.bat ile paneli açın, ilk kurulum ekranında hesap oluşturun.")
        return 1
    print("Kayıtlı yönetici hesapları:")
    for y in yoneticiler:
        print(f"  - {y['Kullanici_Adi']}")
    if len(yoneticiler) == 1:
        secilen = yoneticiler[0]
    else:
        ad = input("Şifresi sıfırlanacak kullanıcı adı: ").strip()
        secilen = next((y for y in yoneticiler if y["Kullanici_Adi"] == ad), None)
        if not secilen:
            print("Bu adla bir yönetici yok.")
            return 1
    print(f"\n'{secilen['Kullanici_Adi']}' için yeni şifre belirleyin (yazarken ekranda görünmez).")
    for _ in range(3):
        sifre = getpass.getpass("Yeni şifre (en az 8 karakter): ")
        if sifre != getpass.getpass("Yeni şifre tekrar: "):
            print("Şifreler aynı değil, tekrar deneyin.\n")
            continue
        try:
            db.yonetici_sifre_degistir(secilen["Yonetici_ID"], sifre)
        except ValueError as e:
            print(f"{e}\n")
            continue
        print(f"\nŞifre değiştirildi. Panele '{secilen['Kullanici_Adi']}' kullanıcı adı ve yeni şifrenizle girin.")
        return 0
    print("Şifre değiştirilemedi.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
