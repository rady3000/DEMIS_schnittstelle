"""Nachbau eines KIM-Clientmoduls für Tests: kleiner SMTP-Server auf 127.0.0.1 (ohne echtes KIM, ohne Netz nach außen).

Spricht EHLO, STARTTLS, AUTH PLAIN, MAIL, RCPT, DATA, RSET, NOOP, QUIT. Optional implizites TLS.
Verhalten über ``modus``: ok | zugang | absender | empfaenger | data4xx | data5xx | abbruch (Verbindung nach DATA ohne Antwort weg).
Empfangene Nachrichten landen in ``nachrichten`` (Bytes, Punkt-Maskierung entfernt).
"""

from __future__ import annotations

import base64
import datetime as dt
import socketserver
import ssl
import threading
from email import message_from_bytes, policy
from pathlib import Path

BENUTZER = "klinik-test@testanbieter.kim.telematik#mandant"
PASSWORT = "kim-geheim-123"
ABSENDER = "meldung.klinik@testanbieter.kim.telematik"
EMPFAENGER = "infektionsschutz.ga-test@testanbieter.kim.telematik"


class _Handler(socketserver.StreamRequestHandler):
    server: "_Server"

    def setup(self):
        if self.server.fake.implizit:
            try:
                self.request = self.server.fake.tls_kontext.wrap_socket(self.request, server_side=True)
            except (ssl.SSLError, OSError):
                self.request.close()
                self.abgebrochen = True
                return
        self.abgebrochen = False
        self.tls = self.server.fake.implizit
        super().setup()

    def _sag(self, zeile: str):
        self.wfile.write(zeile.encode() + b"\r\n")
        self.wfile.flush()

    def handle(self):
        if self.abgebrochen:
            return
        fake = self.server.fake
        fake.verbindungen += 1
        angemeldet, umschlag = False, False
        self._sag("220 fake-kim.test ESMTP")
        while True:
            roh = self.rfile.readline()
            if not roh:
                return
            zeile = roh.decode("utf-8", "replace").rstrip("\r\n")
            befehl = zeile.split(" ", 1)[0].upper()
            fake.befehle.append(befehl)
            if befehl in ("EHLO", "HELO"):
                antworten = ["fake-kim.test", "AUTH PLAIN", "SIZE 10485760"]
                if fake.starttls and not self.tls:
                    antworten.append("STARTTLS")
                for z in antworten[:-1]:
                    self._sag(f"250-{z}")
                self._sag(f"250 {antworten[-1]}")
            elif befehl == "STARTTLS" and fake.starttls and not self.tls:
                self._sag("220 bereit für TLS")
                try:
                    self.request = fake.tls_kontext.wrap_socket(self.request, server_side=True)
                except (ssl.SSLError, OSError):
                    return
                self.tls = True
                self.rfile = self.request.makefile("rb")
                self.wfile = self.request.makefile("wb")
            elif befehl == "AUTH":
                teile = zeile.split(" ")
                try:
                    _, benutzer, passwort = base64.b64decode(teile[2]).decode().split("\0")
                except Exception:
                    self._sag("501 Syntaxfehler")
                    continue
                fake.anmeldungen.append(benutzer)
                if fake.modus == "zugang" or (benutzer, passwort) != (fake.benutzer, fake.passwort):
                    self._sag("535 5.7.8 Anmeldung fehlgeschlagen")
                else:
                    angemeldet = True
                    self._sag("235 2.7.0 angemeldet")
            elif befehl == "MAIL":
                if not angemeldet:
                    self._sag("530 5.7.0 Anmeldung erforderlich")
                elif fake.modus == "absender":
                    self._sag("553 5.7.1 Absender nicht erlaubt")
                else:
                    umschlag = True
                    fake.umschlaege.append(zeile)
                    self._sag("250 OK")
            elif befehl == "RCPT":
                if fake.modus == "empfaenger":
                    self._sag("550 5.1.1 Empfänger im Verzeichnisdienst unbekannt")
                else:
                    fake.umschlaege.append(zeile)
                    self._sag("250 OK")
            elif befehl == "DATA":
                if not umschlag:
                    self._sag("503 erst MAIL/RCPT")
                    continue
                self._sag("354 Daten senden, Ende mit <CRLF>.<CRLF>")
                daten = []
                while True:
                    z = self.rfile.readline()
                    if not z or z == b".\r\n":
                        break
                    daten.append(z[1:] if z.startswith(b"..") else z)
                if fake.modus == "abbruch":
                    fake.nachrichten.append(b"".join(daten))  # angekommen – aber der Absender erfährt es nicht
                    self.request.close()
                    return
                if fake.modus == "data4xx":
                    self._sag("451 4.3.0 vorübergehend nicht möglich")
                elif fake.modus == "data5xx":
                    self._sag("554 5.7.1 Signatur fehlgeschlagen")
                else:
                    fake.nachrichten.append(b"".join(daten))
                    self._sag("250 2.0.0 OK angenommen")
                umschlag = False
            elif befehl == "RSET":
                umschlag = False
                self._sag("250 OK")
            elif befehl == "NOOP":
                self._sag("250 OK")
            elif befehl == "QUIT":
                self._sag("221 Tschüss")
                return
            else:
                self._sag("502 unbekannt")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):  # keine Tracebacks von abgebrochenen Verbindungen
        pass


class FakeKim:
    def __init__(self, modus="ok", implizit=False, starttls=False, tls_kontext: ssl.SSLContext | None = None):
        self.modus, self.implizit, self.starttls, self.tls_kontext = modus, implizit, starttls, tls_kontext
        self.benutzer, self.passwort = BENUTZER, PASSWORT
        self.nachrichten: list[bytes] = []
        self.befehle: list[str] = []
        self.umschlaege: list[str] = []
        self.anmeldungen: list[str] = []
        self.verbindungen = 0
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.fake = self
        self.port = self._server.server_address[1]
        self._faden = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._faden.start()
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._server.server_close()

    def mails(self):
        return [message_from_bytes(n, policy=policy.default) for n in self.nachrichten]

    def umgebung(self, **extra) -> dict[str, str]:
        """Umgebungsvariablen für ``KimKonfig.aus_umgebung`` (ohne TLS zu localhost)."""
        env = {
            "KIM_VERSAND": "1", "KIM_SMTP_HOST": "localhost", "KIM_SMTP_PORT": str(self.port), "KIM_TLS": "keins",
            "KIM_BENUTZER": BENUTZER, "KIM_PASSWORT": PASSWORT, "KIM_ABSENDER": ABSENDER, "KIM_EMPFAENGER": EMPFAENGER, "KIM_TIMEOUT": "5",
        }
        env.update(extra)
        return env


def erzeuge_zertifikate(ordner: Path) -> tuple[Path, Path, Path]:
    """Test-CA und Serverzertifikat für ``localhost`` (nur für Tests). Gibt (ca.pem, server.pem, server.key) zurück."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    import ipaddress

    jetzt = dt.datetime.now(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test-CA KIM-Clientmodul (nur Tests)")])
    ca = (
        x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(jetzt - dt.timedelta(minutes=5)).not_valid_after(jetzt + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    server = (
        x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])).issuer_name(ca_name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(jetzt - dt.timedelta(minutes=5)).not_valid_after(jetzt + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    (ordner / "ca.pem").write_bytes(ca.public_bytes(pem))
    (ordner / "server.pem").write_bytes(server.public_bytes(pem))
    (ordner / "server.key").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return ordner / "ca.pem", ordner / "server.pem", ordner / "server.key"


def server_kontext(zert: Path, schluessel: Path) -> ssl.SSLContext:
    k = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    k.load_cert_chain(zert, schluessel)
    return k
