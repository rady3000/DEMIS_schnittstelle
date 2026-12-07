"""Die Web-Anwendung (FastAPI + Jinja2 + HTMX), serverseitig gerendert.

Sicherheit (siehe PLAN.md / DATENSCHUTZ.md):
- Anmeldung mit serverseitiger Sitzung (Cookie enthält nur eine zufällige ID, HttpOnly, SameSite=Strict).
  Zeitüberschreitung bei Inaktivität, Sperre nach mehreren Fehlversuchen. Später LDAP/AD statt Test-Anmeldung.
- CSRF-Schutz auf allen ändernden Anfragen, strikte Content-Security-Policy, keine externen Ressourcen.
- Fälle werden in Adressen nur über zufällige Kennungen angesprochen (nie KIS-IDs): Zugriffsprotokolle des
  Servers enthalten damit keine Patientenbezüge.
- Entwürfe nur im Arbeitsspeicher; nach Freigabe/Verwerfen/Zeitablauf gelöscht (Regel 5).
- Versand an DEMIS (Phase 5) nur, wenn ein DemisClient übergeben wird (DEMIS_VERSAND=1). Ohne ihn speichert
  "Freigeben" nur den Audit-Eintrag. Jede Meldung wird höchstens einmal automatisch gesendet; bei unklarem Ausgang
  ist ein erneuter Versand nur nach ausdrücklicher Bestätigung möglich.
- Die PDF-Quittung von DEMIS bleibt nur im Arbeitsspeicher (bis zum Herunterladen bzw. Zeitablauf, Regel 5).
- Landesmeldung Sachsen (Phase 6): Formular-PDF und Datensatz werden im Arbeitsspeicher erzeugt und einmalig zum
  Herunterladen angeboten; optional zusätzlich im Übergabeordner abgelegt (SACHSEN_ABLAGE).
"""

from __future__ import annotations

import hmac
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from meldeassistent.audit import Audit
from meldeassistent.demis.angaben import UNTERSTUETZTE_KUERZEL, Melder, MelderKonfig
from meldeassistent.demis.client import DemisAbgelehnt, DemisClient, DemisFehler, DemisVersandUnklar, Quittung
from meldeassistent.demis.mapper import MeldungNichtMoeglich, erzeuge_meldung
from meldeassistent.demis.meldung import pruefe_meldung
from meldeassistent.demis.pakete import DemisPakete
from meldeassistent.demis.validator import FhirValidator, ValidatorFehler
from meldeassistent.kis.schnittstelle import KisAdapter, KisFehler
from meldeassistent.regelwerk import KEINE_MELDUNG, Bewertung, Meldeweg, bewerte_alle
from meldeassistent.sachsen import modell as landesmodell
from meldeassistent.sachsen.datensatz import als_json, erzeuge_datensatz
from meldeassistent.sachsen.formular import wende_formular_an as landes_formular_an
from meldeassistent.sachsen.modell import pruefe as pruefe_landesmeldung
from meldeassistent.sachsen.pdf import VorlageFehlt, erzeuge_pdf
from meldeassistent.sachsen.uebermittlung import Herunterladen, Paket, Uebermittler, UebermittlungFehler
from meldeassistent.sachsen.vorbelegung import vorbelegung as landes_vorbelegung

from . import anzeige
from .entwurf import (
    AUTOMATISCH,
    NICHT_UNTERSTUETZT_JA,
    Entwurf,
    LandesEntwurf,
    bestaetige,
    bewerte_entwurf,
    neuer_entwurf,
    wende_formular_an,
)
from .vorschau import vorschau_aus_bundle

HIER = Path(__file__).resolve().parent
logger = logging.getLogger("meldeassistent.web")
ZEITUNG = re.compile(r"^(allgemein|spezifisch)\.[A-Za-z0-9]+$")
WEG_NAMEN = {
    Meldeweg.DEMIS: "DEMIS",
    Meldeweg.SACHSEN: "Landesmeldung Sachsen",
    Meldeweg.KLAERUNG: "Klärung nötig",
    Meldeweg.KEINER: "nicht meldepflichtig",
}


@dataclass
class Einstellungen:
    benutzer: dict[str, str]  # Anmeldename -> Passwort (NUR Testbetrieb; später LDAP/AD)
    melder: Melder
    konfig: MelderKonfig
    testbetrieb: bool = True
    cookie_sicher: bool = False  # True, sobald die Anwendung über HTTPS ausgeliefert wird
    leerlauf_s: int = 1800
    max_versuche: int = 5
    sperre_s: int = 300
    liste_tage: int = 30
    gesundheitsamt: tuple[str, ...] = ()  # Empfänger der Landesmeldung (SACHSEN_GESUNDHEITSAMT)


@dataclass
class FallRef:
    kis_fall_id: str
    bewertung: Bewertung


@dataclass
class Sitzung:
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    benutzer: str | None = None
    faelle: dict[str, FallRef] = field(default_factory=dict)  # Kennung -> Fall
    kennung_je_fall: dict[tuple[str, str], str] = field(default_factory=dict)  # (KIS-Fall, Regel) -> Kennung (stabil in der Sitzung)
    weg_gewechselt: set[tuple[str, str]] = field(default_factory=set)  # (KIS-Fall, Regel): Ärztin/Arzt hat den Meldeweg umgestellt
    zuletzt: float = field(default_factory=time.monotonic)


@dataclass
class GespeicherteDatei:
    """Eine Datei zum einmaligen Herunterladen (DEMIS-Quittung, Landesmeldung). Nur im Arbeitsspeicher."""

    benutzer: str
    inhalt: bytes = field(repr=False)
    medientyp: str = "application/pdf"
    dateiname: str = "DEMIS-Quittung.pdf"
    zeit: float = field(default_factory=time.monotonic)


def getauscht(b: Bewertung) -> Bewertung:
    """Die Alternative wird zum gewählten Weg (z. B. CDI: Sachsen <-> DEMIS schwere Verlaufsform)."""
    assert b.alternative is not None
    return replace(b.alternative, alternative=replace(b, alternative=None))


class Zustand:
    def __init__(
        self, kis: KisAdapter, validator: FhirValidator | None, pakete: DemisPakete, audit: Audit, einstellungen: Einstellungen,
        uhr: Callable[[], datetime], demis: DemisClient | None = None, uebermittler: Uebermittler | None = None,
    ):
        self.kis, self.validator, self.pakete, self.audit, self.e, self.uhr, self.demis = kis, validator, pakete, audit, einstellungen, uhr, demis
        self.uebermittler: Uebermittler = uebermittler or Herunterladen()
        self.sitzungen: dict[str, Sitzung] = {}
        self.entwuerfe: dict[tuple[str, str, str], Entwurf] = {}  # (Benutzer, KIS-Fall, Regel) -> Entwurf
        self.landesentwuerfe: dict[tuple[str, str, str], LandesEntwurf] = {}  # (Benutzer, KIS-Fall, Regel) -> Entwurf
        self.fehlversuche: dict[str, list[float]] = {}
        self.dateien: dict[str, GespeicherteDatei] = {}  # zufällige Kennung -> Datei (nur Arbeitsspeicher)
        self.versand_sperre = threading.Lock()

    def aufraeumen(self) -> None:
        jetzt = time.monotonic()
        for sid in [s for s, v in self.sitzungen.items() if jetzt - v.zuletzt > self.e.leerlauf_s]:
            del self.sitzungen[sid]
        for ablage in (self.entwuerfe, self.landesentwuerfe):
            for k in [k for k, v in ablage.items() if jetzt - v.zuletzt > self.e.leerlauf_s and not v.im_versand]:
                del ablage[k]
        for k in [k for k, v in self.dateien.items() if jetzt - v.zeit > self.e.leerlauf_s]:
            del self.dateien[k]


def erzeuge_app(
    kis: KisAdapter,
    validator: FhirValidator | None,
    pakete: DemisPakete,
    audit: Audit,
    einstellungen: Einstellungen,
    uhr: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    demis: DemisClient | None = None,
    uebermittler: Uebermittler | None = None,
) -> FastAPI:
    zustand = Zustand(kis, validator, pakete, audit, einstellungen, uhr, demis, uebermittler)
    versand_ziel = demis.konfig.beschreibung if demis else None
    kim_ziel = zustand.uebermittler.ziel if zustand.uebermittler.sendet else None
    app = FastAPI(title="DEMIS-Meldeassistent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.zustand = zustand
    vorlagen = Jinja2Templates(directory=str(HIER / "templates"))
    vorlagen.env.filters["datum"] = anzeige.datum_de
    vorlagen.env.globals.update(
        option_text=anzeige.option_text, ist_ja_nein=anzeige.ist_ja_nein, WEG_NAMEN=WEG_NAMEN, Meldeweg=Meldeweg, L=landesmodell,
        UNTERSTUETZTE_KUERZEL=UNTERSTUETZTE_KUERZEL,
    )
    app.mount("/static", StaticFiles(directory=str(HIER / "static")), name="static")

    # ---- Sitzung -------------------------------------------------------------------------------
    def hole_sitzung(request: Request) -> tuple[str, Sitzung]:
        zustand.aufraeumen()
        sid = request.cookies.get("sid")
        if sid and sid in zustand.sitzungen:
            s = zustand.sitzungen[sid]
            s.zuletzt = time.monotonic()
            return sid, s
        sid = secrets.token_urlsafe(32)
        zustand.sitzungen[sid] = Sitzung()
        return sid, zustand.sitzungen[sid]

    def setze_cookie(antwort: Response, sid: str) -> Response:
        antwort.set_cookie("sid", sid, httponly=True, samesite="strict", secure=einstellungen.cookie_sicher, max_age=None, path="/")
        return antwort

    def csrf_pruefen(sitzung: Sitzung, request: Request, formularwert: str | None) -> bool:
        gegeben = request.headers.get("x-csrf-token") or formularwert or ""
        return hmac.compare_digest(gegeben, sitzung.csrf)

    def seite(request: Request, name: str, sitzung: Sitzung, sid: str, status: int = 200, **kontext) -> Response:
        antwort = vorlagen.TemplateResponse(
            request, name,
            {
                "csrf": sitzung.csrf, "benutzer": sitzung.benutzer, "testbetrieb": einstellungen.testbetrieb, "versand_ziel": versand_ziel,
                "kim_ziel": kim_ziel, **kontext,
            },
            status_code=status,
        )
        return setze_cookie(antwort, sid)

    def weiterleitung(request: Request, ziel: str, sid: str) -> Response:
        if request.headers.get("hx-request"):  # HTMX: ganze Seite wechseln
            antwort: Response = Response(status_code=204, headers={"HX-Redirect": ziel})
        else:
            antwort = RedirectResponse(ziel, status_code=303)
        return setze_cookie(antwort, sid)

    def geschuetzt(request: Request):
        sid, sitzung = hole_sitzung(request)
        if sitzung.benutzer is None:
            return sid, sitzung, weiterleitung(request, "/anmelden", sid)
        return sid, sitzung, None

    def schluessel(sitzung: Sitzung, ref: FallRef) -> tuple[str, str, str]:
        return (sitzung.benutzer, ref.kis_fall_id, ref.bewertung.regel)

    def fall_laden(sitzung: Sitzung, token: str):
        ref = sitzung.faelle.get(token)
        if ref is None:
            return None, None, None
        fall = zustand.kis.lade_fall(ref.kis_fall_id)
        return ref, fall, zustand.entwuerfe.get(schluessel(sitzung, ref))

    def datei_anbieten(benutzer: str, inhalt: bytes, medientyp: str, dateiname: str) -> str:
        kennung = secrets.token_urlsafe(18)
        zustand.dateien[kennung] = GespeicherteDatei(benutzer, inhalt, medientyp, dateiname)
        return kennung

    def fehlerseite(request, sitzung, sid, text: str, status: int = 500):
        return seite(request, "fehler.html", sitzung, sid, status, text=text)

    # ---- Sicherheits-Header und Protokoll --------------------------------------------------------
    @app.middleware("http")
    async def sicherheit(request: Request, call_next):
        start = time.monotonic()
        antwort = await call_next(request)
        antwort.headers["Cache-Control"] = "no-store"
        antwort.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        antwort.headers["X-Content-Type-Options"] = "nosniff"
        antwort.headers["Referrer-Policy"] = "no-referrer"
        antwort.headers["X-Frame-Options"] = "DENY"
        route = request.scope.get("route")
        # Muster statt echter Adresse: keine Fall-Kennungen im Protokoll
        logger.info("%s %s -> %s (%d ms)", request.method, getattr(route, "path", "?"), antwort.status_code, (time.monotonic() - start) * 1000)
        return antwort

    # ---- Anmeldung -------------------------------------------------------------------------------
    @app.get("/anmelden", response_class=HTMLResponse)
    def anmelden_seite(request: Request):
        sid, sitzung = hole_sitzung(request)
        if sitzung.benutzer:
            return weiterleitung(request, "/", sid)
        return seite(request, "anmelden.html", sitzung, sid, fehler=None)

    @app.post("/anmelden")
    def anmelden(request: Request, benutzer: str = Form(""), passwort: str = Form(""), csrf: str = Form("")):
        sid, sitzung = hole_sitzung(request)
        if not csrf_pruefen(sitzung, request, csrf):
            return seite(request, "anmelden.html", sitzung, sid, 403, fehler="Die Sitzung ist abgelaufen. Bitte erneut versuchen.")
        jetzt = time.monotonic()
        versuche = [t for t in zustand.fehlversuche.get(benutzer, []) if jetzt - t < einstellungen.sperre_s]
        if len(versuche) >= einstellungen.max_versuche:
            return seite(request, "anmelden.html", sitzung, sid, 429, fehler="Zu viele Fehlversuche. Bitte in einigen Minuten erneut versuchen.")
        erwartet = einstellungen.benutzer.get(benutzer)
        # immer vergleichen (auch bei unbekanntem Benutzer), damit die Antwortzeit nichts verrät
        ok = hmac.compare_digest(passwort.encode(), (erwartet or secrets.token_urlsafe(8)).encode()) and erwartet is not None
        if not ok:
            zustand.fehlversuche[benutzer] = versuche + [jetzt]
            zustand.audit.schreibe("-", benutzer[:40], "-", "anmeldung_fehlgeschlagen", zustand.uhr())
            return seite(request, "anmelden.html", sitzung, sid, 401, fehler="Benutzername oder Passwort stimmt nicht.")
        zustand.fehlversuche.pop(benutzer, None)
        del zustand.sitzungen[sid]  # neue Sitzungs-ID nach der Anmeldung (verhindert Session-Fixation)
        neue_sid = secrets.token_urlsafe(32)
        zustand.sitzungen[neue_sid] = Sitzung(benutzer=benutzer)
        zustand.audit.schreibe("-", benutzer, "-", "angemeldet", zustand.uhr())
        return weiterleitung(request, "/", neue_sid)

    @app.post("/abmelden")
    def abmelden(request: Request, csrf: str = Form("")):
        sid, sitzung = hole_sitzung(request)
        if not csrf_pruefen(sitzung, request, csrf):
            return Response(status_code=403)
        zustand.sitzungen.pop(sid, None)
        return weiterleitung(request, "/anmelden", secrets.token_urlsafe(8))

    # ---- Arbeitsliste ----------------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def arbeitsliste(request: Request, alle: int = 0):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        try:
            uebersicht = zustand.kis.liste_faelle(seit=zustand.uhr().date() - timedelta(days=einstellungen.liste_tage))
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        zeilen = []
        anzahl_nicht = 0
        for z in uebersicht:
            treffer = bewerte_alle(z, uebersicht)
            if not treffer:
                anzahl_nicht += 1
                if not alle:
                    continue
                treffer = [KEINE_MELDUNG]
            for b in treffer:
                if (z.kis_fall_id, b.regel) in sitzung.weg_gewechselt and b.alternative:
                    b = getauscht(b)
                # Zufällige, nicht aus der KIS-ID ableitbare Kennung je Meldung; bleibt in der Sitzung gleich, damit offene
                # Meldebögen gültig bleiben, wenn die Liste in einem zweiten Tab neu geladen wird
                token = sitzung.kennung_je_fall.setdefault((z.kis_fall_id, b.regel), secrets.token_urlsafe(9))
                ref = FallRef(z.kis_fall_id, b)
                sitzung.faelle[token] = ref
                offen = schluessel(sitzung, ref) in (zustand.landesentwuerfe if b.weg is Meldeweg.SACHSEN else zustand.entwuerfe)
                zeilen.append({"z": z, "b": b, "token": token, "entwurf": offen})
        # meldepflichtige zuerst, dann laufende, dann neueste Aufnahme
        zeilen.sort(key=lambda r: (not r["b"].meldepflichtig, not r["z"].laufend, -(r["z"].aufnahme.timestamp() if r["z"].aufnahme else 0)))
        return seite(
            request, "liste.html", sitzung, sid, zeilen=zeilen, alle=bool(alle), heute=zustand.uhr().date(),
            anzahl_nicht=anzahl_nicht, alter=anzeige.alter_jahre,
        )

    # ---- Meldebogen ------------------------------------------------------------------------------
    def bogen_kontext(sitzung: Sitzung, token: str, ref: FallRef, fall, entwurf: Entwurf, nur_fragment: bool = False) -> dict:
        stand = bewerte_entwurf(entwurf, fall, einstellungen.melder, einstellungen.konfig, pakete, zustand.uhr())
        feld_status = {}
        for o in stand.fehler:
            feld_status[o.feld] = "fehler"
        for o in stand.offen:
            feld_status.setdefault(o.feld, "offen")
        a = entwurf.angaben
        impf_optionen = ()
        if a.kuerzel:
            impf_optionen = tuple(k for k in (pakete.wertemenge(f"https://demis.rki.de/fhir/ValueSet/vaccine{a.kuerzel}").konzepte or ()) if k.code not in ("NASK", "ASKU"))
        symptom_optionen = tuple(pakete.wertemenge("https://demis.rki.de/fhir/ValueSet/evidenceMSVD").konzepte or ()) if a.kuerzel == "MSVD" else ()
        return dict(
            token=token, ref=ref, fall=fall, entwurf=entwurf, a=a, stand=stand, feld_status=feld_status,
            herkunft=a.herkunft, AUTOMATISCH=AUTOMATISCH, NICHT_UNTERSTUETZT_JA=NICHT_UNTERSTUETZT_JA,
            impf_optionen=impf_optionen, symptom_optionen=symptom_optionen, alter=anzeige.alter_jahre, heute=zustand.uhr().date(),
        )

    @app.get("/fall/{token}", response_class=HTMLResponse)
    def meldebogen(request: Request, token: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        try:
            ref, fall, entwurf = fall_laden(sitzung, token)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        if ref is None:
            return weiterleitung(request, "/", sid)
        b = ref.bewertung
        if b.weg is Meldeweg.SACHSEN:
            return landesbogen_zeigen(request, sitzung, sid, token, ref, fall)
        if b.weg is not Meldeweg.DEMIS or b.kuerzel not in UNTERSTUETZTE_KUERZEL:
            return seite(request, "kein_demis.html", sitzung, sid, token=token, ref=ref, fall=fall, alter=anzeige.alter_jahre, heute=zustand.uhr().date())
        if entwurf is None:
            entwurf = neuer_entwurf(fall, b.kuerzel, einstellungen.konfig, ref.kis_fall_id)
            zustand.entwuerfe[schluessel(sitzung, ref)] = entwurf
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "geoeffnet", zustand.uhr())
        return seite(request, "bogen.html", sitzung, sid, **bogen_kontext(sitzung, token, ref, fall, entwurf))

    @app.post("/fall/{token}/bogen", response_class=HTMLResponse)
    async def bogen_aktualisieren(request: Request, token: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        formular = await request.form()
        if not csrf_pruefen(sitzung, request, formular.get("csrf")):
            return Response(status_code=403)
        try:
            ref, fall, entwurf = fall_laden(sitzung, token)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        if ref is None or entwurf is None:
            return weiterleitung(request, "/", sid)
        daten: dict[str, list[str]] = {}
        for schluessel in formular.keys():
            daten[schluessel] = [str(w) for w in formular.getlist(schluessel)]
        wende_formular_an(entwurf, daten, pakete)
        return seite(request, "_bogen.html", sitzung, sid, **bogen_kontext(sitzung, token, ref, fall, entwurf))

    @app.post("/fall/{token}/bestaetigen/{schluessel}", response_class=HTMLResponse)
    async def vorschlag_bestaetigen(request: Request, token: str, schluessel: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        formular = await request.form()
        if not csrf_pruefen(sitzung, request, formular.get("csrf")) or not ZEITUNG.match(schluessel):
            return Response(status_code=403)
        try:
            ref, fall, entwurf = fall_laden(sitzung, token)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        if ref is None or entwurf is None:
            return weiterleitung(request, "/", sid)
        bestaetige(entwurf, schluessel)
        return seite(request, "_bogen.html", sitzung, sid, **bogen_kontext(sitzung, token, ref, fall, entwurf))

    # ---- Vorschau, Freigabe, Verwerfen -----------------------------------------------------------
    def volle_pruefung(fall, entwurf: Entwurf, sitzung: Sitzung):
        stand = bewerte_entwurf(entwurf, fall, einstellungen.melder, einstellungen.konfig, pakete, zustand.uhr())
        if not stand.bereit:
            return stand, None, None
        if zustand.validator is None:
            raise ValidatorFehler("Der Meldungsprüfer ist nicht eingerichtet. Bitte die IT informieren.")
        return stand, pruefe_meldung(stand.bundle, zustand.validator, pakete, streng=True), stand.bundle

    @app.get("/fall/{token}/vorschau", response_class=HTMLResponse)
    def vorschau(request: Request, token: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        try:
            ref, fall, entwurf = fall_laden(sitzung, token)
            if ref is None or entwurf is None:
                return weiterleitung(request, "/", sid)
            stand, ergebnis, bundle = volle_pruefung(fall, entwurf, sitzung)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        except ValidatorFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 503)
        if ergebnis is None:
            return weiterleitung(request, f"/fall/{token}", sid)
        abschnitte = vorschau_aus_bundle(bundle, pakete) if ergebnis.ok else {}
        return seite(request, "vorschau.html", sitzung, sid, token=token, ref=ref, ergebnis=ergebnis, abschnitte=abschnitte, entwurf=entwurf)

    @app.post("/fall/{token}/freigeben", response_class=HTMLResponse)
    def freigeben(request: Request, token: str, csrf: str = Form(""), trotz_unklar: str = Form("")):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        if not csrf_pruefen(sitzung, request, csrf):
            return Response(status_code=403)
        try:
            ref, fall, entwurf = fall_laden(sitzung, token)
            if ref is None or entwurf is None:
                return weiterleitung(request, "/", sid)
            stand, ergebnis, bundle = volle_pruefung(fall, entwurf, sitzung)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        except ValidatorFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 503)
        if ergebnis is None or not ergebnis.vollstaendig:
            return weiterleitung(request, f"/fall/{token}", sid)
        eschluessel = schluessel(sitzung, ref)
        dauer = entwurf.dauer_s()
        if zustand.demis is None:
            # Versand nicht eingeschaltet (DEMIS_VERSAND fehlt): nur Freigabe dokumentieren
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "freigegeben_ohne_versand", zustand.uhr(), dauer)
            del zustand.entwuerfe[eschluessel]
            return seite(request, "fertig.html", sitzung, sid, dauer=dauer, vorgang=entwurf.vorgang, quittung=None, quittung_id=None)

        # ---- Versand an DEMIS: höchstens einmal gleichzeitig, nie automatisch wiederholt ----
        with zustand.versand_sperre:
            if entwurf.im_versand:
                return fehlerseite(request, sitzung, sid, "Diese Meldung wird gerade gesendet. Bitte nicht doppelt freigeben.", 409)
            if entwurf.versand_unklar and trotz_unklar != "ja":
                return seite(request, "versand_fehler.html", sitzung, sid, 409, token=token, art="unklar", text=None, hinweise=[])
            entwurf.im_versand = True
        zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "versand_gestartet", zustand.uhr(), dauer)
        try:
            quittung: Quittung = zustand.demis.sende(bundle)
        except DemisAbgelehnt as fehler:
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "von_demis_abgelehnt", zustand.uhr())
            return seite(request, "versand_fehler.html", sitzung, sid, 422, token=token, art="abgelehnt", text=str(fehler), hinweise=fehler.hinweise)
        except DemisVersandUnklar as fehler:
            entwurf.versand_unklar = True
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "versand_unklar", zustand.uhr())
            return seite(request, "versand_fehler.html", sitzung, sid, 502, token=token, art="unklar", text=str(fehler), hinweise=[])
        except DemisFehler as fehler:
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "versand_fehlgeschlagen", zustand.uhr())
            return seite(request, "versand_fehler.html", sitzung, sid, 502, token=token, art="nicht_gesendet", text=str(fehler), hinweise=[])
        finally:
            entwurf.im_versand = False
        zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "demis", "gesendet", zustand.uhr(), dauer, demis_id=quittung.meldungs_bundle_id)
        zustand.entwuerfe.pop(eschluessel, None)
        quittung_id = None
        if quittung.pdf:
            quittung_id = datei_anbieten(sitzung.benutzer, quittung.pdf, "application/pdf", "DEMIS-Quittung.pdf")
        return seite(request, "fertig.html", sitzung, sid, dauer=dauer, vorgang=entwurf.vorgang, quittung=quittung, quittung_id=quittung_id)

    @app.get("/quittung/{kennung}")
    @app.get("/datei/{kennung}")
    def datei_herunterladen(request: Request, kennung: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        d = zustand.dateien.get(kennung)
        if d is None or d.benutzer != sitzung.benutzer:
            return fehlerseite(request, sitzung, sid, "Die Datei ist nicht mehr verfügbar (bereits heruntergeladen oder abgelaufen).", 404)
        del zustand.dateien[kennung]  # nur einmal abrufbar, danach aus dem Arbeitsspeicher gelöscht
        antwort = Response(d.inhalt, media_type=d.medientyp, headers={"Content-Disposition": f'attachment; filename="{d.dateiname}"'})
        return setze_cookie(antwort, sid)

    @app.post("/fall/{token}/verwerfen")
    def verwerfen(request: Request, token: str, csrf: str = Form("")):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        if not csrf_pruefen(sitzung, request, csrf):
            return Response(status_code=403)
        ref = sitzung.faelle.get(token)
        if ref:
            e = zustand.entwuerfe.pop(schluessel(sitzung, ref), None)
            if e:
                zustand.audit.schreibe(e.vorgang, sitzung.benutzer, "demis", "verworfen", zustand.uhr(), e.dauer_s())
            le = zustand.landesentwuerfe.pop(schluessel(sitzung, ref), None)
            if le:
                zustand.audit.schreibe(le.vorgang, sitzung.benutzer, "sachsen", "verworfen", zustand.uhr(), le.dauer_s())
        return weiterleitung(request, "/", sid)

    # ---- Meldeweg umstellen (z. B. CDI: schwere Verlaufsform per DEMIS <-> Landesmeldung) ----------------
    @app.post("/fall/{token}/weg")
    def weg_wechseln(request: Request, token: str, csrf: str = Form("")):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        if not csrf_pruefen(sitzung, request, csrf):
            return Response(status_code=403)
        ref = sitzung.faelle.get(token)
        if ref is None or ref.bewertung.alternative is None:
            return weiterleitung(request, "/", sid)
        alt = ref.bewertung
        ref.bewertung = getauscht(alt)
        sitzung.weg_gewechselt ^= {(ref.kis_fall_id, alt.regel)}
        zustand.audit.schreibe("-", sitzung.benutzer, ref.bewertung.weg.value, "meldeweg_gewechselt", zustand.uhr())
        return weiterleitung(request, f"/fall/{token}", sid)

    # ---- Landesmeldung Sachsen (Phase 6) ---------------------------------------------------------------
    def landesentwurf_holen(sitzung: Sitzung, ref: FallRef, fall) -> LandesEntwurf:
        k = schluessel(sitzung, ref)
        entwurf = zustand.landesentwuerfe.get(k)
        if entwurf is None:
            meldung, kis_felder = landes_vorbelegung(
                fall, ref.bewertung, einstellungen.konfig, einstellungen.melder, einstellungen.gesundheitsamt, zustand.uhr().date(),
            )
            entwurf = LandesEntwurf(ref.kis_fall_id, meldung, kis_felder)
            zustand.landesentwuerfe[k] = entwurf
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", "geoeffnet", zustand.uhr())
        return entwurf

    def landes_kontext(token: str, ref: FallRef, fall, entwurf: LandesEntwurf) -> dict:
        punkte = pruefe_landesmeldung(entwurf.meldung, zustand.uhr().date())
        fehler = [p for p in punkte if p.art == "fehler"]
        for feld in entwurf.ungueltig:
            name = landesmodell.DATUMSFELDER.get(feld) or ("Anzahl der Impfungen" if feld == "impfungen_anzahl" else feld)
            fehler.insert(0, landesmodell.Pruefpunkt(feld, f"{name}: Eingabe nicht verstanden (bitte TT.MM.JJJJ bzw. eine Zahl).", "fehler"))
        status = {p.feld: p.art for p in punkte if p.art == "offen"} | {p.feld: "fehler" for p in fehler}
        return dict(
            token=token, ref=ref, fall=fall, entwurf=entwurf, m=entwurf.meldung, fehler=fehler,
            offen=[p for p in punkte if p.art == "offen"], feldstatus=status, bereit=not fehler, alter=anzeige.alter_jahre,
            heute=zustand.uhr().date(), uebermittlung=zustand.uebermittler.beschreibung,
        )

    def landesbogen_zeigen(request, sitzung, sid, token, ref, fall, status_code: int = 200):
        entwurf = landesentwurf_holen(sitzung, ref, fall)
        return seite(request, "sachsen.html", sitzung, sid, status_code, **landes_kontext(token, ref, fall, entwurf))

    def landes_laden(sitzung: Sitzung, token: str):
        ref = sitzung.faelle.get(token)
        if ref is None or ref.bewertung.weg is not Meldeweg.SACHSEN:
            return None, None, None
        return ref, zustand.kis.lade_fall(ref.kis_fall_id), zustand.landesentwuerfe.get(schluessel(sitzung, ref))

    @app.post("/fall/{token}/sachsen", response_class=HTMLResponse)
    async def landesbogen_speichern(request: Request, token: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        formular = await request.form()
        if not csrf_pruefen(sitzung, request, formular.get("csrf")):
            return Response(status_code=403)
        try:
            ref, fall, entwurf = landes_laden(sitzung, token)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        if ref is None or entwurf is None:
            return weiterleitung(request, "/", sid)
        daten = {k: [str(w) for w in formular.getlist(k)] for k in formular.keys() if k != "csrf"}
        entwurf.uebernimm(*landes_formular_an(entwurf.meldung, daten))
        kontext = landes_kontext(token, ref, fall, entwurf)
        if formular.get("aktion") == "vorschau":
            if kontext["bereit"]:
                return weiterleitung(request, f"/fall/{token}/sachsen/vorschau", sid)
            return seite(request, "sachsen.html", sitzung, sid, 422, **kontext)
        return seite(request, "sachsen.html", sitzung, sid, **kontext, gespeichert=True)

    @app.get("/fall/{token}/sachsen/vorschau", response_class=HTMLResponse)
    def landes_vorschau(request: Request, token: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        try:
            ref, fall, entwurf = landes_laden(sitzung, token)
        except KisFehler as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 502)
        if ref is None or entwurf is None:
            return weiterleitung(request, "/", sid)
        kontext = landes_kontext(token, ref, fall, entwurf)
        if not kontext["bereit"]:
            return weiterleitung(request, f"/fall/{token}", sid)
        return seite(request, "sachsen_vorschau.html", sitzung, sid, **kontext)

    @app.get("/fall/{token}/sachsen/entwurf.pdf")
    def landes_entwurf_pdf(request: Request, token: str):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        ref = sitzung.faelle.get(token)
        entwurf = zustand.landesentwuerfe.get(schluessel(sitzung, ref)) if ref else None
        if entwurf is None:
            return weiterleitung(request, "/", sid)
        try:
            pdf = erzeuge_pdf(entwurf.meldung, entwurf.vorgang, entwurf=True, test=einstellungen.testbetrieb)
        except VorlageFehlt as fehler:
            return fehlerseite(request, sitzung, sid, str(fehler), 503)
        antwort = Response(pdf, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="Entwurf-Landesmeldung.pdf"'})
        return setze_cookie(antwort, sid)

    @app.post("/fall/{token}/sachsen/freigeben", response_class=HTMLResponse)
    def landes_freigeben(request: Request, token: str, csrf: str = Form(""), trotz_unklar: str = Form("")):
        sid, sitzung, umleitung = geschuetzt(request)
        if umleitung:
            return umleitung
        if not csrf_pruefen(sitzung, request, csrf):
            return Response(status_code=403)
        ref = sitzung.faelle.get(token)
        if ref is None or ref.bewertung.weg is not Meldeweg.SACHSEN:
            return weiterleitung(request, "/", sid)
        k = schluessel(sitzung, ref)
        u = zustand.uebermittler
        with zustand.versand_sperre:  # Doppelklick/zweiter Tab: nur die erste Freigabe erzeugt bzw. sendet eine Meldung
            entwurf = zustand.landesentwuerfe.get(k)
            if entwurf is None:
                return weiterleitung(request, "/", sid)
            if entwurf.im_versand:
                return fehlerseite(request, sitzung, sid, "Diese Meldung wird gerade erstellt bzw. gesendet. Bitte nicht doppelt freigeben.", 409)
            fehler = [p for p in pruefe_landesmeldung(entwurf.meldung, zustand.uhr().date()) if p.art == "fehler"]
            if fehler or entwurf.ungueltig:
                return weiterleitung(request, f"/fall/{token}", sid)
            if entwurf.versand_unklar and trotz_unklar != "ja":
                return seite(request, "sachsen_versand_fehler.html", sitzung, sid, 409, token=token, art="unklar", text=None, ziel=u.ziel)
            entwurf.im_versand = True
        test = einstellungen.testbetrieb
        dauer = entwurf.dauer_s()
        try:
            jetzt = zustand.uhr()
            meldung = entwurf.meldung.model_copy(update={"datum": jetzt.date()})
            paket = Paket(
                entwurf.vorgang, erzeuge_pdf(meldung, entwurf.vorgang, test=test),
                als_json(erzeuge_datensatz(meldung, entwurf.vorgang, jetzt, test=test)),
            )
            if u.sendet:
                zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", "versand_gestartet", zustand.uhr(), dauer)
            ergebnis = u.uebermittle(paket)
        except VorlageFehlt as fehler:
            entwurf.im_versand = False
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", "erstellung_fehlgeschlagen", zustand.uhr())
            return fehlerseite(request, sitzung, sid, f"{fehler} Die Meldung wurde nicht erstellt; der Entwurf bleibt erhalten.", 503)
        except UebermittlungFehler as fehler:
            entwurf.im_versand = False
            if not u.sendet:
                zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", "erstellung_fehlgeschlagen", zustand.uhr())
                return fehlerseite(request, sitzung, sid, f"{fehler} Die Meldung wurde nicht erstellt; der Entwurf bleibt erhalten.", 503)
            if fehler.unklar:
                entwurf.versand_unklar = True
            status = "versand_unklar" if fehler.unklar else "versand_fehlgeschlagen"
            zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", status, zustand.uhr())
            return seite(
                request, "sachsen_versand_fehler.html", sitzung, sid, 502, token=token, art="unklar" if fehler.unklar else "nicht_gesendet",
                text=str(fehler), ziel=u.ziel,
            )
        except Exception:
            # Unerwarteter Fehler: Entwurf nicht blockieren. Bei sendendem Weg vorsichtshalber als unklar behandeln.
            entwurf.im_versand = False
            if u.sendet:
                entwurf.versand_unklar = True
                zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", "versand_unklar", zustand.uhr())
            raise
        zustand.landesentwuerfe.pop(k, None)
        status = "gesendet" if ergebnis.gesendet else ("erstellt_abgelegt" if ergebnis.abgelegt else "erstellt")
        zustand.audit.schreibe(entwurf.vorgang, sitzung.benutzer, "sachsen", status, zustand.uhr(), dauer, nachricht_id=ergebnis.nachricht_id)
        pdf_id = datei_anbieten(sitzung.benutzer, paket.pdf, "application/pdf", f"{paket.dateiname}.pdf")
        json_id = datei_anbieten(sitzung.benutzer, paket.datensatz, "application/json", f"{paket.dateiname}.json")
        return seite(
            request, "sachsen_fertig.html", sitzung, sid, dauer=dauer, vorgang=entwurf.vorgang, ergebnis=ergebnis, pdf_id=pdf_id,
            json_id=json_id, m=meldung,
        )

    # ---- Betriebsprüfung für die IT (keine Patientendaten) ---------------------------------------
    @app.get("/gesundheit")
    def gesundheit():
        try:
            kis = zustand.kis.pruefe_verbindung()
        except KisFehler as fehler:
            kis = f"FEHLER: {fehler}"
        pruefer = "nicht eingerichtet" if zustand.validator is None else ("bereit" if zustand.validator.ist_bereit() else "FEHLER: nicht erreichbar")
        return JSONResponse({"kis": kis, "validator": pruefer, "testbetrieb": einstellungen.testbetrieb, "demis_versand": versand_ziel or "aus",
            "landesmeldung": zustand.uebermittler.beschreibung,
        })

    return app
