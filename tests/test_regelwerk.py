"""Tests des YAML-Regelwerks (Phase 6): Laden, Prüfen, Einordnung nach Landesformular (V/E/T) und SächsIfSMeldeVO."""

import pytest

from demis_faelle import kis_adapter
from meldeassistent.modell import Diagnose, Diagnosesicherheit, FallUebersicht, Verstorben
from meldeassistent.regelwerk import Meldeweg, RegelwerkFehler, bewerte, bewerte_alle, icd_fuer_kuerzel, lade_regelwerk, main, standard_regelwerk

G, V = Diagnosesicherheit.GESICHERT, Diagnosesicherheit.VERDACHT


def fall(*icd, sicherheit=G, tot=False, its=False, station="3A", fall_id="x"):
    return FallUebersicht(
        kis_fall_id=fall_id, patient_name="Test, Test", laufend=not tot, station=station, intensivstation=its,
        verstorben=Verstorben.JA if tot else Verstorben.NEIN, diagnosen=[Diagnose(icd_code=c, sicherheit=sicherheit) for c in icd],
    )


def weg(f):
    b = bewerte(f, [f])
    return b.weg, b.kuerzel


# ---- Datei ------------------------------------------------------------------------------------------------
def test_mitgeliefertes_regelwerk_ist_gueltig_und_ohne_warnungen():
    rw = lade_regelwerk()
    assert len(rw.regeln) >= 60 and rw.tod_sonstige is not None
    assert rw.warnungen == ()


def test_alle_23_krankheiten_der_saechsischen_verordnung_sind_enthalten():
    nummern = {r.ziel.grundlage for r in standard_regelwerk().regeln if r.ziel.weg is Meldeweg.SACHSEN}
    nummern |= {r.sonst.grundlage for r in standard_regelwerk().regeln if r.sonst}
    erwartet = {f"§ 1 Abs. 1 Nr. {n} SächsIfSMeldeVO" for n in [*range(2, 24)]} | {f"§ 1 Abs. 1 Nr. 1{b} SächsIfSMeldeVO" for b in "abcd"}
    assert erwartet <= nummern, erwartet - nummern


def test_saechsische_krankheiten_nur_bei_erkrankung_und_tod():
    for r in standard_regelwerk().regeln:
        for z in filter(None, (r.ziel, r.sonst)):
            if z.weg is Meldeweg.SACHSEN:
                assert z.meldepflicht == {"E", "T"}, z.name


def test_demis_kuerzel_gibt_es_in_den_demis_paketen(pakete):
    bekannt = {c.upper() for c in pakete.codesystem_codes("https://demis.rki.de/fhir/CodeSystem/notificationDiseaseCategory")}
    for r in standard_regelwerk().regeln:
        for z in filter(None, (r.ziel, r.sonst)):
            if z.kuerzel:
                assert z.kuerzel in bekannt, z.kuerzel


@pytest.mark.parametrize(
    "inhalt,meldung",
    [
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E], weg: post, grundlage: g}\n", "weg „post“"),
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E], weg: demis, grundlage: g}\n", "DEMIS-Kürzel"),
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E, Q], weg: sachsen, grundlage: g}\n", "V, E und T"),
        ("regeln:\n  - {name: X, icd: [a15x], meldepflicht: [E], weg: sachsen, grundlage: g}\n", "kein gültiger ICD-10-GM-Code"),
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E], weg: sachsen, grundlage: g, bedingng: haeufung}\n", "Tippfehler"),
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E], weg: sachsen, grundlage: g, bedingung: immer}\n", "bedingung „immer“"),
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E], weg: sachsen}\n", "„grundlage“ fehlt"),
        ("regeln:\n  - {name: Mit, Komma, icd: [A15]}\n", "Komma.*Anführungszeichen"),
        ("regeln:\n  - {name: X, icd: [A15\n", "Schreibfehler"),
        ("regeln:\n  - {name: X, icd: [A15], meldepflicht: [E], weg: sachsen, grundlage: g}\n  - {name: X, icd: [A16], meldepflicht: [E], weg: sachsen, grundlage: g}\n", "doppelt"),
    ],
)
def test_fehler_in_der_datei_werden_verstaendlich_gemeldet(tmp_path, inhalt, meldung):
    datei = tmp_path / "r.yaml"
    datei.write_text(inhalt, encoding="utf-8")
    with pytest.raises(RegelwerkFehler, match=meldung):
        lade_regelwerk(datei)


def test_regel_die_nie_greifen_kann_wird_gewarnt(tmp_path):
    datei = tmp_path / "r.yaml"
    datei.write_text(
        "regeln:\n  - {name: A, icd: [A15], meldepflicht: [E], weg: sachsen, grundlage: g}\n"
        "  - {name: B, icd: [A15.0], meldepflicht: [E], weg: sachsen, grundlage: g}\n", encoding="utf-8")
    assert "Regel 2 (B): Code A15.0 wird schon von Regel 1 (A)" in lade_regelwerk(datei).warnungen[0]


def test_pruefwerkzeug(capsys):
    assert main(["--pruefen", "--icd", "A04.70"]) == 0
    aus = capsys.readouterr().out
    assert "in Ordnung" in aus and "SächsIfSMeldeVO" in aus and "Umschaltbar auf" in aus and "CDFD" in aus


# ---- Einordnung -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "icd,erwartet",
    [
        ("A15.0", (Meldeweg.DEMIS, "MYTD")), ("B05.9", (Meldeweg.DEMIS, "MSVD")), ("U07.1", (Meldeweg.DEMIS, "CVDD")),
        ("B16.9", (Meldeweg.DEMIS, "HBVD")), ("B17.1", (Meldeweg.DEMIS, "HCVD")), ("A01.0", (Meldeweg.DEMIS, "STYD")), ("A01.2", (Meldeweg.DEMIS, "SPAD")),
        ("A98.4", (Meldeweg.DEMIS, "EBVD")), ("A92.0", (Meldeweg.DEMIS, "HFAD")), ("J09", (Meldeweg.DEMIS, "IZVD")),
        ("J10.1", (Meldeweg.SACHSEN, None)), ("B02.9", (Meldeweg.SACHSEN, None)), ("A48.1", (Meldeweg.SACHSEN, None)), ("B86", (Meldeweg.SACHSEN, None)),
        ("A03.9", (Meldeweg.SACHSEN, None)), ("A32.1", (Meldeweg.SACHSEN, None)), ("P37.2", (Meldeweg.SACHSEN, None)), ("B50.9", (Meldeweg.SACHSEN, None)),
        ("B18.1", (Meldeweg.KEINER, None)),  # chronische Hepatitis B: keine Arztmeldung
        ("A08.1", (Meldeweg.KEINER, None)),  # Gastroenteritis als Einzelfall
        ("I21.0", (Meldeweg.KEINER, None)),
    ],
)
def test_einordnung_nach_icd(icd, erwartet):
    assert weg(fall(icd)) == erwartet


def test_verdacht_nur_wo_das_formular_ihn_vorsieht():
    assert weg(fall("B05.9", sicherheit=V)) == (Meldeweg.DEMIS, "MSVD")  # Masern: V E T
    assert weg(fall("A15.0", sicherheit=V)) == (Meldeweg.KEINER, None)  # Tuberkulose: nur E T
    assert weg(fall("J10.1", sicherheit=V)) == (Meldeweg.KEINER, None)  # Influenza (Sachsen): nur E T


def test_tod_wird_als_meldeart_t_erkannt():
    b = bewerte(fall("J10.1", tot=True), [])
    assert (b.weg, b.meldeart, b.meldeart_text) == (Meldeweg.SACHSEN, "T", "Tod")


def test_cdi_schwer_nur_bei_intensivstation_oder_tod_mit_umschaltbarer_alternative():
    leicht = bewerte(fall("A04.70"), [])
    assert (leicht.weg, leicht.kuerzel) == (Meldeweg.SACHSEN, None) and "toxinbildenden" in leicht.krankheit
    assert (leicht.alternative.weg, leicht.alternative.kuerzel) == (Meldeweg.DEMIS, "CDFD")
    schwer = bewerte(fall("A04.71", its=True), [])
    assert (schwer.weg, schwer.kuerzel) == (Meldeweg.DEMIS, "CDFD") and "Intensivstation" in schwer.grund
    assert schwer.alternative.weg is Meldeweg.SACHSEN and "Intensivstation" not in schwer.alternative.grund
    assert weg(fall("A04.71", tot=True)) == (Meldeweg.DEMIS, "CDFD")
    assert bewerte(fall("A04.71", sicherheit=V), []).weg is Meldeweg.KEINER  # Verdacht nicht schwer: Sachsen kennt keinen Verdacht


def test_mehrere_meldepflichtige_diagnosen_ergeben_mehrere_meldungen():
    treffer = bewerte_alle(fall("J10.1", "B05.9", "I10"), [])
    assert [(b.weg, b.kuerzel) for b in treffer] == [(Meldeweg.DEMIS, "MSVD"), (Meldeweg.SACHSEN, None)]
    assert len(bewerte_alle(fall("A15.0", "A16.2"), [])) == 1  # gleiche Regel nur einmal


def test_tod_bei_sonstiger_infektion_nur_ohne_eigene_regel():
    assert weg(fall("A41.58", tot=True)) == (Meldeweg.SACHSEN, None)
    assert bewerte(fall("A41.58", tot=True), []).regel.startswith("uebrige-infektionskrankheit")
    assert weg(fall("B20", tot=True)) == (Meldeweg.KEINER, None)  # AIDS ausgenommen
    assert weg(fall("A08.1", tot=True)) == (Meldeweg.KEINER, None)  # Gastroenteritis ist in § 6 genannt: nicht § 1 Abs. 2
    # Tod an Influenza: eigene Regel (§ 1 Abs. 1 Nr. 9), nicht doppelt als "sonstige Infektion"
    assert [b.grundlage for b in bewerte_alle(fall("J10.1", "A41.58", tot=True), [])] == ["§ 1 Abs. 1 Nr. 9 SächsIfSMeldeVO", "§ 1 Abs. 2 SächsIfSMeldeVO"]


def test_haeufung_gastroenteritis():
    a, b = fall("A08.1", fall_id="1"), fall("A08.1", fall_id="2")
    assert bewerte(a, [a, b]).weg is Meldeweg.KLAERUNG
    assert bewerte(fall("A03.0", fall_id="1"), [fall("A03.0", fall_id="2")]).weg is Meldeweg.SACHSEN  # Shigellose: eigene Regel


def test_vorbelegung_findet_icd_codes_je_kuerzel():
    assert icd_fuer_kuerzel("CDFD") == ("A04.7",) and "A15" in icd_fuer_kuerzel("MYTD")


def test_die_sieben_testfaelle_werden_wie_vorgesehen_eingeordnet():
    uebersicht = kis_adapter().liste_faelle()
    ergebnis = {}
    for z in uebersicht:
        b = bewerte(z, uebersicht)
        ergebnis.setdefault(b.weg, set()).add(b.kuerzel)
    assert ergebnis[Meldeweg.DEMIS] == {"CDFD", "MYTD", "MSVD"}
    assert Meldeweg.SACHSEN in ergebnis and Meldeweg.KLAERUNG in ergebnis
    its = {z.patient_name: z.intensivstation for z in uebersicht}
    assert its["Testpatient, Anna"] is True
