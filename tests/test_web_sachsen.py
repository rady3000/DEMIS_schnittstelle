"""Oberfläche der Landesmeldung Sachsen (Phase 6): Formular, Vorschau, Freigabe, Download, Meldeweg-Wechsel.

Ohne Validator (die Landesmeldung braucht ihn nicht). KIS-Daten über den Fake-Server, nur synthetische Daten.
"""

import io
import json
import re
from datetime import datetime, timedelta, timezone

import pdfplumber
import pytest
from starlette.testclient import TestClient

from demis_faelle import KONFIG, MELDER, kis_adapter
from meldeassistent.audit import Audit
from meldeassistent.regelwerk import Bewertung, Meldeweg
from meldeassistent.sachsen.datensatz import lies_datensatz
from meldeassistent.sachsen.uebermittlung import Ablageordner
from meldeassistent.web.app import Einstellungen, erzeuge_app

JETZT = datetime(2026, 10, 28, 12, 0, tzinfo=timezone(timedelta(hours=1)))
GA = ("Gesundheitsamt Teststadt (synthetisch)", "Am Rathaus 1, 09111 Chemnitz")


def baue(pakete, audit_pfad, **kw):
    e = Einstellungen(benutzer={"testarzt": "test", "zweite": "anders"}, melder=MELDER, konfig=KONFIG, gesundheitsamt=GA)
    return erzeuge_app(kis_adapter(), None, pakete, Audit(audit_pfad), e, uhr=lambda: JETZT, **kw)


@pytest.fixture
def audit_pfad(tmp_path):
    return tmp_path / "audit.log"


@pytest.fixture
def app(pakete, audit_pfad):
    return baue(pakete, audit_pfad)


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://testserver") as c:
        yield c


def csrf(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def anmelden(c: TestClient, benutzer="testarzt", passwort="test"):
    c.post("/anmelden", data={"benutzer": benutzer, "passwort": passwort, "csrf": csrf(c.get("/anmelden").text)})


def zeilen_fuer(html: str, name: str) -> list[str]:
    return [z for z in re.findall(r"<tr class=.*?</tr>", html, re.S) if name in z]


def token_fuer(c: TestClient, name: str, weg: str = "sachsen") -> str:
    zeile = next(z for z in zeilen_fuer(c.get("/").text, name) if f'class="weg-{weg}"' in z)
    return re.search(r'href="/fall/([^"]+)"', zeile).group(1)


def speichern(c, token, felder: dict, aktion="speichern"):
    return c.post(f"/fall/{token}/sachsen", data={**felder, "aktion": aktion, "csrf": csrf(c.get("/").text)}, follow_redirects=False)


def freigeben(c, token):
    return c.post(f"/fall/{token}/sachsen/freigeben", data={"csrf": csrf(c.get("/").text)}, follow_redirects=False)


def audit_eintraege(pfad) -> list[dict]:
    return [json.loads(z) for z in pfad.read_text(encoding="utf-8").splitlines()] if pfad.exists() else []


# =============================================================================================
def test_landesformular_ist_aus_dem_kis_vorbelegt(client):
    anmelden(client)
    html = client.get(f"/fall/{token_fuer(client, 'Testpatient, Dieter')}").text
    assert 'id="landesbogen"' in html and 'value="Testpatient"' in html and 'value="Dieter"' in html
    assert "aus KIS" in html and "Influenza" in html and "SächsIfSMeldeVO" in html
    assert "Gesundheitsamt Teststadt" in html
    # Verdacht ist bei Influenza nicht meldepflichtig: wird gar nicht angeboten
    assert 'name="meldeart" value="V"' not in html and 'name="meldeart" value="E" checked' in html


def test_ganzer_ablauf_bis_zum_download(client, audit_pfad):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    r = speichern(client, token, {"symptome": "Fieber, Husten", "its": "nein", "_ankreuz": "1", "sofortmassnahme": ["a", "c"]}, aktion="vorschau")
    assert r.status_code == 303 and r.headers["location"] == f"/fall/{token}/sachsen/vorschau"
    vorschau = client.get(f"/fall/{token}/sachsen/vorschau").text
    assert "Fieber, Husten" in vorschau and "Freigeben und Meldung erstellen" in vorschau

    entwurf = client.get(f"/fall/{token}/sachsen/entwurf.pdf")
    assert entwurf.status_code == 200 and entwurf.headers["content-type"] == "application/pdf"
    with pdfplumber.open(io.BytesIO(entwurf.content)) as p:
        assert "ENTWURF" in "".join(ch["text"] for ch in p.pages[0].chars)

    fertig = freigeben(client, token)
    assert fertig.status_code == 200 and "Landesmeldung erstellt" in fertig.text
    pdf_link, json_link = re.findall(r'href="(/datei/[^"]+)"', fertig.text)
    pdf = client.get(pdf_link)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and "Landesmeldung-" in pdf.headers["content-disposition"]
    with pdfplumber.open(io.BytesIO(pdf.content)) as p:
        text = p.pages[0].extract_text().replace(" ", "")
        assert "Fieber,Husten" in text and "ENTWURF" not in "".join(ch["text"] for ch in p.pages[0].chars)
    assert client.get(pdf_link).status_code == 404  # nur einmal abrufbar
    vorgang, meldung = lies_datensatz(client.get(json_link).content)
    assert meldung.symptome == "Fieber, Husten" and meldung.its is False and meldung.sofortmassnahmen == ("a", "c")
    assert meldung.datum == JETZT.date()

    eintraege = audit_eintraege(audit_pfad)
    assert [e["status"] for e in eintraege if e["meldeweg"] == "sachsen"] == ["geoeffnet", "erstellt"]
    assert all(e["vorgang"] == vorgang for e in eintraege if e["meldeweg"] == "sachsen")
    protokoll = audit_pfad.read_text(encoding="utf-8")
    assert "Testpatient" not in protokoll and "Influenza" not in protokoll and "Fieber" not in protokoll
    # Entwurf ist weg: die Liste bietet wieder eine neue Meldung an
    assert "Weiter bearbeiten" not in zeilen_fuer(client.get("/").text, "Testpatient, Dieter")[0]


def test_doppelte_freigabe_erzeugt_nur_eine_meldung(client, audit_pfad):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    assert freigeben(client, token).status_code == 200
    zweite = freigeben(client, token)
    assert zweite.status_code == 303 and zweite.headers["location"] == "/"
    assert [e["status"] for e in audit_eintraege(audit_pfad)].count("erstellt") == 1


def test_fehler_verhindern_vorschau_und_freigabe(client):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    r = speichern(client, token, {"nachname": "", "erkrankt_am": "31.02.2026"}, aktion="vorschau")
    assert r.status_code == 422
    assert "Name der Patientin/des Patienten fehlt" in r.text and "Erkrankt am: Eingabe nicht verstanden" in r.text
    assert 'value="31.02.2026"' in r.text  # die Eingabe bleibt stehen
    assert client.get(f"/fall/{token}/sachsen/vorschau", follow_redirects=False).headers["location"] == f"/fall/{token}"
    assert freigeben(client, token).headers["location"] == f"/fall/{token}"


def test_nicht_meldepflichtige_meldeart_wird_abgelehnt(client):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    r = speichern(client, token, {"meldeart": "V"}, aktion="vorschau")  # Formular manipuliert
    assert r.status_code == 422 and "nicht meldepflichtig" in r.text


def test_tod_an_sonstiger_infektion(client):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Hans")
    html = client.get(f"/fall/{token}").text
    assert 'name="meldeart" value="T" checked' in html and 'name="meldeart" value="E"' not in html
    assert freigeben(client, token).status_code == 200


def test_aenderungen_werden_als_von_ihnen_markiert(client):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    html = speichern(client, token, {"hauptwohnsitz": "Neue Straße 5, 09111 Chemnitz"}).text
    feld = re.search(r'<div id="feld-hauptwohnsitz".*?</div>', html, re.S).group(0)
    assert "von Ihnen" in feld and "Gespeichert" in html


def test_verwerfen_loescht_den_entwurf(client, audit_pfad):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    speichern(client, token, {"symptome": "nur im Entwurf"})
    client.post(f"/fall/{token}/verwerfen", data={"csrf": csrf(client.get("/").text)})
    assert "nur im Entwurf" not in client.get(f"/fall/{token}").text
    assert [e["status"] for e in audit_eintraege(audit_pfad) if e["meldeweg"] == "sachsen"] == ["geoeffnet", "verworfen", "geoeffnet"]


def test_aendernde_anfragen_brauchen_csrf(client):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Dieter")
    client.get(f"/fall/{token}")
    for pfad in (f"/fall/{token}/sachsen", f"/fall/{token}/sachsen/freigeben", f"/fall/{token}/weg"):
        assert client.post(pfad, data={"csrf": "falsch"}).status_code == 403, pfad


def test_dateien_nur_fuer_den_eigenen_benutzer(pakete, audit_pfad):
    app = baue(pakete, audit_pfad)
    with TestClient(app, base_url="http://testserver") as a, TestClient(app, base_url="http://testserver") as b:
        anmelden(a)
        anmelden(b, "zweite", "anders")
        token = token_fuer(a, "Testpatient, Dieter")
        a.get(f"/fall/{token}")
        link = re.findall(r'href="(/datei/[^"]+)"', freigeben(a, token).text)[0]
        assert b.get(link).status_code == 404
        assert a.get(link).status_code == 200


def test_ablage_im_uebergabeordner(pakete, audit_pfad, tmp_path):
    ordner = tmp_path / "ablage"
    ordner.mkdir()
    app = baue(pakete, audit_pfad, uebermittler=Ablageordner(ordner))
    with TestClient(app, base_url="http://testserver") as c:
        anmelden(c)
        token = token_fuer(c, "Testpatient, Dieter")
        c.get(f"/fall/{token}")
        r = freigeben(c, token)
        assert "Übergabeordner" in r.text
    namen = sorted(p.name for p in ordner.iterdir())
    assert len(namen) == 2 and all(n.startswith("Landesmeldung-") for n in namen) and not any("Testpatient" in n for n in namen)
    assert audit_eintraege(audit_pfad)[-1]["status"] == "erstellt_abgelegt"


def test_fehler_beim_ablegen_behaelt_den_entwurf(pakete, audit_pfad, tmp_path):
    app = baue(pakete, audit_pfad, uebermittler=Ablageordner(tmp_path / "nicht-da"))
    with TestClient(app, base_url="http://testserver") as c:
        anmelden(c)
        token = token_fuer(c, "Testpatient, Dieter")
        c.get(f"/fall/{token}")
        r = freigeben(c, token)
        assert r.status_code == 503 and "Entwurf bleibt erhalten" in r.text
        assert c.get(f"/fall/{token}/sachsen/vorschau").status_code == 200
    assert audit_eintraege(audit_pfad)[-1]["status"] == "erstellung_fehlgeschlagen"


# =============================================================================================
# Meldeweg wechseln (CDI) und Krankheiten ohne eigenen Meldebogen
# =============================================================================================
def test_cdi_meldeweg_umstellen_und_zurueck(client, audit_pfad):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Anna", weg="demis")
    html = client.get(f"/fall/{token}").text
    assert "Stattdessen: Landesmeldung Sachsen" in html
    r = client.post(f"/fall/{token}/weg", data={"csrf": csrf(html)}, follow_redirects=False)
    assert r.headers["location"] == f"/fall/{token}"
    landes = client.get(f"/fall/{token}").text
    assert 'id="landesbogen"' in landes and "Stattdessen: DEMIS (CDFD)" in landes
    # bleibt beim Neuladen der Liste erhalten (gleiche Kennung)
    zeile = zeilen_fuer(client.get("/").text, "Testpatient, Anna")[0]
    assert "Landesmeldung Sachsen" in zeile and token in zeile
    client.post(f"/fall/{token}/weg", data={"csrf": csrf(landes)})
    assert 'id="bogenform"' in client.get(f"/fall/{token}").text
    assert [e["meldeweg"] for e in audit_eintraege(audit_pfad) if e["status"] == "meldeweg_gewechselt"] == ["sachsen", "demis"]


def test_demis_krankheit_ohne_meldebogen_verweist_auf_das_meldeportal(client, app):
    anmelden(client)
    token = token_fuer(client, "Testpatient, Boris", weg="demis")
    sitzung = next(s for s in app.state.zustand.sitzungen.values() if s.benutzer == "testarzt")
    ref = sitzung.faelle[token]
    ref.bewertung = Bewertung(Meldeweg.DEMIS, "HAVD", "Hepatitis A: § 6 IfSG", regel="hepatitis-a")
    html = client.get(f"/fall/{token}").text
    assert "DEMIS-Meldeportal" in html and 'id="bogenform"' not in html and "HAVD" in html
