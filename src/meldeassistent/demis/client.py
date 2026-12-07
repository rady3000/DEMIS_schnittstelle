"""Versand einer fertigen Meldung an DEMIS (Phase 5).

Ablauf laut gematik-Wissensdatenbank („Nutzung der FHIR-Schnittstelle als Sender“, „Endpunkte“):

1. Token holen: ``POST <basis>/auth/realms/HOSPITAL/protocol/openid-connect/token`` mit dem Zertifikat der
   Klinik (mTLS), ``grant_type=password``, ``client_id``/``client_secret`` des Softwareprodukts und dem
   Benutzernamen aus dem Zertifikat.
2. Meldung senden: ``POST <basis>[/<typ>]/notifications/disease/<version>/fhir/$process-notification`` mit
   ``Authorization: Bearer <token>``. Antwort ``200``: ``Parameters`` mit Quittung (zuständiges Gesundheitsamt,
   PDF) und ``OperationOutcome``. ``422``: Validierungsfehler. ``401/403``: Zugang abgelehnt. ``503``: Wartung.

Sicherheitsregeln (Harte Regeln 2, 4, 6):
- Standard ist die **Testumgebung**. Produktiv nur mit ``DEMIS_UMGEBUNG=produktiv`` UND der festen Produktivadresse.
  Im Testmodus wird jede Adresse außer ``test.demis.rki.de`` (und ``localhost`` für Tests) abgelehnt.
- Senden ist **aus**, bis ``DEMIS_VERSAND=1`` gesetzt ist. Ohne diese Einstellung gibt es keinen Client.
- **Kein automatisches Wiederholen** des Sendens: Bricht die Verbindung ab, nachdem die Meldung abgeschickt wurde,
  ist unklar, ob DEMIS sie erhalten hat. Das Ergebnis heißt dann ``unklar`` und darf nicht blind wiederholt werden.
- Zertifikat, Passwort und Client-Secret nur aus Umgebungsvariablen/Dateien außerhalb des Repositories; sie
  erscheinen nie in ``repr``, Fehlermeldungen oder Logs. Meldungsinhalte werden nicht protokolliert.
"""

from __future__ import annotations

import base64
import logging
import os
import ssl
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from meldeassistent import __version__

logger = logging.getLogger(__name__)
for _name in ("httpx", "httpcore"):  # keine Adressen/Inhalte im Protokoll
    logging.getLogger(_name).setLevel(logging.WARNING)

TEST_BASIS = "https://test.demis.rki.de"
PRODUKTIV_BASIS = "https://demis.rki.de"
TEST_HOSTS = {"test.demis.rki.de", "localhost", "127.0.0.1"}
USER_AGENT = f"DEMIS-Meldeassistent/{__version__}"
FHIR_JSON = "application/fhir+json"


# ---- Fehlerklassen (Texte auf Deutsch, ohne Gesundheitsdaten und ohne Geheimnisse) ---------------------------
class DemisFehler(Exception):
    """Oberklasse. ``gesendet`` sagt, ob die Meldung DEMIS sicher NICHT erreicht hat (False) oder unklar ist (None)."""

    gesendet: bool | None = False


class DemisKonfigFehler(DemisFehler):
    """Die Einstellungen sind unvollständig oder unzulässig."""


class DemisZugangFehler(DemisFehler):
    """Token oder Zertifikat abgelehnt (401/403) oder Zertifikat nicht lesbar."""


class DemisNichtErreichbar(DemisFehler):
    """Keine Verbindung. Die Meldung wurde sicher nicht abgeschickt."""


class DemisWartung(DemisFehler):
    """DEMIS meldet 503 (Wartung). Später erneut senden."""


class DemisVersandUnklar(DemisFehler):
    """Verbindung brach nach dem Abschicken ab: Ob DEMIS die Meldung hat, ist unklar. Nicht blind wiederholen."""

    gesendet = None


# ---- Konfiguration -------------------------------------------------------------------------------------------
class DemisKonfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    umgebung: Literal["test", "produktiv"] = "test"
    basis_url: str = TEST_BASIS
    umgebungstyp: str = Field(default="prod-test", description="nur Testumgebung: dev | qs | prod-test")
    api_version: str = "v6"
    zertifikat: Path | None = Field(default=None, description=".p12-Datei der Klinik (außerhalb des Repositories)")
    zertifikat_passwort: str | None = Field(default=None, repr=False)
    benutzer: str | None = Field(default=None, description="Benutzername aus dem Zertifikat, z. B. test-hosp01")
    client_id: str | None = None
    client_secret: str | None = Field(default=None, repr=False)
    timeout_sekunden: float = 60

    @model_validator(mode="after")
    def _pruefe_ziel(self) -> "DemisKonfig":
        teile = urlsplit(self.basis_url)
        if teile.scheme != "https" and teile.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("DEMIS-Adresse muss mit https:// beginnen.")
        if self.umgebung == "test" and teile.hostname not in TEST_HOSTS:
            raise ValueError(
                f"Testbetrieb: Die DEMIS-Adresse muss die Testumgebung sein ({TEST_BASIS}). "
                "Für den Echtbetrieb ausdrücklich DEMIS_UMGEBUNG=produktiv setzen."
            )
        if self.umgebung == "produktiv" and self.basis_url.rstrip("/") != PRODUKTIV_BASIS:
            raise ValueError(f"Echtbetrieb: Die DEMIS-Adresse muss {PRODUKTIV_BASIS} sein.")
        if self.umgebungstyp not in ("dev", "qs", "prod-test"):
            raise ValueError("DEMIS_UMGEBUNGSTYP muss dev, qs oder prod-test sein.")
        return self

    @property
    def token_url(self) -> str:
        return f"{self.basis_url.rstrip('/')}/auth/realms/HOSPITAL/protocol/openid-connect/token"

    @property
    def meldung_url(self) -> str:
        basis = self.basis_url.rstrip("/")
        if self.umgebung == "test":
            basis += f"/{self.umgebungstyp}"
        return f"{basis}/notifications/disease/{self.api_version}/fhir/$process-notification"

    @property
    def beschreibung(self) -> str:
        """Kurztext für Oberfläche und Kommandozeile (ohne Geheimnisse)."""
        if self.umgebung == "test":
            return f"DEMIS-Testumgebung ({self.umgebungstyp}, {self.api_version})"
        return f"DEMIS ECHTBETRIEB ({self.api_version})"

    def fehlende_angaben(self) -> list[str]:
        fehlt = []
        if not self.zertifikat:
            fehlt.append("DEMIS_ZERTIFIKAT")
        elif not self.zertifikat.is_file():
            fehlt.append("DEMIS_ZERTIFIKAT (Datei nicht gefunden)")
        for name, wert in (("DEMIS_BENUTZER", self.benutzer), ("DEMIS_CLIENT_ID", self.client_id), ("DEMIS_CLIENT_SECRET", self.client_secret)):
            if not wert:
                fehlt.append(name)
        return fehlt

    @classmethod
    def aus_umgebung(cls, umgebung: dict[str, str] | None = None) -> "DemisKonfig":
        env = os.environ if umgebung is None else umgebung
        produktiv = env.get("DEMIS_UMGEBUNG", "test") == "produktiv"
        return cls(
            umgebung="produktiv" if produktiv else "test",
            basis_url=env.get("DEMIS_BASIS_URL") or (PRODUKTIV_BASIS if produktiv else TEST_BASIS),
            umgebungstyp=env.get("DEMIS_UMGEBUNGSTYP", "prod-test"),
            api_version=env.get("DEMIS_API_VERSION", "v6"),
            zertifikat=Path(env["DEMIS_ZERTIFIKAT"]) if env.get("DEMIS_ZERTIFIKAT") else None,
            zertifikat_passwort=_geheimnis(env, "DEMIS_ZERTIFIKAT_PASSWORT"),
            benutzer=env.get("DEMIS_BENUTZER") or None,
            client_id=env.get("DEMIS_CLIENT_ID") or None,
            client_secret=_geheimnis(env, "DEMIS_CLIENT_SECRET"),
            timeout_sekunden=float(env.get("DEMIS_TIMEOUT", "60")),
        )


def _geheimnis(env, name: str) -> str | None:
    """Wert aus NAME oder aus der Datei NAME_DATEI (empfohlen: Secret-Datei außerhalb des Repositories)."""
    if env.get(name):
        return env[name]
    if env.get(f"{name}_DATEI"):
        return Path(env[f"{name}_DATEI"]).read_text(encoding="utf-8").strip()
    return None


def versand_eingeschaltet(umgebung: dict[str, str] | None = None) -> bool:
    env = os.environ if umgebung is None else umgebung
    return env.get("DEMIS_VERSAND") == "1"


# ---- Zertifikat (mTLS) ---------------------------------------------------------------------------------------
def ssl_kontext_aus_p12(pfad: Path, passwort: str | None) -> ssl.SSLContext:
    """Lädt das .p12-Zertifikat in einen TLS-Kontext.

    Python kann PKCS#12 nicht direkt laden. Der Schlüssel wird deshalb nur verschlüsselt (mit demselben Passwort
    bzw. einem Zufallspasswort) in ein privates Temp-Verzeichnis geschrieben, geladen und sofort gelöscht.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs12

    try:
        schluessel, zert, kette = pkcs12.load_key_and_certificates(pfad.read_bytes(), passwort.encode() if passwort else None)
    except (OSError, ValueError) as fehler:
        raise DemisZugangFehler("Das DEMIS-Zertifikat konnte nicht gelesen werden (Datei oder Passwort falsch).") from fehler
    if schluessel is None or zert is None:
        raise DemisZugangFehler("Das DEMIS-Zertifikat enthält keinen Schlüssel oder kein Zertifikat.")
    temp_passwort = (passwort or base64.urlsafe_b64encode(os.urandom(24)).decode()).encode()
    kontext = ssl.create_default_context()
    with tempfile.TemporaryDirectory(prefix="demis-") as ordner:  # Rechte 0700
        zert_datei, schluessel_datei = Path(ordner, "zert.pem"), Path(ordner, "schluessel.pem")
        pem = zert.public_bytes(serialization.Encoding.PEM) + b"".join(k.public_bytes(serialization.Encoding.PEM) for k in kette or [])
        zert_datei.write_bytes(pem)
        schluessel_datei.write_bytes(
            schluessel.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(temp_passwort))
        )
        os.chmod(schluessel_datei, 0o600)
        kontext.load_cert_chain(zert_datei, schluessel_datei, password=temp_passwort)
    return kontext


# ---- Ergebnis ------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DemisHinweis:
    schwere: str  # "fehler" | "warnung" | "info"
    text: str
    ort: str | None = None


@dataclass(frozen=True)
class Quittung:
    """Was DEMIS nach erfolgreichem Empfang zurückgibt. Enthält keine Patientendaten außer im PDF."""

    meldungs_bundle_id: str | None  # ID des empfangenen Meldevorgangs (NotificationBundleId)
    gesundheitsamt: str | None  # Name des zuständigen Gesundheitsamts
    gesundheitsamt_kennung: str | None  # z. B. 1.14.5.11.
    pdf: bytes | None = field(default=None, repr=False)  # PDF-Quittung (enthält Meldungsdaten, Regel 5)
    hinweise: tuple[DemisHinweis, ...] = ()


class DemisAbgelehnt(DemisFehler):
    """DEMIS hat die Meldung geprüft und abgelehnt (422). Sie wurde NICHT angenommen."""

    def __init__(self, hinweise: list[DemisHinweis]):
        super().__init__("DEMIS hat die Meldung abgelehnt (Prüfung fehlgeschlagen).")
        self.hinweise = hinweise


def _hinweise(outcome: dict | None) -> list[DemisHinweis]:
    ergebnis = []
    for issue in (outcome or {}).get("issue", []):
        schwere = {"fatal": "fehler", "error": "fehler", "warning": "warnung"}.get(issue.get("severity"), "info")
        text = issue.get("diagnostics") or (issue.get("details") or {}).get("text") or issue.get("code") or "ohne Text"
        ort = ", ".join(issue.get("location") or issue.get("expression") or []) or None
        ergebnis.append(DemisHinweis(schwere, text, ort))
    return ergebnis


def lies_antwort(antwort: dict) -> Quittung:
    """Liest die ``Parameters``-Antwort von ``$process-notification`` (Profil ProcessNotificationResponseParameters)."""
    if antwort.get("resourceType") != "Parameters":
        raise DemisVersandUnklar("DEMIS hat mit Code 200, aber ohne erkennbare Quittung geantwortet. Bitte die IT informieren.")
    teile = {p.get("name"): p.get("resource") for p in antwort.get("parameter", [])}
    hinweise = tuple(_hinweise(teile.get("operationOutcome")))
    bundle = teile.get("bundle") or {}
    ressourcen = [e.get("resource", {}) for e in bundle.get("entry", [])]
    nach_ref = {f"{r.get('resourceType')}/{r.get('id')}": r for r in ressourcen}
    quittung = next((r for r in ressourcen if r.get("resourceType") == "Composition"), {})
    bundle_id = next(
        (x.get("valueIdentifier", {}).get("value") for x in quittung.get("extension", []) if x.get("url", "").endswith("/ReceivedNotificationBundle")),
        None,
    )
    amt, pdf = {}, None
    for abschnitt in quittung.get("section", []):
        ref = ((abschnitt.get("entry") or [{}])[0]).get("reference", "")
        ziel = nach_ref.get(ref) or nach_ref.get(ref.split("/fhir/", 1)[-1]) or {}
        if ziel.get("resourceType") == "Organization":
            amt = ziel
        elif ziel.get("resourceType") == "Binary" and ziel.get("contentType") == "application/pdf" and ziel.get("data"):
            pdf = base64.b64decode(ziel["data"])
    kennung = next((i.get("value") for i in amt.get("identifier", []) if i.get("system", "").endswith("/reportingSite")), None)
    return Quittung(bundle_id, amt.get("name"), kennung, pdf, hinweise)


# ---- Client --------------------------------------------------------------------------------------------------
class DemisClient:
    """Holt Tokens und sendet Meldungen. Ein Objekt pro Anwendung; threadsicher für den Token-Abruf."""

    def __init__(self, konfig: DemisKonfig, client: httpx.Client | None = None):
        self.konfig = konfig
        if client is None:
            fehlt = konfig.fehlende_angaben()
            if fehlt:
                raise DemisKonfigFehler("DEMIS-Versand ist eingeschaltet, aber es fehlen Einstellungen: " + ", ".join(fehlt))
            kontext = ssl_kontext_aus_p12(konfig.zertifikat, konfig.zertifikat_passwort)
            client = httpx.Client(verify=kontext, timeout=konfig.timeout_sekunden)
        self._http = client
        self._http.headers["User-Agent"] = USER_AGENT
        self._token: str | None = None
        self._gueltig_bis = 0.0
        self._sperre = threading.Lock()

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "DemisClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    # -- Token --
    def hole_token(self, erzwingen: bool = False) -> str:
        """Holt (oder wiederverwendet) ein Zugangstoken. Sendet KEINE Meldung, eignet sich als Verbindungstest."""
        with self._sperre:
            if self._token and not erzwingen and time.monotonic() < self._gueltig_bis:
                return self._token
            daten = {"grant_type": "password", "client_id": self.konfig.client_id or "", "client_secret": self.konfig.client_secret or "", "username": self.konfig.benutzer or ""}
            try:
                antwort = self._http.post(self.konfig.token_url, data=daten, headers={"Accept": "application/json"})
            except httpx.HTTPError as fehler:
                raise DemisNichtErreichbar(f"DEMIS ist nicht erreichbar ({type(fehler).__name__}). Netzwerk/Firewall prüfen.") from None
            if antwort.status_code in (400, 401, 403):
                raise DemisZugangFehler(
                    f"DEMIS hat die Anmeldung abgelehnt (Code {antwort.status_code}). Zertifikat, Benutzername, Client-ID oder Client-Secret prüfen."
                )
            if antwort.status_code == 503:
                raise DemisWartung("DEMIS ist im Wartungsmodus. Bitte später erneut versuchen.")
            if antwort.status_code != 200:
                raise DemisNichtErreichbar(f"Unerwartete Antwort beim Token-Abruf (Code {antwort.status_code}).")
            try:
                inhalt = antwort.json()
                token = inhalt["access_token"]
            except (ValueError, KeyError):
                raise DemisNichtErreichbar("Die Token-Antwort von DEMIS war unlesbar.") from None
            self._token = token
            self._gueltig_bis = time.monotonic() + max(0, int(inhalt.get("expires_in", 60)) - 30)
            return token

    # -- Senden --
    def sende(self, bundle: dict) -> Quittung:
        """Sendet eine Meldung GENAU EINMAL. Wiederholt nie selbst.

        Fehler, bei denen DEMIS die Meldung sicher nicht hat: DemisNichtErreichbar, DemisZugangFehler, DemisWartung,
        DemisAbgelehnt. Bei DemisVersandUnklar ist offen, ob sie angekommen ist.
        """
        token = self.hole_token()
        kopf = {"Authorization": f"Bearer {token}", "Content-Type": f"{FHIR_JSON}; charset=utf-8", "Accept": FHIR_JSON}
        try:
            antwort = self._http.post(self.konfig.meldung_url, json=bundle, headers=kopf)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError) as fehler:
            raise DemisNichtErreichbar(f"DEMIS ist nicht erreichbar ({type(fehler).__name__}). Die Meldung wurde nicht gesendet.") from None
        except httpx.HTTPError as fehler:
            raise DemisVersandUnklar(
                f"Die Verbindung zu DEMIS brach nach dem Abschicken ab ({type(fehler).__name__}). Ob die Meldung angekommen ist, ist unklar. "
                "Bitte NICHT erneut senden, sondern die IT bitten, den Eingang bei DEMIS zu prüfen."
            ) from None
        code = antwort.status_code
        if code == 200:
            try:
                return lies_antwort(antwort.json())
            except ValueError:
                raise DemisVersandUnklar("DEMIS hat den Empfang bestätigt (Code 200), die Quittung war aber unlesbar.") from None
        outcome = _outcome_aus(antwort)
        if code in (400, 422):
            raise DemisAbgelehnt(_hinweise(outcome) or [DemisHinweis("fehler", f"Code {code} ohne Begründung")])
        if code in (401, 403):
            self._token = None
            raise DemisZugangFehler(f"DEMIS hat den Zugang abgelehnt (Code {code}). Zertifikat oder Token ungültig. Die Meldung wurde nicht angenommen.")
        if code == 503:
            raise DemisWartung("DEMIS ist im Wartungsmodus (Code 503). Die Meldung wurde nicht angenommen. Bitte später erneut freigeben.")
        if code >= 500:
            raise DemisVersandUnklar(f"DEMIS meldet einen Serverfehler (Code {code}). Ob die Meldung angenommen wurde, ist unklar. Bitte die IT informieren.")
        raise DemisNichtErreichbar(f"Unerwartete Antwort von DEMIS (Code {code}). Die Meldung wurde nicht angenommen.")


def _outcome_aus(antwort: httpx.Response) -> dict | None:
    try:
        inhalt = antwort.json()
    except ValueError:
        return None
    if inhalt.get("resourceType") == "OperationOutcome":
        return inhalt
    if inhalt.get("resourceType") == "Parameters":
        return next((p.get("resource") for p in inhalt.get("parameter", []) if p.get("name") == "operationOutcome"), None)
    return None


def erzeuge_demis_client(umgebung: dict[str, str] | None = None) -> DemisClient | None:
    """Gibt einen Client zurück, wenn der Versand eingeschaltet ist (DEMIS_VERSAND=1), sonst None."""
    if not versand_eingeschaltet(umgebung):
        return None
    return DemisClient(DemisKonfig.aus_umgebung(umgebung))
