"""Oberfläche mit eingeschaltetem DEMIS-Versand (Phase 5), gegen den Nachbau der DEMIS-Schnittstelle."""

import json

import pytest
from starlette.testclient import TestClient

from demis_faelle import KONFIG, MELDER, kis_adapter
from fake_demis import PDF, FakeDemis, demis_client
from meldeassistent.audit import Audit
from meldeassistent.web.app import Einstellungen, erzeuge_app
from test_web import BENUTZER, JETZT, anmelden, fuelle_cdi, sitzung_csrf, token_fuer


@pytest.fixture
def fake():
    return FakeDemis()


@pytest.fixture
def audit_pfad(tmp_path):
    return tmp_path / "audit.log"


@pytest.fixture
def client(pakete, validator, audit_pfad, fake):
    e = Einstellungen(benutzer=BENUTZER, melder=MELDER, konfig=KONFIG)
    app = erzeuge_app(kis_adapter(), validator, pakete, Audit(audit_pfad), e, uhr=lambda: JETZT, demis=demis_client(fake))
    with TestClient(app, base_url="http://testserver") as c:
        yield c


def status_im_audit(audit_pfad) -> list[str]:
    return [json.loads(z)["status"] for z in audit_pfad.read_text(encoding="utf-8").splitlines()]


def freigeben(client, token, **extra):
    client.get(f"/fall/{token}/vorschau")
    return client.post(f"/fall/{token}/freigeben", data={"csrf": sitzung_csrf(client), **extra})


def test_band_und_knopf_nennen_das_versandziel(client):
    anmelden(client)
    token = fuelle_cdi(client)
    html = client.get(f"/fall/{token}/vorschau").text
    assert "Freigeben und senden" in html and "DEMIS-Testumgebung (prod-test, v6)" in html
    assert "Es wird nichts an DEMIS gesendet" not in html
    assert client.get("/gesundheit").json()["demis_versand"] == "DEMIS-Testumgebung (prod-test, v6)"


def test_freigabe_sendet_die_gepruefte_meldung_genau_einmal(client, fake, audit_pfad):
    anmelden(client)
    token = fuelle_cdi(client)
    r = freigeben(client, token)
    assert r.status_code == 200 and "Meldung an DEMIS gesendet" in r.text and "Gesundheitsamt Chemnitz" in r.text
    assert len(fake.meldungen) == 1
    gesendet = fake.meldungen[0]
    assert gesendet["resourceType"] == "Bundle" and gesendet["meta"]["profile"][0].endswith("NotificationBundleDisease")
    assert status_im_audit(audit_pfad)[-2:] == ["versand_gestartet", "gesendet"]
    letzter = json.loads(audit_pfad.read_text(encoding="utf-8").splitlines()[-1])
    assert letzter["demis_id"] == gesendet["identifier"]["value"]
    assert "Anna" not in audit_pfad.read_text(encoding="utf-8")
    # Entwurf ist weg; ein zweites Freigeben sendet nicht noch einmal
    client.post(f"/fall/{token}/freigeben", data={"csrf": sitzung_csrf(client)})
    assert len(fake.meldungen) == 1


def test_quittung_kann_genau_einmal_heruntergeladen_werden(client):
    anmelden(client)
    token = fuelle_cdi(client)
    html = freigeben(client, token).text
    pfad = html.split('href="/quittung/', 1)[1].split('"', 1)[0]
    r = client.get(f"/quittung/{pfad}")
    assert r.status_code == 200 and r.content == PDF and r.headers["content-type"] == "application/pdf"
    assert r.headers["cache-control"] == "no-store"
    assert client.get(f"/quittung/{pfad}").status_code == 404


def test_quittung_nur_fuer_den_eigenen_benutzer(client, pakete, validator):
    anmelden(client)
    html = freigeben(client, fuelle_cdi(client)).text
    pfad = html.split('href="/quittung/', 1)[1].split('"', 1)[0]
    client.cookies.clear()
    anmelden(client, "zweite", "anders")
    assert client.get(f"/quittung/{pfad}").status_code == 404


def test_ablehnung_durch_demis_zeigt_begruendung_und_behaelt_den_entwurf(client, fake, audit_pfad):
    fake.modus = "abgelehnt"
    anmelden(client)
    token = fuelle_cdi(client)
    r = freigeben(client, token)
    assert r.status_code == 422 and "DEMIS hat die Meldung abgelehnt" in r.text and "Composition.category" in r.text
    assert status_im_audit(audit_pfad)[-1] == "von_demis_abgelehnt"
    assert "Alles beantwortet" in client.get(f"/fall/{token}").text  # Angaben bleiben erhalten


@pytest.mark.parametrize("modus,text", [("wartung", "Wartungsmodus"), ("zugang", "Zugang abgelehnt"), ("verbindungsfehler", "nicht erreichbar")])
def test_nicht_gesendet_erlaubt_spaeteres_erneutes_freigeben(client, fake, audit_pfad, modus, text):
    fake.modus = modus
    anmelden(client)
    token = fuelle_cdi(client)
    r = freigeben(client, token)
    assert r.status_code == 502 and "Meldung nicht gesendet" in r.text and text in r.text
    assert status_im_audit(audit_pfad)[-1] == "versand_fehlgeschlagen"
    fake.modus = "ok"
    assert "Meldung an DEMIS gesendet" in freigeben(client, token).text


def test_unklarer_versand_sperrt_erneutes_senden_bis_zur_bestaetigung(client, fake, audit_pfad):
    fake.modus = "lesefehler"
    anmelden(client)
    token = fuelle_cdi(client)
    r = freigeben(client, token)
    assert "Versand unklar" in r.text and "doppelte Meldung" in r.text
    assert status_im_audit(audit_pfad)[-1] == "versand_unklar"
    fake.modus = "ok"
    # normales Freigeben sendet NICHT erneut
    r = freigeben(client, token)
    assert r.status_code == 409 and "Versand unklar" in r.text
    assert len(fake.kopfzeilen) == 1
    # erst nach ausdrücklicher Bestätigung
    r = freigeben(client, token, trotz_unklar="ja")
    assert "Meldung an DEMIS gesendet" in r.text and len(fake.kopfzeilen) == 2


def test_ohne_versand_bleibt_es_bei_freigabe_ohne_senden(pakete, validator, audit_pfad):
    e = Einstellungen(benutzer=BENUTZER, melder=MELDER, konfig=KONFIG)
    app = erzeuge_app(kis_adapter(), validator, pakete, Audit(audit_pfad), e, uhr=lambda: JETZT)
    with TestClient(app, base_url="http://testserver") as c:
        anmelden(c)
        r = freigeben(c, fuelle_cdi(c))
        assert "nichts gesendet" in r.text and "/quittung/" not in r.text
        assert status_im_audit(audit_pfad)[-1] == "freigegeben_ohne_versand"
