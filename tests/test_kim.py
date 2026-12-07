"""KIM-Versand der Landesmeldung (Phase 6b): Konfiguration, Nachricht, Fehlerzuordnung, TLS, Kommandozeile.

Gegen einen nachgebauten SMTP-Server (``fake_kim``) auf 127.0.0.1 – kein echtes KIM, nur erfundene Daten.
"""

import io
import json
from dataclasses import replace

import pdfplumber
import pytest

from fake_kim import ABSENDER, BENUTZER, EMPFAENGER, PASSWORT, FakeKim, erzeuge_zertifikate, server_kontext
from meldeassistent.sachsen import kim
from meldeassistent.sachsen.kim import (
    KimAbgelehnt, KimEmpfaengerFehler, KimKonfig, KimKonfigFehler, KimNichtErreichbar, KimUebermittler, KimVersandUnklar, KimZugangFehler,
)
from meldeassistent.sachsen.uebermittlung import Paket, UebermittlungFehler, erzeuge_uebermittler

VORGANG = "3f2a9c1e-0000-4000-8000-000000000001"


def paket(text="Testpatient KIM") -> Paket:
    return Paket(VORGANG, b"%PDF-1.4\n% " + text.encode() + b"\n%%EOF", json.dumps({"vorgang": VORGANG}).encode())


def konfig(fake: FakeKim, **aenderung) -> KimKonfig:
    return replace(KimKonfig.aus_umgebung(fake.umgebung()), **aenderung)


@pytest.fixture
def fake():
    with FakeKim() as f:
        yield f


@pytest.fixture(scope="module")
def zertifikate(tmp_path_factory):
    return erzeuge_zertifikate(tmp_path_factory.mktemp("kim-zert"))


# ---- Konfiguration ---------------------------------------------------------------------------
def test_konfig_aus_umgebung(fake):
    k = KimKonfig.aus_umgebung(fake.umgebung(KIM_DIENSTKENNUNG="Meldung;IfSG;V1.0", KIM_MIT_DATENSATZ="1"))
    assert (k.host, k.port, k.tls, k.absender, k.empfaenger) == ("localhost", fake.port, "keins", ABSENDER, EMPFAENGER)
    assert k.dienstkennung == "Meldung;IfSG;V1.0" and k.mit_datensatz and k.testbetrieb
    assert PASSWORT not in repr(k) and BENUTZER not in repr(k)


def test_standardports_je_tls_art():
    basis = {"KIM_SMTP_HOST": "kim-cm.klinik.local", "KIM_BENUTZER": "u", "KIM_PASSWORT": "p", "KIM_ABSENDER": ABSENDER, "KIM_EMPFAENGER": EMPFAENGER}
    assert KimKonfig.aus_umgebung(basis).port == 465 and KimKonfig.aus_umgebung(basis).tls == "implizit"
    assert KimKonfig.aus_umgebung({**basis, "KIM_TLS": "starttls"}).port == 587


def test_passwort_aus_datei(fake, tmp_path):
    datei = tmp_path / "kim-passwort"
    datei.write_text("aus-der-datei\n", encoding="utf-8")
    env = fake.umgebung(KIM_PASSWORT_DATEI=str(datei))
    del env["KIM_PASSWORT"]
    assert KimKonfig.aus_umgebung(env).passwort == "aus-der-datei"
    with pytest.raises(KimKonfigFehler, match="nicht gelesen"):
        KimKonfig.aus_umgebung({**env, "KIM_PASSWORT_DATEI": str(tmp_path / "fehlt")})


@pytest.mark.parametrize(
    "aenderung, meldung",
    [
        ({"KIM_EMPFAENGER": "gesundheitsamt@chemnitz.de"}, "KIM_EMPFAENGER ist keine KIM-Adresse"),
        ({"KIM_ABSENDER": "klinik@example.org"}, "KIM_ABSENDER ist keine KIM-Adresse"),
        ({"KIM_EMPFAENGER": ABSENDER.upper()}, "eigene Absenderadresse"),
        ({"KIM_TLS": "keins", "KIM_SMTP_HOST": "kim-cm.klinik.local"}, "nur zu localhost"),
        ({"KIM_TLS": "ssl"}, "unbekannt"),
        ({"KIM_SMTP_PORT": "abc"}, "Zahlen"),
        ({"KIM_CA_DATEI": "/gibt/es/nicht.pem"}, "nicht gefunden"),
        ({"KIM_SMTP_HOST": ""}, "KIM_SMTP_HOST"),
        ({"KIM_PASSWORT": ""}, "Passwort"),
    ],
)
def test_ungueltige_konfiguration(fake, aenderung, meldung):
    with pytest.raises(KimKonfigFehler, match=meldung):
        KimKonfig.aus_umgebung(fake.umgebung(**aenderung))


def test_erzeuge_uebermittler_waehlt_kim_nur_mit_schalter(fake):
    env = fake.umgebung()
    u = erzeuge_uebermittler(env, testbetrieb=True, einrichtung="Testklinik", telefon="0371 000")
    assert isinstance(u, KimUebermittler) and u.sendet and u.ziel == EMPFAENGER and "TEST" in u.beschreibung
    env.pop("KIM_VERSAND")
    assert not erzeuge_uebermittler(env).sendet
    with pytest.raises(UebermittlungFehler):
        erzeuge_uebermittler({**fake.umgebung(), "KIM_EMPFAENGER": "x@example.org"})


# ---- Nachricht -------------------------------------------------------------------------------
def test_nachricht_im_testbetrieb(fake):
    k = konfig(fake, dienstkennung="Meldung;IfSG;V1.0")
    n = kim.baue_nachricht(paket(), k, "Testklinik (synthetisch)", "0371 000000")
    assert n["Subject"] == f"TEST – Meldung nach SächsIfSMeldeVO – Vorgang {VORGANG}"
    assert n["From"] == ABSENDER and n["To"] == EMPFAENGER and n["X-KIM-Dienstkennung"] == "Meldung;IfSG;V1.0"
    assert n["Message-ID"].endswith("@testanbieter.kim.telematik>")
    text = n.get_body(("plain",)).get_content()
    assert "TESTNACHRICHT" in text and VORGANG in text and "Testklinik" in text
    anhaenge = list(n.iter_attachments())
    assert [a.get_filename() for a in anhaenge] == [f"Landesmeldung-{VORGANG}.pdf"]
    assert anhaenge[0].get_content() == paket().pdf
    roh = n.as_bytes()
    assert max(roh) < 128  # 7-bit-sicher
    assert b"Testpatient" not in roh.split(b"\r\n\r\n", 1)[0]  # keine Patientendaten in den Kopfzeilen


def test_nachricht_im_echtbetrieb_ohne_test_und_mit_datensatz(fake):
    n = kim.baue_nachricht(paket(), konfig(fake, testbetrieb=False, mit_datensatz=True), "Klinik", "")
    assert not n["Subject"].startswith("TEST") and "X-KIM-Dienstkennung" not in n
    assert "TEST" not in n.get_body(("plain",)).get_content()
    assert [a.get_content_type() for a in n.iter_attachments()] == ["application/pdf", "application/json"]


# ---- Versand ---------------------------------------------------------------------------------
def test_versand_erfolgreich(fake):
    u = KimUebermittler(konfig(fake), "Testklinik", "0371 000")
    e = u.uebermittle(paket())
    assert e.gesendet and not e.abgelegt and EMPFAENGER in e.beschreibung and "TEST" in e.beschreibung
    assert len(fake.nachrichten) == 1 and fake.anmeldungen == [BENUTZER]
    mail = fake.mails()[0]
    assert mail["Message-ID"].strip("<>") == e.nachricht_id
    assert f"<{ABSENDER}>" in fake.umschlaege[0] and f"<{EMPFAENGER}>" in fake.umschlaege[1]
    assert list(mail.iter_attachments())[0].get_content() == paket().pdf
    assert fake.befehle[-1] == "QUIT"


def test_verbindungspruefung_sendet_nichts(fake):
    text = KimUebermittler(konfig(fake)).pruefe_verbindung()
    assert "erreichbar" in text and EMPFAENGER in text
    assert fake.nachrichten == [] and "DATA" not in fake.befehle and "RSET" in fake.befehle


@pytest.mark.parametrize(
    "modus, fehlerklasse, text",
    [
        ("zugang", KimZugangFehler, "Anmeldung"),
        ("absender", KimAbgelehnt, "Absender"),
        ("empfaenger", KimEmpfaengerFehler, EMPFAENGER),
        ("data4xx", KimNichtErreichbar, "451"),
        ("data5xx", KimAbgelehnt, "554"),
    ],
)
def test_fehler_bedeuten_nicht_gesendet(modus, fehlerklasse, text):
    with FakeKim(modus) as f:
        with pytest.raises(fehlerklasse, match=text) as info:
            KimUebermittler(konfig(f)).uebermittle(paket())
    assert not info.value.unklar and f.nachrichten == []
    assert "nichts gesendet" in str(info.value) and PASSWORT not in str(info.value)


def test_abbruch_nach_daten_ist_unklar():
    with FakeKim("abbruch") as f:
        with pytest.raises(KimVersandUnklar) as info:
            KimUebermittler(konfig(f)).uebermittle(paket())
    assert info.value.unklar and "unklar" in str(info.value)
    assert len(f.nachrichten) == 1  # genau deshalb unklar: die Nachricht kann angekommen sein


def test_clientmodul_nicht_erreichbar(fake):
    port = fake.port
    fake.__exit__()
    with pytest.raises(KimNichtErreichbar, match="nicht erreichbar"):
        KimUebermittler(konfig(fake, port=port, timeout=2)).uebermittle(paket())


def test_falsches_passwort(fake):
    with pytest.raises(KimZugangFehler):
        KimUebermittler(konfig(fake, passwort="falsch")).uebermittle(paket())
    assert fake.nachrichten == []


# ---- TLS -------------------------------------------------------------------------------------
def test_implizites_tls_mit_eigener_ca(zertifikate):
    ca, zert, schluessel = zertifikate
    with FakeKim(implizit=True, tls_kontext=server_kontext(zert, schluessel)) as f:
        k = KimKonfig.aus_umgebung(f.umgebung(KIM_TLS="implizit", KIM_CA_DATEI=str(ca)))
        assert KimUebermittler(k).uebermittle(paket()).gesendet
    assert len(f.nachrichten) == 1


def test_starttls_mit_eigener_ca(zertifikate):
    ca, zert, schluessel = zertifikate
    with FakeKim(starttls=True, tls_kontext=server_kontext(zert, schluessel)) as f:
        k = KimKonfig.aus_umgebung(f.umgebung(KIM_TLS="starttls", KIM_CA_DATEI=str(ca)))
        assert KimUebermittler(k).uebermittle(paket()).gesendet
    assert "STARTTLS" in f.befehle and f.befehle.index("STARTTLS") < f.befehle.index("AUTH")


def test_unbekanntes_zertifikat_wird_abgelehnt(zertifikate):
    _, zert, schluessel = zertifikate
    with FakeKim(implizit=True, tls_kontext=server_kontext(zert, schluessel)) as f:
        k = KimKonfig.aus_umgebung(f.umgebung(KIM_TLS="implizit"))  # ohne KIM_CA_DATEI: Test-CA ist nicht vertrauenswürdig
        with pytest.raises(KimNichtErreichbar, match="nicht vertrauenswürdig"):
            KimUebermittler(k).uebermittle(paket())
    assert f.nachrichten == [] and f.anmeldungen == []  # Passwort ging nie über die Leitung


# ---- Kommandozeile für die IT -----------------------------------------------------------------
def test_cli_verbindung(fake, monkeypatch, capsys):
    for n, w in fake.umgebung().items():
        monkeypatch.setenv(n, w)
    assert kim.main(["--verbindung"]) == 0
    assert "erreichbar" in capsys.readouterr().out and fake.nachrichten == []


def test_cli_testnachricht_nur_im_testbetrieb(fake, monkeypatch, capsys):
    for n, w in fake.umgebung().items():
        monkeypatch.setenv(n, w)
    monkeypatch.setenv("MELDE_TESTBETRIEB", "0")
    assert kim.main(["--testnachricht"]) == 2
    assert fake.nachrichten == [] and "nur im Testbetrieb" in capsys.readouterr().err

    monkeypatch.setenv("MELDE_TESTBETRIEB", "1")
    assert kim.main(["--testnachricht"]) == 0
    mail = fake.mails()[0]
    assert mail["Subject"].startswith("TEST – ")
    pdf = list(mail.iter_attachments())[0].get_content()
    with pdfplumber.open(io.BytesIO(pdf)) as p:
        zeichen = "".join(ch["text"] for ch in p.pages[0].chars)
    assert "TESTMELDUNG" in zeichen and "KIM-Test" in zeichen.replace(" ", "")


def test_cli_meldet_fehler_ohne_traceback(monkeypatch, capsys):
    for n in ("KIM_SMTP_HOST", "KIM_BENUTZER", "KIM_ABSENDER", "KIM_EMPFAENGER"):
        monkeypatch.delenv(n, raising=False)
    assert kim.main(["--verbindung"]) == 1
    assert "fehlt" in capsys.readouterr().err
