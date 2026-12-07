"""Tests des DEMIS-Clients (Phase 5) gegen einen Nachbau der Schnittstelle. Es wird nichts an DEMIS gesendet."""

import json
import logging
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from fake_demis import PDF, TOKEN, FakeDemis, demis_client
from meldeassistent.demis.client import (
    DemisAbgelehnt,
    DemisKonfig,
    DemisKonfigFehler,
    DemisNichtErreichbar,
    DemisVersandUnklar,
    DemisWartung,
    DemisZugangFehler,
    erzeuge_demis_client,
    lies_antwort,
    ssl_kontext_aus_p12,
)

BUNDLE = {"resourceType": "Bundle", "type": "document", "identifier": {"system": "https://demis.rki.de/fhir/NamingSystem/NotificationBundleId", "value": "b-123"}}


# ---- Konfiguration und Schutzregeln ---------------------------------------------------------------------------
def test_standard_ist_die_testumgebung_mit_v6():
    k = DemisKonfig()
    assert k.umgebung == "test"
    assert k.token_url == "https://test.demis.rki.de/auth/realms/HOSPITAL/protocol/openid-connect/token"
    assert k.meldung_url == "https://test.demis.rki.de/prod-test/notifications/disease/v6/fhir/$process-notification"
    assert "Testumgebung" in k.beschreibung


def test_produktivadresse_im_testmodus_wird_abgelehnt():
    with pytest.raises(ValueError, match="Testumgebung"):
        DemisKonfig(basis_url="https://demis.rki.de")
    with pytest.raises(ValueError):
        DemisKonfig.aus_umgebung({"DEMIS_BASIS_URL": "https://demis.rki.de"})


def test_produktiv_nur_ausdruecklich_und_nur_mit_der_festen_adresse():
    k = DemisKonfig.aus_umgebung({"DEMIS_UMGEBUNG": "produktiv"})
    assert k.meldung_url == "https://demis.rki.de/notifications/disease/v6/fhir/$process-notification"
    assert "ECHTBETRIEB" in k.beschreibung
    with pytest.raises(ValueError):
        DemisKonfig(umgebung="produktiv", basis_url="https://test.demis.rki.de")
    with pytest.raises(ValueError):
        DemisKonfig(umgebung="produktiv", basis_url="https://demis.rki.de.boese.example")


def test_unverschluesselte_adresse_und_falscher_typ_werden_abgelehnt():
    with pytest.raises(ValueError):
        DemisKonfig(basis_url="http://test.demis.rki.de")
    with pytest.raises(ValueError):
        DemisKonfig(umgebungstyp="live-test")


def test_geheimnisse_erscheinen_nicht_in_repr(tmp_path):
    (tmp_path / "secret").write_text("aus-datei\n")
    k = DemisKonfig.aus_umgebung({"DEMIS_CLIENT_SECRET_DATEI": str(tmp_path / "secret"), "DEMIS_ZERTIFIKAT_PASSWORT": "p12-passwort"})
    assert k.client_secret == "aus-datei" and k.zertifikat_passwort == "p12-passwort"
    assert "aus-datei" not in repr(k) and "p12-passwort" not in repr(k)


def test_versand_ist_ohne_ausdrueckliche_einstellung_aus():
    assert erzeuge_demis_client({}) is None
    assert erzeuge_demis_client({"DEMIS_VERSAND": "ja"}) is None  # nur genau "1" schaltet ein


def test_eingeschalteter_versand_ohne_zertifikat_nennt_was_fehlt():
    with pytest.raises(DemisKonfigFehler) as fehler:
        erzeuge_demis_client({"DEMIS_VERSAND": "1", "DEMIS_CLIENT_SECRET": "geheim"})
    text = str(fehler.value)
    assert "DEMIS_ZERTIFIKAT" in text and "DEMIS_BENUTZER" in text and "DEMIS_CLIENT_ID" in text and "geheim" not in text


# ---- Zertifikat ---------------------------------------------------------------------------------------------
def _p12(pfad: Path, passwort: bytes) -> Path:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    schluessel = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-hosp01")])
    jetzt = datetime.now(timezone.utc)
    zert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(schluessel.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(jetzt).not_valid_after(jetzt + timedelta(days=1))
        .sign(schluessel, hashes.SHA256())
    )
    pfad.write_bytes(pkcs12.serialize_key_and_certificates(b"test", schluessel, zert, None, serialization.BestAvailableEncryption(passwort)))
    return pfad


def test_p12_zertifikat_wird_geladen_und_keine_klartextdatei_bleibt_zurueck(tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    kontext = ssl_kontext_aus_p12(_p12(tmp_path / "test.p12", b"pw123"), "pw123")
    assert kontext is not None
    assert list((tmp_path / "temp").iterdir()) == []  # Temp-Verzeichnis wieder gelöscht


def test_falsches_zertifikatspasswort_gibt_verstaendlichen_fehler_ohne_passwort(tmp_path):
    with pytest.raises(DemisZugangFehler) as fehler:
        ssl_kontext_aus_p12(_p12(tmp_path / "test.p12", b"richtig"), "falsch-geheim")
    assert "Passwort falsch" in str(fehler.value) and "falsch-geheim" not in str(fehler.value)


# ---- Token ---------------------------------------------------------------------------------------------------
def test_token_wird_mit_den_richtigen_angaben_geholt_und_wiederverwendet():
    fake = FakeDemis()
    c = demis_client(fake)
    assert c.hole_token() == TOKEN and c.hole_token() == TOKEN
    assert len(fake.token_abrufe) == 1
    assert fake.token_abrufe[0] == {"grant_type": "password", "client_id": "demis-test", "client_secret": "geheimes-secret", "username": "test-hosp01"}


def test_abgelaufenes_token_wird_neu_geholt():
    fake = FakeDemis(ablauf_s=10)  # kürzer als der Sicherheitsabstand von 30 s
    c = demis_client(fake)
    c.hole_token()
    c.hole_token()
    assert len(fake.token_abrufe) == 2


def test_abgelehnte_anmeldung_ist_zugangsfehler():
    fake = FakeDemis()
    c = demis_client(fake)
    c.konfig = c.konfig.model_copy(update={"benutzer": "falsch"})
    with pytest.raises(DemisZugangFehler, match="Anmeldung abgelehnt"):
        c.hole_token()


# ---- Senden --------------------------------------------------------------------------------------------------
def test_erfolgreicher_versand_liefert_quittung():
    fake = FakeDemis()
    q = demis_client(fake).sende(BUNDLE)
    assert q.meldungs_bundle_id == "b-123"
    assert q.gesundheitsamt == "Gesundheitsamt Chemnitz" and q.gesundheitsamt_kennung == "1.14.5.11."
    assert q.pdf == PDF
    assert [h.schwere for h in q.hinweise] == ["info", "warnung"]
    assert fake.meldungen == [BUNDLE]


def test_versand_geht_an_den_richtigen_endpunkt_mit_vorgeschriebenen_kopfzeilen():
    fake = FakeDemis()
    demis_client(fake).sende(BUNDLE)
    assert fake.urls[-1] == "https://test.demis.rki.de/prod-test/notifications/disease/v6/fhir/$process-notification"
    kopf = fake.kopfzeilen[0]
    assert kopf["authorization"] == f"Bearer {TOKEN}"
    assert kopf["content-type"].startswith("application/fhir+json")
    assert kopf["user-agent"].startswith("DEMIS-Meldeassistent/")


def test_ablehnung_422_liefert_die_begruendung():
    with pytest.raises(DemisAbgelehnt) as fehler:
        demis_client(FakeDemis("abgelehnt")).sende(BUNDLE)
    h = fehler.value.hinweise
    assert h[0].schwere == "fehler" and "Composition.category" in h[0].text and "Line[23]" in h[0].ort
    assert fehler.value.gesendet is False


@pytest.mark.parametrize("modus,klasse", [("zugang", DemisZugangFehler), ("wartung", DemisWartung), ("verbindungsfehler", DemisNichtErreichbar)])
def test_fehler_bei_denen_die_meldung_sicher_nicht_angekommen_ist(modus, klasse):
    with pytest.raises(klasse) as fehler:
        demis_client(FakeDemis(modus)).sende(BUNDLE)
    assert fehler.value.gesendet is False


@pytest.mark.parametrize("modus", ["lesefehler", "serverfehler"])
def test_abbruch_nach_dem_abschicken_ist_unklar_und_wird_nicht_wiederholt(modus):
    fake = FakeDemis(modus)
    with pytest.raises(DemisVersandUnklar) as fehler:
        demis_client(fake).sende(BUNDLE)
    assert fehler.value.gesendet is None
    if modus == "lesefehler":
        assert "NICHT erneut senden" in str(fehler.value)
    assert len(fake.kopfzeilen) == 1  # genau ein Sendeversuch


def test_protokoll_enthaelt_weder_meldung_noch_geheimnisse(caplog):
    caplog.set_level(logging.DEBUG)
    bundle = {**BUNDLE, "entry": [{"resource": {"resourceType": "Patient", "name": [{"family": "Geheimname"}]}}]}
    demis_client(FakeDemis()).sende(bundle)
    for verboten in ("Geheimname", "geheimes-secret", TOKEN):
        assert verboten not in caplog.text


# ---- Antwortformat: offizielles RKI-Beispiel ------------------------------------------------------------------
def test_offizielles_antwortbeispiel_des_rki_wird_gelesen():
    paket = Path(__file__).resolve().parents[1] / ".fhir" / "pakete" / "rki.demis.common-3.0.0.tgz"
    if not paket.exists():
        pytest.skip("DEMIS-Pakete fehlen (tools/einrichten.py)")
    with tarfile.open(paket) as tar:
        beispiel = json.load(tar.extractfile("package/examples/ProcessNotificationResponseParameters-example.json"))
    q = lies_antwort(beispiel)
    assert q.meldungs_bundle_id == "8e879be5-37cb-4ea4-885a-1f4bb30e360a"
    assert q.gesundheitsamt == "Bezirksamt Lichtenberg von Berlin | Gesundheitsamt" and q.gesundheitsamt_kennung == "1.11.0.11.01."
    assert q.pdf and q.pdf.startswith(b"%PDF")


def test_antwort_ohne_parameters_ist_unklar():
    with pytest.raises(DemisVersandUnklar):
        lies_antwort({"resourceType": "OperationOutcome"})


# ---- Kommandozeile (python -m meldeassistent.demis.senden) ------------------------------------------------------
@pytest.fixture
def cli(monkeypatch, validator):
    from demis_faelle import kis_adapter
    from meldeassistent.demis import senden

    fake = FakeDemis()
    for name in [n for n in list(__import__("os").environ) if n.startswith("DEMIS_")]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(senden, "erzeuge_kis_adapter", lambda _k: kis_adapter())
    monkeypatch.setattr(senden, "DemisClient", lambda _k: demis_client(fake))
    return senden, fake, ["--validator-url", validator.url]


def test_cli_verweigert_den_echtbetrieb(cli, monkeypatch, capsys):
    senden, fake, v = cli
    monkeypatch.setenv("DEMIS_UMGEBUNG", "produktiv")
    assert senden.main(["--fall", "cdi", "--senden", *v]) == 2
    assert "nur für die DEMIS-Testumgebung" in capsys.readouterr().out and fake.urls == []


def test_cli_ohne_senden_schickt_nichts(cli, capsys):
    senden, fake, v = cli
    assert senden.main(["--fall", "cdi", *v]) == 0
    assert "Es wurde NICHTS gesendet" in capsys.readouterr().out and fake.urls == []


def test_cli_token_test_sendet_keine_meldung(cli, capsys):
    senden, fake, _ = cli
    assert senden.main(["--token-test"]) == 0
    assert len(fake.token_abrufe) == 1 and fake.meldungen == []


@pytest.mark.parametrize("fall", ["cdi", "tb", "masern", "cdi_tot"])
def test_cli_sendet_mit_dem_testkrankenhaus_als_melder(cli, tmp_path, capsys, fall):
    senden, fake, v = cli
    assert senden.main(["--fall", fall, "--senden", "--quittung", str(tmp_path / "q.pdf"), *v]) == 0
    assert "ANGENOMMEN" in capsys.readouterr().out and (tmp_path / "q.pdf").read_bytes() == PDF
    (bundle,) = fake.meldungen
    einrichtungen = [e["resource"] for e in bundle["entry"] if "NotifierFacility" in str(e["resource"].get("meta"))]
    assert einrichtungen[0]["name"] == "Testkrankenhaus - gematik GmbH"
