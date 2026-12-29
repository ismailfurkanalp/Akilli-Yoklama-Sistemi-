import argparse
import socket
import sys

from src import config
from src.web import create_app


def _yerel_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "bu-bilgisayarin-ip-adresi"


def _acik_mi(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Akıllı Yoklama web paneli")
    p.add_argument("--ag", action="store_true", help="Ağdaki diğer bilgisayarlardan erişime aç")
    p.add_argument("--port", type=int, default=config.WEB_PORT)
    args = p.parse_args(argv)

    if _acik_mi(args.port):
        print(f"Site zaten açık: http://127.0.0.1:{args.port}")
        print("Telefondan açılmıyorsa ya da güncelleme yaptıysan önce açık olan pencereyi kapat, sonra bunu yeniden çalıştır.")
        return 0

    host = "0.0.0.0" if args.ag else config.WEB_HOST
    app = create_app()
    print("Akıllı Yoklama web paneli çalışıyor.")
    print(f"  Bu bilgisayardan : http://127.0.0.1:{args.port}")
    if args.ag:
        print(f"  Ağdan           : http://{_yerel_ip()}:{args.port}")
    print("Durdurmak için bu pencerede Ctrl+C.\n")
    try:
        from waitress import serve
        serve(app, host=host, port=args.port, threads=8)
    except ImportError:
        app.run(host=host, port=args.port, debug=False, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
