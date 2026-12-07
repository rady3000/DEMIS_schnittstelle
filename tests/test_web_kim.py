"""Landesmeldung per KIM in der Oberfläche: Freigabe sendet, Fehler behalten den Entwurf, unklarer Ausgang sperrt Doppelversand.

Gegen den nachgebauten KIM-Clientmodul-Server (``fake_kim``). Nur synthetische Daten.
"""

import io
import re

import pdfplumber
import pytest
from starlette.testclient import TestClient

from fake_kim import EMPFAENGER, FakeKim
from meldeassistent.sachsen.kim import KimKonfig, KimUebermittler
from test_web_sachsen import anmelden, audit_eintraege, baue, csrf, freigeben, token_fuer


@pytest.fixture
def audit_pfad(tmp_path):
    return tmp_path / "audit.log"


def kim_app(pakete, audit_pfad, fake):
    return baue(pakete, audit_pfad, uebermittler=KimUebermittler(KimKonfig.aus_umgebung(fake.umgebung()), "Testklinik (synthetisch)", "0371 000"))


def vorbereiten(c) -> str:
    anmelden(c)
    token = token_fuer(c, "Testpatient, Dieter")
    c.get(f"/fall/{token}")
    return token


def test_freigabe_sendet_per_kim(pakete, audit_pfad):
    with FakeKim() as fake, TestClient(kim_app(pakete, audit_pfad, fake), base_url="http://testserver") as c:
        token = vorbereiten(c)
        assert EMPFAENGER in c.get("/").text  # Testbanner nennt das KIM-Ziel
        vorschau = c.get(f"/fall/{token}/sachsen/vorschau").text
        assert "Freigeben und per KIM senden" in vorschau and EMPFAENGER in vorschau and "als TEST gekennzeichnet" in vorschau
        assert fake.verbindungen == 0  # Vorschau und Entwurfs-PDF senden nichts
        r = freigeben(c, token)
        assert r.status_code == 200 and "per KIM gesendet" in r.text and "Nichts weiter zu senden" in r.text
        assert "per Fax" not in r.text
        pdf_link = re.findall(r'href="(/datei/[^"]+)"', r.text)[0]
        assert c.get(pdf_link).status_code == 200  # Kopie für die eigenen Unterlagen

    assert len(fake.nachrichten) == 1
    mail = fake.mails()[0]
    vorgang = re.search(r"Vorgang (\S+)$", mail["Subject"]).group(1)
    assert mail["Subject"].startswith("TEST – ") and "Testpatient" not in mail["Subject"]
    anhang = list(mail.iter_attachments())
    assert [a.get_filename() for a in anhang] == [f"Landesmeldung-{vorgang}.pdf"]
    with pdfplumber.open(io.BytesIO(anhang[0].get_content())) as p:
        zeichen = "".join(ch["text"] for ch in p.pages[0].chars)
        text = p.pages[0].extract_text().replace(" ", "")
    assert "TESTMELDUNG" in zeichen and "Testpatient" in text and "ENTWURF" not in zeichen

    eintraege = [e for e in audit_eintraege(audit_pfad) if e["meldeweg"] == "sachsen"]
    assert [e["status"] for e in eintraege] == ["geoeffnet", "versand_gestartet", "gesendet"]
    assert eintraege[-1]["nachricht_id"] == mail["Message-ID"].strip("<>") and all(e["vorgang"] == vorgang for e in eintraege)
    protokoll = audit_pfad.read_text(encoding="utf-8")
    assert "Testpatient" not in protokoll and "Influenza" not in protokoll and EMPFAENGER not in protokoll


def test_abgelehnter_empfaenger_behaelt_den_entwurf(pakete, audit_pfad):
    with FakeKim("empfaenger") as fake, TestClient(kim_app(pakete, audit_pfad, fake), base_url="http://testserver") as c:
        token = vorbereiten(c)
        r = freigeben(c, token)
        assert r.status_code == 502 and "nicht gesendet" in r.text and "nicht angenommen" in r.text
        assert c.get(f"/fall/{token}/sachsen/vorschau").status_code == 200
        fake.modus = "ok"  # IT hat das Problem behoben: normaler erneuter Versuch ohne Rückfrage
        assert freigeben(c, token).status_code == 200
    assert len(fake.nachrichten) == 1
    assert [e["status"] for e in audit_eintraege(audit_pfad)][-3:] == ["versand_fehlgeschlagen", "versand_gestartet", "gesendet"]


def test_unklarer_ausgang_sperrt_erneutes_senden_bis_zur_bestaetigung(pakete, audit_pfad):
    with FakeKim("abbruch") as fake, TestClient(kim_app(pakete, audit_pfad, fake), base_url="http://testserver") as c:
        token = vorbereiten(c)
        r = freigeben(c, token)
        assert r.status_code == 502 and "unklar" in r.text and "doppelte Meldung" in r.text
        assert len(fake.nachrichten) == 1
        verbindungen = fake.verbindungen

        fake.modus = "ok"
        zweite = freigeben(c, token)  # ohne Bestätigung: kein Versand
        assert zweite.status_code == 409 and "trotz_unklar" in zweite.text
        assert fake.verbindungen == verbindungen

        r = c.post(f"/fall/{token}/sachsen/freigeben", data={"csrf": csrf(zweite.text), "trotz_unklar": "ja"}, follow_redirects=False)
        assert r.status_code == 200 and "per KIM gesendet" in r.text
    assert len(fake.nachrichten) == 2
    betreffe = {m["Subject"] for m in fake.mails()}
    assert len(betreffe) == 1  # gleiche Vorgangsnummer: das Gesundheitsamt erkennt die Dublette
    assert [e["status"] for e in audit_eintraege(audit_pfad)][-3:] == ["versand_unklar", "versand_gestartet", "gesendet"]


def test_doppelte_freigabe_sendet_nur_einmal(pakete, audit_pfad):
    with FakeKim() as fake, TestClient(kim_app(pakete, audit_pfad, fake), base_url="http://testserver") as c:
        token = vorbereiten(c)
        assert freigeben(c, token).status_code == 200
        zweite = freigeben(c, token)
        assert zweite.status_code == 303 and len(fake.nachrichten) == 1


def test_gesundheit_nennt_kim(pakete, audit_pfad):
    with FakeKim() as fake, TestClient(kim_app(pakete, audit_pfad, fake), base_url="http://testserver") as c:
        assert "KIM an" in c.get("/gesundheit").json()["landesmeldung"]
    assert fake.verbindungen == 0
