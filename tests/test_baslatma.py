import contextlib
import io
import socket
import unittest
from unittest import mock

from src.web import __main__ as baslat


class IkinciKezBaslatma(unittest.TestCase):
    def test_port_doluysa_yeniden_acilmaz(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); s.listen()
            port, cikti = s.getsockname()[1], io.StringIO()
            with mock.patch.object(baslat, "create_app") as uygulama, contextlib.redirect_stdout(cikti):
                self.assertEqual(baslat.main(["--ag", "--port", str(port)]), 0)
        uygulama.assert_not_called()
        self.assertIn("zaten açık", cikti.getvalue())
        self.assertFalse(baslat._acik_mi(port))


if __name__ == "__main__":
    unittest.main()
