"""Tests der Landesmeldung Sachsen (Phase 6): Vorbelegung, Prüfung, Formulareingaben, PDF, Datensatz, Übermittlung.

Nur synthetische Testdaten (Schein-KIS über den Fake-Server).
"""

import io
import json
import os
import stat
from datetime import date, datetime, timezone

import pdfplumber
import pytest

from demis_faelle import KONFIG, MELDER, kis_adapter
from meldeassistent.regelwerk import Meldeweg, bewerte_alle
from meldeassistent.sachsen import datensatz, pdf
from meldeassistent.sachsen.formular import wende_formular_an
from meldeassistent.sachsen.modell import Landesmeldung, pruefe
from meldeassistent.sachsen.uebermittlung import (
    Ablageordner,
    Herunterladen,
    Paket,
    UebermittlungFehler,
    erzeuge_uebermittler,
    gesundheitsamt_aus_umgebung,
)
from meldeassistent.sachsen.vorbelegung import vorbelegung

HEUTE = date(2026, 10, 28)
GA = ("Gesundheitsamt Teststadt (synthetisch)", "Am Rathaus 1, 09111 Chemnitz", "Fax 0371 0000000")


def landes_fall(name: str):
    """KIS-Fall und Bewertung (Weg Sachsen) eines Testpatienten aus dem Schein-KIS."""
    kis = kis_adapter()
    uebersicht = kis.liste_faelle()
    z = next(z for z in uebersicht if z.patient_name == name)
    b = next(b for b in bewerte_alle(z, uebersicht) if b.weg is Meldeweg.SACHSEN)
    return kis.lade_fall(z.kis_fall_id), b


def gueltig(**aenderungen) -> Landesmeldung:
    werte = dict(
        regel="influenza", erlaubte_meldearten=("E", "T"), nachname="Testpatient", vorname="Dieter", geburtsdatum=date(1952, 11, 30),
        geschlecht="maennlich", hauptwohnsitz="Musterstraße 1, 09111 Chemnitz", meldeart="E", krankheit="Influenza", erkrankt_am=date(2026, 10, 24),
        melder_name="Test Ärztin", gesundheitsamt=GA, krankenhaus_anschrift=("Krankenhaus", "Straße 1", "09117 Chemnitz", "Tel. 1"), datum=HEUTE,
    )
    werte.update(aenderungen)
    return Landesmeldung(**werte)


def fehlerfelder(m: Landesmeldung) -> set[str]:
    return {p.feld for p in pruefe(m, HEUTE) if p.art == "fehler"}


# =============================================================================================
# Vorbelegung aus dem KIS
# =============================================================================================
def test_vorbelegung_influenza_aus_dem_kis():
    fall, b = landes_fall("Testpatient, Dieter")
    m, kis_felder = vorbelegung(fall, b, KONFIG, MELDER, GA, HEUTE)
    assert (m.nachname, m.vorname, m.geburtsdatum) == ("Testpatient", "Dieter", fall.patient.geburtsdatum)
    assert m.meldeart == "E" and m.erlaubte_meldearten == ("E", "T")
    assert m.krankheit.startswith("Influenza") and m.icd_code in m.krankheit
    assert m.krankenhaus is True and m.aufnahme_am == fall.aufenthalt.beginn.date()
    assert "Influenza" in m.labordaten and m.labornummer == "L-2026-100004" and m.diagnostiziert_am == date(2026, 10, 26)
    assert m.gesundheitsamt == GA and m.melder_name == "Test Ärztin" and m.krankenhaus_anschrift[0] == KONFIG.einrichtung.name
    assert m.aufenthaltsort.startswith(KONFIG.einrichtung.name)
    assert {"nachname", "geburtsdatum", "labordaten", "krankenhaus"} <= kis_felder and "symptome" not in kis_felder
    assert m.gestorben_am is None and m.beatmung is None  # nicht im KIS: bleibt leer, nicht "nein"
    assert not fehlerfelder(m)


def test_vorbelegung_tod_an_sonstiger_infektion():
    fall, b = landes_fall("Testpatient, Hans")
    m, _ = vorbelegung(fall, b, KONFIG, MELDER, GA, HEUTE)
    assert m.meldeart == "T" and m.erlaubte_meldearten == ("T",)
    assert m.gestorben_am == fall.patient.verstorben_am.date()
    assert m.entlassen_am is None  # Entlassung wegen Tod ist keine Entlassung im Sinne des Formulars
    assert m.aufenthaltsort is None  # Aufenthalt beendet
    assert not fehlerfelder(m)


def test_vorbelegung_cdi_als_landesmeldung_wenn_der_weg_umgestellt_wird():
    kis = kis_adapter()
    uebersicht = kis.liste_faelle()
    z = next(z for z in uebersicht if z.patient_name == "Testpatient, Anna")
    b = bewerte_alle(z, uebersicht)[0]  # schwerer Verlauf (ITS) -> DEMIS, Alternative: Landesmeldung
    assert b.weg is Meldeweg.DEMIS and b.alternative.weg is Meldeweg.SACHSEN
    m, _ = vorbelegung(kis.lade_fall(z.kis_fall_id), b.alternative, KONFIG, MELDER, GA, HEUTE)
    assert m.its is True and "toxinbildenden" in m.krankheit and m.erlaubte_meldearten == ("E", "T") and not fehlerfelder(m)


# =============================================================================================
# Prüfung
# =============================================================================================
def test_gueltige_meldung_hat_keine_fehler():
    assert not fehlerfelder(gueltig())


@pytest.mark.parametrize(
    "aenderung, feld",
    [
        (dict(nachname=None), "nachname"),
        (dict(geburtsdatum=None), "geburtsdatum"),
        (dict(krankheit=None), "krankheit"),
        (dict(meldeart=None), "meldeart"),
        (dict(meldeart="V"), "meldeart"),  # Verdacht bei Influenza nicht meldepflichtig
        (dict(meldeart="T"), "gestorben_am"),
        (dict(erkrankt_am=date(2026, 11, 1)), "erkrankt_am"),
        (dict(erkrankt_am=date(1950, 1, 1)), "erkrankt_am"),
        (dict(aufnahme_am=date(2026, 10, 20), entlassen_am=date(2026, 10, 19)), "entlassen_am"),
        (dict(krankenhaus=False, its=True), "krankenhaus"),
        (dict(impfstatus="ungeimpft", impfungen_anzahl=2), "impfstatus"),
        (dict(melder_name=None), "melder_name"),
    ],
)
def test_pruefung_findet_fehler(aenderung, feld):
    assert feld in fehlerfelder(gueltig(**aenderung))


def test_verdacht_ist_erlaubt_wenn_das_regelwerk_es_vorsieht():
    assert not fehlerfelder(gueltig(meldeart="V", erlaubte_meldearten=("V", "E", "T")))


def test_hinweise_blockieren_nicht():
    m = gueltig(gesundheitsamt=(), hauptwohnsitz=None, geschlecht=None, taetigkeit_medizin=True)
    offen = {p.feld for p in pruefe(m, HEUTE) if p.art == "offen"}
    assert {"gesundheitsamt", "hauptwohnsitz", "geschlecht", "einrichtung"} <= offen and not fehlerfelder(m)


# =============================================================================================
# Formulareingaben
# =============================================================================================
def test_formular_uebernimmt_eingaben():
    neu, ungueltig = wende_formular_an(gueltig(), {
        "erkrankt_am": ["23.10.2026"], "its": ["ja"], "beatmung": ["nein"], "abgesondert": [""], "geschlecht": ["weiblich"],
        "symptome": ["Fieber,\r\n  Husten\x07"], "_ankreuz": ["1"], "taetigkeit_lebensmittel": ["ja"], "sofortmassnahme": ["a", "c", "z"],
        "impfungen_anzahl": ["2"],
    })
    assert not ungueltig
    assert neu.erkrankt_am == date(2026, 10, 23) and neu.its is True and neu.beatmung is False and neu.abgesondert is None
    assert neu.geschlecht == "weiblich" and neu.symptome == "Fieber, Husten"
    assert neu.taetigkeit_lebensmittel and not neu.taetigkeit_medizin and neu.sofortmassnahmen == ("a", "c")
    assert neu.impfungen_anzahl == 2


@pytest.mark.parametrize("eingabe", ["31.02.2026", "10.2026", "gestern", "2026"])
def test_unverstaendliches_datum_wird_gemeldet_und_nicht_uebernommen(eingabe):
    alt = gueltig()
    neu, ungueltig = wende_formular_an(alt, {"erkrankt_am": [eingabe]})
    assert ungueltig == {"erkrankt_am": eingabe} and neu.erkrankt_am == alt.erkrankt_am


def test_ankreuzfelder_bleiben_ohne_formularabschnitt_unveraendert():
    neu, _ = wende_formular_an(gueltig(taetigkeit_medizin=True), {"symptome": ["x"]})
    assert neu.taetigkeit_medizin is True


def test_feste_angaben_lassen_sich_nicht_ueber_das_formular_aendern():
    neu, _ = wende_formular_an(gueltig(), {"melder_name": ["Jemand"], "gesundheitsamt": ["Anderes Amt"], "regel": ["x"], "erlaubte_meldearten": ["V"]})
    assert neu.melder_name == "Test Ärztin" and neu.gesundheitsamt == GA and neu.regel == "influenza" and neu.erlaubte_meldearten == ("E", "T")


def test_unbekannte_auswahl_und_zu_lange_texte():
    neu, ungueltig = wende_formular_an(gueltig(), {"meldeart": ["X"], "nachname": ["A" * 500], "impfungen_anzahl": ["viele"]})
    assert neu.meldeart is None and len(neu.nachname) == 80 and ungueltig == {"impfungen_anzahl": "viele"}


# =============================================================================================
# PDF
# =============================================================================================
def seiten(inhalt: bytes):
    return pdfplumber.open(io.BytesIO(inhalt))


def bereich_text(seite, x0, oben, x1, unten) -> str:
    """Text eines Bereichs ohne Leerzeichen (die Texterkennung setzt bei Schriftgrößenwechsel zufällige Leerzeichen)."""
    return (seite.crop((x0, oben, x1, unten)).extract_text() or "").replace(" ", "")


def striche_in(seite, kasten) -> int:
    x0, x1, oben, unten = kasten
    return sum(1 for l in seite.lines if x0 - 1 <= l["x0"] and l["x1"] <= x1 + 1 and oben - 1 <= l["top"] and l["bottom"] <= unten + 1)


def test_pdf_traegt_werte_an_der_richtigen_stelle_ein():
    m = gueltig(its=True, beatmung=False, sofortmassnahmen=("b",), labornummer="L100004")
    with seiten(pdf.erzeuge_pdf(m, "vorgang-1")) as p:
        assert len(p.pages) == 2  # wie die Vorlage, kein Beiblatt nötig
        s1 = p.pages[0]
        assert "Testpatient,Dieter" in bereich_text(s1, 48, 98, 268, 144)
        assert bereich_text(s1, 205, 68, 272, 81) == "301152"  # geb. am TT MM JJ
        assert bereich_text(s1, 105, 280, 185, 290) == "241026"  # erkrankt am
        assert "Influenza" in bereich_text(s1, 125, 248, 555, 274)
        assert "GesundheitsamtTeststadt" in bereich_text(s1, 272, 108, 555, 143)
        assert bereich_text(s1, 418, 473, 520, 486) == "L100004"
        assert "Vorgang vorgang-1" in s1.extract_text()
        k = pdf.KREUZ
        assert striche_in(s1, k[("meldeart", "E")]) == 2 and striche_in(s1, k[("meldeart", "V")]) == 0 and striche_in(s1, k[("meldeart", "T")]) == 0
        assert striche_in(s1, k[("geschlecht", "maennlich")]) == 2 and striche_in(s1, k[("geschlecht", "weiblich")]) == 0
        assert striche_in(s1, k[("its", True)]) == 2 and striche_in(s1, k[("beatmung", False)]) == 2
        assert striche_in(s1, k[("abgesondert", True)]) == 0 and striche_in(s1, k[("abgesondert", False)]) == 0  # unbekannt: kein Kreuz
        assert "ENTWURF" not in "".join(c["text"] for c in s1.chars)


def test_pdf_metadaten_ohne_patientendaten():
    from pypdf import PdfReader

    leser = PdfReader(io.BytesIO(pdf.erzeuge_pdf(gueltig(), "v")))
    werte = " ".join(str(v) for v in (leser.metadata or {}).values())
    assert "Testpatient" not in werte and "Arzt-Meldeformular Sachsen" in werte


def test_entwurf_hat_wasserzeichen_auf_jeder_seite():
    with seiten(pdf.erzeuge_pdf(gueltig(), "v", entwurf=True)) as p:
        # gedrehter Text: über die einzelnen Zeichen prüfen
        assert all("ENTWURF" in "".join(c["text"] for c in s.chars) for s in p.pages)


def test_zu_langer_text_kommt_vollstaendig_auf_ein_beiblatt():
    lang = "Kontakt zu erkrankter Person in Wohngemeinschaft; " * 15 + "ENDE-DES-TEXTES"
    with seiten(pdf.erzeuge_pdf(gueltig(epi_hinweise=lang), "v")) as p:
        assert len(p.pages) == 3
        assert "(s. Beiblatt)" in p.pages[0].extract_text() and "ENDE-DES-TEXTES" not in p.pages[0].extract_text()
        beiblatt = p.pages[2].extract_text()
        assert "Beiblatt" in beiblatt and "ENDE-DES-TEXTES" in beiblatt and "Testpatient, Dieter" in beiblatt


def test_zeichen_ausserhalb_der_schrift_werden_ersetzt():
    with seiten(pdf.erzeuge_pdf(gueltig(vorname="Łucja Zoë"), "v")) as p:
        assert "Lucja Zoë" in p.pages[0].extract_text()


def test_geaenderte_vorlage_wird_erkannt(tmp_path):
    kopie = tmp_path / "vorlage.pdf"
    kopie.write_bytes(pdf.VORLAGE.read_bytes() + b"\n% geaendert")
    with pytest.raises(pdf.VorlageFehlt, match="neu vermessen"):
        pdf.erzeuge_pdf(gueltig(), "v", vorlage=kopie)
    with pytest.raises(pdf.VorlageFehlt, match="fehlt"):
        pdf.erzeuge_pdf(gueltig(), "v", vorlage=tmp_path / "gibt-es-nicht.pdf")


# =============================================================================================
# Datensatz
# =============================================================================================
def test_datensatz_hin_und_zurueck():
    m = gueltig(sofortmassnahmen=("a",), its=True)
    satz = datensatz.erzeuge_datensatz(m, "v-1", datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc))
    assert satz["format"] == datensatz.FORMAT and satz["version"] == 1 and satz["meldung"]["geburtsdatum"] == "1952-11-30"
    vorgang, zurueck = datensatz.lies_datensatz(datensatz.als_json(satz))
    assert vorgang == "v-1" and zurueck == m


def test_datensatz_ignoriert_unbekannte_felder_und_prueft_format():
    satz = datensatz.erzeuge_datensatz(gueltig(), "v", datetime(2026, 10, 28, tzinfo=timezone.utc))
    satz["meldung"]["neues_feld"] = "aus einer neueren Programmversion"
    assert datensatz.lies_datensatz(json.dumps(satz).encode())[1].nachname == "Testpatient"
    with pytest.raises(ValueError, match="Version"):
        datensatz.lies_datensatz(json.dumps({**satz, "version": 2}).encode())
    with pytest.raises(ValueError, match="Kein Datensatz"):
        datensatz.lies_datensatz(b'{"format": "etwas anderes"}')


def test_json_schema_datei_ist_aktuell():
    assert datensatz.SCHEMA_DATEI.read_text(encoding="utf-8") == datensatz.schema_text(), (
        "docs/landesmeldung-sachsen.schema.json neu erzeugen: python -m meldeassistent.sachsen.datensatz --schema"
    )


# =============================================================================================
# Übermittlung
# =============================================================================================
PAKET = Paket("1234-abcd", b"%PDF-test", b'{"x": 1}')


def test_herunterladen_legt_nichts_ab():
    assert Herunterladen().uebermittle(PAKET).abgelegt is False


def test_ablageordner_schreibt_beide_dateien_ohne_patientendaten_im_namen(tmp_path):
    ergebnis = Ablageordner(tmp_path).uebermittle(PAKET)
    assert ergebnis.abgelegt
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Landesmeldung-1234-abcd.json", "Landesmeldung-1234-abcd.pdf"]
    pdf_datei = tmp_path / "Landesmeldung-1234-abcd.pdf"
    assert pdf_datei.read_bytes() == b"%PDF-test"
    if os.name == "posix":
        assert stat.S_IMODE(pdf_datei.stat().st_mode) == 0o600
    with pytest.raises(UebermittlungFehler, match="bereits"):
        Ablageordner(tmp_path).uebermittle(PAKET)


def test_ablageordner_nicht_erreichbar(tmp_path):
    with pytest.raises(UebermittlungFehler, match="nicht erreichbar"):
        Ablageordner(tmp_path / "fehlt").uebermittle(PAKET)


def test_uebermittler_und_gesundheitsamt_aus_der_umgebung(tmp_path):
    assert isinstance(erzeuge_uebermittler({}), Herunterladen)
    assert isinstance(erzeuge_uebermittler({"SACHSEN_ABLAGE": str(tmp_path)}), Ablageordner)
    with pytest.raises(UebermittlungFehler, match="existiert nicht"):
        erzeuge_uebermittler({"SACHSEN_ABLAGE": str(tmp_path / "fehlt")})
    assert gesundheitsamt_aus_umgebung({"SACHSEN_GESUNDHEITSAMT": " GA Test | Straße 1 ||Fax 1 "}) == ("GA Test", "Straße 1", "Fax 1")
    assert gesundheitsamt_aus_umgebung({}) == ()
