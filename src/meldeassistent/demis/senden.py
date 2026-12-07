"""Kommandozeile für die DEMIS-Testumgebung (Phase 5). Nur synthetische Testfälle, nie Echtbetrieb.

    python -m meldeassistent.demis.senden --token-test          # nur Anmeldung prüfen, sendet KEINE Meldung
    python -m meldeassistent.demis.senden --fall cdi            # bauen, prüfen, Ziel anzeigen (sendet nichts)
    python -m meldeassistent.demis.senden --fall cdi --senden   # wirklich an die Testumgebung senden

Einstellungen wie die Anwendung (DEMIS_ZERTIFIKAT, DEMIS_ZERTIFIKAT_PASSWORT[_DATEI], DEMIS_BENUTZER, DEMIS_CLIENT_ID,
DEMIS_CLIENT_SECRET[_DATEI], DEMIS_UMGEBUNGSTYP, DEMIS_API_VERSION; siehe config/app.example.env). DEMIS_VERSAND ist hier
nicht nötig: Gesendet wird nur mit ``--senden``.

Als meldende Einrichtung wird das Testkrankenhaus verwendet, dem das DEMIS-Testzertifikat zugeordnet ist (IK 987654321).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from meldeassistent.demis.angaben import Anschrift, MeldendeEinrichtung, MelderKonfig
from meldeassistent.demis.client import DemisAbgelehnt, DemisClient, DemisFehler, DemisKonfig
from meldeassistent.demis.mapper import MeldungNichtMoeglich, erzeuge_meldung
from meldeassistent.demis.meldung import pruefe_meldung
from meldeassistent.demis.validator import FhirValidator, ValidatorFehler, freier_port, starte_server
from meldeassistent.konfig import KisKonfig, erzeuge_kis_adapter
from meldeassistent.testdaten.demo_meldung import FAELLE, KONFIG, MELDER, demo_angaben

# Laut gematik-Wiki ist das Krankenhaus-Testzertifikat diesem Test-Standort zugeordnet
TESTKRANKENHAUS = MelderKonfig(
    einrichtung=MeldendeEinrichtung(
        name="Testkrankenhaus - gematik GmbH",
        anschrift=Anschrift(strasse="Friedrichstraße 136", plz="10117", ort="Berlin"),
        telefon="+49 30 0000000",
    ),
    hauslabor=KONFIG.hauslabor,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DEMIS-Testumgebung: Anmeldung prüfen oder eine synthetische Testmeldung senden")
    gruppe = parser.add_mutually_exclusive_group(required=True)
    gruppe.add_argument("--token-test", action="store_true", help="nur ein Zugangstoken holen (sendet keine Meldung)")
    gruppe.add_argument("--fall", choices=sorted(FAELLE), help="synthetischer Testfall aus dem Schein-KIS")
    parser.add_argument("--senden", action="store_true", help="die Meldung wirklich an die Testumgebung senden")
    parser.add_argument("--quittung", type=Path, help="PDF-Quittung hier speichern (nur Testdaten!)")
    parser.add_argument("--validator-url")
    args = parser.parse_args(argv)

    try:
        konfig = DemisKonfig.aus_umgebung()
    except ValueError as fehler:
        print(f"Einstellungen ungültig: {fehler}")
        return 2
    if konfig.umgebung != "test":
        print("Abbruch: Dieses Werkzeug sendet synthetische Testfälle und ist nur für die DEMIS-Testumgebung zugelassen.")
        return 2
    print(f"Ziel: {konfig.beschreibung}\n  Token:   {konfig.token_url}\n  Meldung: {konfig.meldung_url}")

    if args.token_test:
        try:
            with DemisClient(konfig) as client:
                client.hole_token()
        except DemisFehler as fehler:
            print(f"Anmeldung fehlgeschlagen: {fehler}")
            return 1
        print("Anmeldung erfolgreich: DEMIS hat ein Zugangstoken ausgestellt. (Es wurde keine Meldung gesendet.)")
        return 0

    fall_id, _ = FAELLE[args.fall]
    fall = erzeuge_kis_adapter(KisKonfig.aus_umgebung()).lade_fall(fall_id)
    angaben = demo_angaben(fall, args.fall)
    try:
        bundle = erzeuge_meldung(fall, angaben, MELDER, TESTKRANKENHAUS, jetzt=datetime.now().astimezone())
    except MeldungNichtMoeglich as fehler:
        print(f"Meldung nicht möglich: {fehler}")
        return 2

    prozess = None
    try:
        pruefer = FhirValidator(args.validator_url)
        if not pruefer.ist_bereit():
            print("Starte den Meldungsprüfer (etwa 20 Sekunden) ...")
            port = freier_port()
            prozess = starte_server(port)
            pruefer = FhirValidator(f"http://localhost:{port}")
        ergebnis = pruefe_meldung(bundle, pruefer)
    except ValidatorFehler as fehler:
        print(f"Prüfung nicht möglich: {fehler}")
        return 3
    finally:
        if prozess:
            prozess.terminate()
    if not ergebnis.ok:
        for p in ergebnis.fehler:
            print(f"  [FEHLER] {p}")
        print("Die Meldung ist nicht sendefähig. Es wurde nichts gesendet.")
        return 1
    print(f"Meldung {angaben.kuerzel} gebaut und lokal geprüft: ohne Fehler. Vorgang {bundle['identifier']['value']}")

    if not args.senden:
        print("Es wurde NICHTS gesendet. Zum Senden an die Testumgebung: --senden")
        return 0

    try:
        with DemisClient(konfig) as client:
            quittung = client.sende(bundle)
    except DemisAbgelehnt as fehler:
        print("DEMIS hat die Meldung ABGELEHNT:")
        for h in fehler.hinweise:
            print(f"  [{h.schwere.upper()}] {h.text}" + (f"  ({h.ort})" if h.ort else ""))
        return 1
    except DemisFehler as fehler:
        print(f"Versand fehlgeschlagen: {fehler}")
        return 1
    print("DEMIS hat die Meldung ANGENOMMEN.")
    print(f"  Vorgangsnummer: {quittung.meldungs_bundle_id}")
    print(f"  Gesundheitsamt: {quittung.gesundheitsamt} ({quittung.gesundheitsamt_kennung})")
    for h in quittung.hinweise:
        if h.schwere != "info":
            print(f"  [{h.schwere.upper()}] {h.text}")
    if quittung.pdf and args.quittung:
        args.quittung.write_bytes(quittung.pdf)
        print(f"  Quittung gespeichert: {args.quittung}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
