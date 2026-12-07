"""KIM-Versand der Landesmeldung (Kommunikation im Medizinwesen, Telematikinfrastruktur).

Wie KIM technisch angebunden ist: Die Anwendung spricht SMTP mit dem **KIM-Clientmodul** im Kliniknetz. Das Clientmodul
signiert und verschlüsselt die Nachricht (Ende-zu-Ende, mit der SMC-B der Klinik) und übergibt sie dem KIM-Fachdienst.
Der Meldeassistent selbst verschlüsselt nichts und hält keine Schlüssel. KIM-Nachrichten gehen nur an KIM-Adressen
(``…@….kim.telematik``); an normale E-Mail-Adressen ist kein Versand möglich.

Schutzregeln (wie beim DEMIS-Versand):
- Aus, bis ``KIM_VERSAND=1`` gesetzt ist. Empfänger und Absender nur als KIM-Adresse; Empfänger fest aus der Konfiguration.
- Die Verbindung zum Clientmodul ist TLS-gesichert und das Zertifikat wird geprüft (eigene Zertifizierungsstelle über
  ``KIM_CA_DATEI``). Ohne TLS nur zu ``localhost`` (Tests).
- Höchstens einmal senden: kein automatisches Wiederholen. Bricht die Verbindung *während oder nach* dem Abschicken
  ab, ist der Ausgang **unklar**; erneutes Senden nur nach Bestätigung (sonst droht eine Doppelmeldung).
- Im Testbetrieb tragen Betreff, Text und PDF deutlich „TEST“. Betreff und Dateinamen enthalten nie Patientendaten.
- Das Passwort steht nie im ``repr``, in Fehlermeldungen oder im Protokoll.

Kommandozeile für die IT (sendet nichts, solange nicht ``--testnachricht``):
    python -m meldeassistent.sachsen.kim --verbindung       # Clientmodul erreichbar, Anmeldung, Empfänger bekannt?
    python -m meldeassistent.sachsen.kim --testnachricht    # nur Testbetrieb: TEST-Meldung mit erfundenen Daten
"""

from __future__ import annotations

import argparse
import os
import re
import smtplib
import ssl
import sys
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid
from pathlib import Path

from .uebermittlung import Ergebnis, Paket, UebermittlungFehler

KIM_ADRESSE = re.compile(r"^[A-Za-z0-9._%+\-]+@(?:[A-Za-z0-9\-]+\.)*kim\.telematik$", re.IGNORECASE)
LOKAL = {"localhost", "127.0.0.1", "::1"}
TLS_ARTEN = ("implizit", "starttls", "keins")
STANDARD_PORT = {"implizit": 465, "starttls": 587, "keins": 25}


# ---- Fehler ---------------------------------------------------------------------------------------------------
class KimFehler(UebermittlungFehler):
    """Nicht gesendet. Die Angaben bleiben erhalten; ein späterer Versuch ist möglich."""


class KimKonfigFehler(KimFehler):
    pass


class KimNichtErreichbar(KimFehler):
    pass


class KimZugangFehler(KimFehler):
    pass


class KimEmpfaengerFehler(KimFehler):
    pass


class KimAbgelehnt(KimFehler):
    pass


class KimVersandUnklar(KimFehler):
    unklar = True


# ---- Konfiguration -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class KimKonfig:
    host: str
    port: int
    tls: str
    ca_datei: Path | None
    benutzer: str = field(repr=False)  # enthält die eigene KIM-Adresse und Mandanten-Angaben
    passwort: str = field(repr=False)
    absender: str
    empfaenger: str
    dienstkennung: str | None = None
    mit_datensatz: bool = False
    timeout: float = 60.0
    testbetrieb: bool = True

    def __post_init__(self) -> None:
        if self.tls not in TLS_ARTEN:
            raise KimKonfigFehler(f"KIM_TLS „{self.tls}“ ist unbekannt (erlaubt: {', '.join(TLS_ARTEN)}).")
        if self.tls == "keins" and self.host not in LOKAL:
            raise KimKonfigFehler("KIM_TLS=keins ist nur zu localhost erlaubt. Die Verbindung zum Clientmodul muss TLS-gesichert sein.")
        for name, adresse in (("KIM_ABSENDER", self.absender), ("KIM_EMPFAENGER", self.empfaenger)):
            if not KIM_ADRESSE.match(adresse):
                raise KimKonfigFehler(f"{name} ist keine KIM-Adresse (Form: name@anbieter.kim.telematik).")
        if self.absender.lower() == self.empfaenger.lower():
            raise KimKonfigFehler("KIM_EMPFAENGER ist die eigene Absenderadresse.")
        if self.ca_datei is not None and not self.ca_datei.is_file():
            raise KimKonfigFehler(f"KIM_CA_DATEI: Datei {self.ca_datei} nicht gefunden.")

    @classmethod
    def aus_umgebung(cls, umgebung: dict[str, str] | None = None, testbetrieb: bool = True) -> "KimKonfig":
        env = os.environ if umgebung is None else umgebung
        fehlend = [n for n in ("KIM_SMTP_HOST", "KIM_BENUTZER", "KIM_ABSENDER", "KIM_EMPFAENGER") if not env.get(n)]
        if fehlend:
            raise KimKonfigFehler(f"Für den KIM-Versand fehlt: {', '.join(fehlend)} (siehe config/app.example.env).")
        passwort = env.get("KIM_PASSWORT", "")
        if env.get("KIM_PASSWORT_DATEI"):
            try:
                passwort = Path(env["KIM_PASSWORT_DATEI"]).read_text(encoding="utf-8").strip()
            except OSError:
                raise KimKonfigFehler("KIM_PASSWORT_DATEI kann nicht gelesen werden.") from None
        if not passwort:
            raise KimKonfigFehler("Für den KIM-Versand fehlt das Passwort (KIM_PASSWORT_DATEI oder KIM_PASSWORT).")
        tls = env.get("KIM_TLS", "implizit")
        try:
            port = int(env.get("KIM_SMTP_PORT") or STANDARD_PORT.get(tls, 465))
            timeout = float(env.get("KIM_TIMEOUT", "60"))
        except ValueError:
            raise KimKonfigFehler("KIM_SMTP_PORT und KIM_TIMEOUT müssen Zahlen sein.") from None
        return cls(
            host=env["KIM_SMTP_HOST"], port=port, tls=tls, ca_datei=Path(env["KIM_CA_DATEI"]) if env.get("KIM_CA_DATEI") else None,
            benutzer=env["KIM_BENUTZER"], passwort=passwort, absender=env["KIM_ABSENDER"].strip(), empfaenger=env["KIM_EMPFAENGER"].strip(),
            dienstkennung=env.get("KIM_DIENSTKENNUNG") or None, mit_datensatz=env.get("KIM_MIT_DATENSATZ") == "1", timeout=timeout,
            testbetrieb=testbetrieb,
        )

    def tls_kontext(self) -> ssl.SSLContext:
        kontext = ssl.create_default_context(cafile=str(self.ca_datei) if self.ca_datei else None)
        kontext.minimum_version = ssl.TLSVersion.TLSv1_2
        return kontext


# ---- Nachricht -----------------------------------------------------------------------------------------------
def betreff(vorgang: str, test: bool) -> str:
    return f"{'TEST – ' if test else ''}Meldung nach SächsIfSMeldeVO – Vorgang {vorgang}"


def baue_nachricht(paket: Paket, k: KimKonfig, einrichtung: str, telefon: str) -> EmailMessage:
    """Die KIM-Nachricht: kurzer Text, PDF (und optional Datensatz) als Anhang. Keine Patientendaten in Betreff/Dateinamen."""
    n = EmailMessage(policy=SMTP_POLICY)
    n["From"] = k.absender
    n["To"] = k.empfaenger
    n["Subject"] = betreff(paket.vorgang, k.testbetrieb)
    n["Date"] = formatdate(localtime=True)
    n["Message-ID"] = make_msgid(domain=k.absender.split("@", 1)[1])
    if k.dienstkennung:
        n["X-KIM-Dienstkennung"] = k.dienstkennung
    zeilen = []
    if k.testbetrieb:
        zeilen += ["*** TESTNACHRICHT – enthält ausschließlich erfundene Testdaten. Bitte nicht bearbeiten. ***", ""]
    anhang = "das Arzt-Meldeformular der LUA Sachsen als PDF" + (" und denselben Inhalt als Datensatz (JSON)" if k.mit_datensatz else "")
    zeilen += [
        "Sehr geehrte Damen und Herren,",
        "",
        f"im Anhang erhalten Sie eine ärztliche Meldung nach der Sächsischen Infektionsschutz-Meldeverordnung ({anhang}).",
        "",
        f"Vorgang: {paket.vorgang}",
        f"Meldende Einrichtung: {einrichtung or '–'}",
        f"Rückfragen: {telefon or 'siehe Formular'}",
        "",
        "Die Meldung wurde mit dem Meldeassistenten der Klinik erstellt und von der meldenden Ärztin bzw. dem meldenden Arzt freigegeben.",
    ]
    n.set_content("\n".join(zeilen), cte="quoted-printable")  # 7-bit-sicher, auch ohne 8BITMIME beim Clientmodul
    n.add_attachment(paket.pdf, maintype="application", subtype="pdf", filename=f"{paket.dateiname}.pdf")
    if k.mit_datensatz:
        n.add_attachment(paket.datensatz, maintype="application", subtype="json", filename=f"{paket.dateiname}.json")
    return n


# ---- Versand ------------------------------------------------------------------------------------------------
def _antwort(fehler: smtplib.SMTPResponseException) -> str:
    text = fehler.smtp_error.decode("utf-8", "replace") if isinstance(fehler.smtp_error, bytes) else str(fehler.smtp_error)
    return f"{fehler.smtp_code} {text}"[:200]


class KimUebermittler:
    sendet = True

    def __init__(self, konfig: KimKonfig, einrichtung: str = "", telefon: str = ""):
        self.konfig, self.einrichtung, self.telefon = konfig, einrichtung, telefon
        self.ziel = konfig.empfaenger
        self.beschreibung = f"KIM an {konfig.empfaenger}" + (" (Testbetrieb: Nachricht als TEST gekennzeichnet)" if konfig.testbetrieb else "")

    def _verbinde(self) -> smtplib.SMTP:
        k = self.konfig
        try:
            if k.tls == "implizit":
                smtp: smtplib.SMTP = smtplib.SMTP_SSL(k.host, k.port, timeout=k.timeout, context=k.tls_kontext())
            else:
                smtp = smtplib.SMTP(k.host, k.port, timeout=k.timeout)
                if k.tls == "starttls":
                    smtp.starttls(context=k.tls_kontext())
            smtp.ehlo()
        except ssl.SSLCertVerificationError:
            raise KimNichtErreichbar(
                "Das Zertifikat des KIM-Clientmoduls ist nicht vertrauenswürdig. Die IT muss KIM_CA_DATEI einrichten. Es wurde nichts gesendet."
            ) from None
        except (OSError, smtplib.SMTPException):
            raise KimNichtErreichbar("Das KIM-Clientmodul ist nicht erreichbar. Es wurde nichts gesendet; bitte später erneut versuchen.") from None
        try:
            smtp.login(k.benutzer, k.passwort)
        except smtplib.SMTPAuthenticationError:
            self._schliessen(smtp)
            raise KimZugangFehler("Die Anmeldung am KIM-Postfach wurde abgelehnt. Bitte die IT informieren. Es wurde nichts gesendet.") from None
        except (OSError, smtplib.SMTPException):
            self._schliessen(smtp)
            raise KimNichtErreichbar("Die Anmeldung am KIM-Clientmodul ist fehlgeschlagen. Es wurde nichts gesendet.") from None
        return smtp

    @staticmethod
    def _schliessen(smtp: smtplib.SMTP) -> None:
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            smtp.close()

    def _umschlag(self, smtp: smtplib.SMTP) -> None:
        """MAIL FROM und RCPT TO. Fehler hier: sicher nicht gesendet."""
        k = self.konfig
        try:
            code, antwort = smtp.mail(k.absender)
            if code != 250:
                raise KimAbgelehnt(f"Das Clientmodul lehnt den Absender ab ({code}). Bitte die IT informieren. Es wurde nichts gesendet.")
            code, antwort = smtp.rcpt(k.empfaenger)
            if code not in (250, 251):
                raise KimEmpfaengerFehler(
                    f"Die KIM-Adresse {k.empfaenger} wurde nicht angenommen ({code}). Sie ist im KIM-Verzeichnis evtl. nicht (mehr) bekannt. "
                    "Bitte die IT informieren. Es wurde nichts gesendet."
                )
        except (OSError, smtplib.SMTPException):
            raise KimNichtErreichbar("Die Verbindung zum KIM-Clientmodul brach vor dem Senden ab. Es wurde nichts gesendet.") from None

    def pruefe_verbindung(self) -> str:
        """Verbindung, Anmeldung und Empfänger prüfen, ohne etwas zu senden (RSET statt DATA)."""
        smtp = self._verbinde()
        try:
            self._umschlag(smtp)
            smtp.rset()
        finally:
            self._schliessen(smtp)
        return f"KIM-Clientmodul {self.konfig.host}:{self.konfig.port} erreichbar, Anmeldung in Ordnung, Empfänger {self.konfig.empfaenger} angenommen."

    def uebermittle(self, paket: Paket) -> Ergebnis:
        nachricht = baue_nachricht(paket, self.konfig, self.einrichtung, self.telefon)
        smtp = self._verbinde()
        try:
            self._umschlag(smtp)
            try:
                # smtplib wirft nur, wenn DATA nicht begonnen werden kann; die Antwort NACH der Nachricht kommt als Rückgabewert.
                code, antwort = smtp.data(nachricht.as_bytes())
                if code != 250:
                    raise smtplib.SMTPDataError(code, antwort)
            except smtplib.SMTPDataError as fehler:
                if 400 <= fehler.smtp_code < 500:
                    raise KimNichtErreichbar(
                        f"Das KIM-Clientmodul kann die Nachricht gerade nicht annehmen ({_antwort(fehler)}). Es wurde nichts gesendet; bitte später erneut versuchen."
                    ) from None
                raise KimAbgelehnt(f"Die Nachricht wurde abgelehnt ({_antwort(fehler)}). Es wurde nichts gesendet. Bitte die IT informieren.") from None
            except (OSError, smtplib.SMTPException):
                raise KimVersandUnklar(
                    "Die Verbindung zum KIM-Clientmodul brach während des Sendens ab. Ob die Nachricht beim Gesundheitsamt ankommt, ist unklar."
                ) from None
        finally:
            self._schliessen(smtp)
        return Ergebnis(
            f"Die Meldung wurde über KIM an {self.konfig.empfaenger} übergeben."
            + (" Es war eine TEST-Nachricht." if self.konfig.testbetrieb else ""),
            gesendet=True, nachricht_id=nachricht["Message-ID"].strip("<>"),
        )


# ---- Kommandozeile für die IT --------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KIM-Anbindung der Landesmeldung prüfen")
    gruppe = parser.add_mutually_exclusive_group(required=True)
    gruppe.add_argument("--verbindung", action="store_true", help="Clientmodul, Anmeldung und Empfänger prüfen (sendet nichts)")
    gruppe.add_argument("--testnachricht", action="store_true", help="TEST-Meldung mit erfundenen Daten senden (nur Testbetrieb)")
    args = parser.parse_args(argv)
    testbetrieb = os.environ.get("MELDE_TESTBETRIEB", "1") != "0"
    try:
        from meldeassistent.testdaten.demo_meldung import KONFIG

        u = KimUebermittler(KimKonfig.aus_umgebung(testbetrieb=testbetrieb), KONFIG.einrichtung.name, KONFIG.einrichtung.telefon)
        if args.verbindung:
            print(u.pruefe_verbindung())
            return 0
        if not testbetrieb:
            print("Abbruch: Testnachrichten nur im Testbetrieb (MELDE_TESTBETRIEB=1).", file=sys.stderr)
            return 2
        paket = _testpaket()
        print(f"Sende TEST-Meldung (erfundene Daten) an {u.ziel} ...")
        ergebnis = u.uebermittle(paket)
        print(f"{ergebnis.beschreibung}\nVorgang: {paket.vorgang}\nNachrichten-ID: {ergebnis.nachricht_id}")
        return 0
    except UebermittlungFehler as fehler:
        print(f"Fehler: {fehler}", file=sys.stderr)
        return 1


def _testpaket() -> Paket:
    import uuid
    from datetime import date, datetime

    from .datensatz import als_json, erzeuge_datensatz
    from .modell import Landesmeldung
    from .pdf import erzeuge_pdf

    m = Landesmeldung(
        regel="influenza", grundlage="SächsIfSMeldeVO § 1 Abs. 1 Nr. 9", erlaubte_meldearten=("E", "T"), nachname="Testpatient", vorname="KIM-Test",
        geburtsdatum=date(1950, 1, 1), geschlecht="divers", meldeart="E", krankheit="TEST – erfundene Testdaten", datum=date.today(),
        melder_name="Testärztin (erfunden)",
    )
    vorgang = f"test-{uuid.uuid4()}"
    return Paket(vorgang, erzeuge_pdf(m, vorgang, test=True), als_json(erzeuge_datensatz(m, vorgang, datetime.now().astimezone(), test=True)))


if __name__ == "__main__":
    sys.exit(main())
