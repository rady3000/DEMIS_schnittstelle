"""Startet die Anwendung:  python -m meldeassistent.web

Einstellungen über Umgebungsvariablen (siehe config/app.example.env). Standard ist immer der Testbetrieb mit
dem lokalen Schein-KIS (Harte Regel 2). Geheimnisse gehören nie in den Code.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

from meldeassistent.audit import Audit
from meldeassistent.demis.client import DemisFehler, erzeuge_demis_client
from meldeassistent.demis.pakete import PaketeFehlen, standard_pakete
from meldeassistent.demis.validator import FhirValidator, ValidatorFehler, freier_port, starte_server
from meldeassistent.konfig import KisKonfig, erzeuge_kis_adapter
from meldeassistent.sachsen.uebermittlung import UebermittlungFehler, erzeuge_uebermittler, gesundheitsamt_aus_umgebung
from meldeassistent.testdaten.demo_meldung import KONFIG, MELDER
from meldeassistent.web.app import Einstellungen, erzeuge_app


def lies_benutzer(text: str) -> dict[str, str]:
    """'name:passwort;name2:passwort2' -> Wörterbuch. Nur für den Testbetrieb."""
    ergebnis = {}
    for teil in filter(None, (t.strip() for t in text.split(";"))):
        name, _, passwort = teil.partition(":")
        if name and passwort:
            ergebnis[name] = passwort
    return ergebnis


def main() -> int:
    testbetrieb = os.environ.get("MELDE_TESTBETRIEB", "1") != "0"
    benutzer = lies_benutzer(os.environ.get("MELDE_BENUTZER", ""))
    if not benutzer:
        if not testbetrieb:
            print("MELDE_BENUTZER ist nicht gesetzt. Im Echtbetrieb ist ohne Anmeldung kein Start möglich.", file=sys.stderr)
            return 2
        benutzer = {"testarzt": "test"}
        print("TESTBETRIEB: Anmeldung mit Benutzer 'testarzt' und Passwort 'test'.")
    try:
        pakete = standard_pakete()
    except PaketeFehlen as fehler:
        print(fehler, file=sys.stderr)
        return 2

    validator = FhirValidator(os.environ.get("VALIDATOR_URL"))
    prozess = None
    if not validator.ist_bereit():
        print("Starte den Meldungsprüfer (Validator), das dauert etwa 20 Sekunden ...")
        try:
            port = freier_port()
            prozess = starte_server(port)
            validator = FhirValidator(f"http://localhost:{port}")
        except ValidatorFehler as fehler:
            print(f"Warnung: {fehler} Die Vorschau ist nicht möglich.", file=sys.stderr)
            validator = None

    try:
        demis = erzeuge_demis_client()
    except (DemisFehler, ValueError) as fehler:
        print(f"DEMIS-Versand kann nicht eingerichtet werden: {fehler}", file=sys.stderr)
        return 2
    if demis is None:
        print("DEMIS-Versand ist AUS (DEMIS_VERSAND=1 nicht gesetzt): 'Freigeben' sendet nichts.")
    else:
        print(f"DEMIS-Versand ist EIN: {demis.konfig.beschreibung}")
        if demis.konfig.umgebung == "produktiv" and testbetrieb:
            print("Abbruch: Echtbetrieb von DEMIS zusammen mit Testbetrieb der Anwendung ist nicht erlaubt.", file=sys.stderr)
            return 2

    try:
        uebermittler = erzeuge_uebermittler(
            testbetrieb=testbetrieb, einrichtung=KONFIG.einrichtung.name, telefon=KONFIG.einrichtung.telefon or ""
        )
    except UebermittlungFehler as fehler:
        print(f"Landesmeldung Sachsen kann nicht eingerichtet werden: {fehler}", file=sys.stderr)
        return 2
    print(f"Landesmeldung Sachsen: {uebermittler.beschreibung}")
    if uebermittler.sendet:
        print(f"KIM-Versand ist EIN: 'Freigeben' der Landesmeldung sendet an {uebermittler.ziel}"
              + (" (als TEST gekennzeichnet)." if testbetrieb else "."))
    gesundheitsamt = gesundheitsamt_aus_umgebung()
    if not gesundheitsamt:
        print("Hinweis: SACHSEN_GESUNDHEITSAMT ist nicht gesetzt. Das Empfängerfeld im Landesformular bleibt leer.")

    einstellungen = Einstellungen(
        benutzer=benutzer, melder=MELDER, konfig=KONFIG, testbetrieb=testbetrieb, cookie_sicher=os.environ.get("MELDE_COOKIE_SICHER") == "1",
        gesundheitsamt=gesundheitsamt,
    )
    audit = Audit(Path(os.environ.get("MELDE_AUDIT_LOG", "data/audit.log")))
    app = erzeuge_app(erzeuge_kis_adapter(KisKonfig.aus_umgebung()), validator, pakete, audit, einstellungen, demis=demis, uebermittler=uebermittler)
    try:
        uvicorn.run(app, host=os.environ.get("MELDE_HOST", "127.0.0.1"), port=int(os.environ.get("MELDE_PORT", "8000")), access_log=False, log_level="info")
    finally:
        if prozess:
            prozess.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
