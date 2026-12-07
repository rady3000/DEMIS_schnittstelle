"""Regelwerk: Welche Meldung(en) löst ein Fall aus? (Phase 6)

Die Regeln stehen in ``config/regelwerk.yaml`` und werden von der Krankenhaushygiene ohne Programmierung gepflegt
(Spalten V/E/T laut Landesformular, ICD-10-GM-Codes, Meldeweg). Dieses Modul lädt und prüft die Datei und bewertet Fälle.

    python -m meldeassistent.regelwerk --pruefen        # Datei prüfen und die Testfälle einordnen

Rechtsgrundlagen (im Original gelesen, siehe PLAN.md): § 6 IfSG und SächsIfSMeldeVO vom 19.07.2024.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import lru_cache
from pathlib import Path

import yaml

from meldeassistent.modell import Diagnose, Diagnosesicherheit, FallUebersicht, Verstorben

PROJEKT = Path(__file__).resolve().parents[2]
STANDARD_DATEI = PROJEKT / "config" / "regelwerk.yaml"


class Meldeweg(str, Enum):
    DEMIS = "demis"  # ärztliche Meldung über DEMIS
    SACHSEN = "sachsen"  # Landesmeldung nach SächsIfSMeldeVO
    KLAERUNG = "klaerung"  # weder DEMIS-Profil noch Landesverordnung: manuelle Klärung
    KEINER = "keiner"  # nach diesem Regelwerk nicht meldepflichtig


MELDEART_TEXT = {"V": "Verdacht", "E": "Erkrankung", "T": "Tod"}
BEDINGUNGEN = {"schwerer_verlauf", "haeufung"}
ICD_MUSTER = re.compile(r"^[A-Z](\d{2}(\.\d{1,2})?)?$")
REGEL_SCHLUESSEL = {"name", "icd", "ausser_icd", "meldepflicht", "weg", "demis", "grundlage", "bedingung", "sonst", "hinweis"}
SONST_SCHLUESSEL = {"name", "meldepflicht", "weg", "demis", "grundlage", "hinweis"}


class RegelwerkFehler(Exception):
    """Die Regelwerk-Datei ist fehlerhaft. Der Text nennt Regel und Problem auf Deutsch."""


# ---- Datenstrukturen ---------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Ziel:
    """Wohin eine Meldung geht (Teil einer Regel oder ihres ``sonst``-Zweigs)."""

    name: str
    weg: Meldeweg
    meldepflicht: frozenset[str]
    grundlage: str
    kuerzel: str | None = None
    hinweis: str | None = None


@dataclass(frozen=True)
class Regel:
    nr: int
    schluessel: str  # stabile Kennung, aus dem Namen gebildet
    icd: tuple[str, ...]
    ausser_icd: tuple[str, ...]
    ziel: Ziel
    bedingung: str | None = None
    sonst: Ziel | None = None

    def passt(self, code: str | None) -> bool:
        return bool(code) and code.startswith(self.icd) and not code.startswith(self.ausser_icd or ("\0",))


@dataclass(frozen=True)
class Regelwerk:
    regeln: tuple[Regel, ...]
    tod_sonstige: Regel | None
    stand: str | None = None
    fachlich_geprueft: str | None = None
    warnungen: tuple[str, ...] = ()


@dataclass(frozen=True)
class Bewertung:
    weg: Meldeweg
    kuerzel: str | None  # DEMIS-Kürzel, nur bei Meldeweg.DEMIS
    grund: str  # verständlich, auf Deutsch
    diagnose: Diagnose | None = None  # die auslösende Diagnose
    regel: str = "-"  # Schlüssel der Regel (stabil, ohne Patientenbezug)
    krankheit: str | None = None  # Bezeichnung wie im Landesformular
    meldeart: str | None = None  # "V" | "E" | "T"
    grundlage: str | None = None
    hinweis: str | None = None
    alternative: "Bewertung | None" = field(default=None, compare=False)  # z. B. CDI: schwer (DEMIS) <-> nicht schwer (Sachsen)

    @property
    def meldepflichtig(self) -> bool:
        return self.weg is not Meldeweg.KEINER

    @property
    def meldeart_text(self) -> str:
        return MELDEART_TEXT.get(self.meldeart or "", "")


KEINE_MELDUNG = Bewertung(Meldeweg.KEINER, None, "Nach dem Regelwerk nicht meldepflichtig.")


# ---- Laden und Prüfen --------------------------------------------------------------------------------------
def _schluessel(name: str) -> str:
    ersetzt = name.lower().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    return re.sub(r"[^a-z0-9]+", "-", ersetzt).strip("-")[:60]


def _ziel(daten: dict, wo: str, erlaubt: set[str]) -> Ziel:
    unbekannt = set(daten) - erlaubt
    if unbekannt:
        raise RegelwerkFehler(f"{wo}: unbekannte Angabe(n) {', '.join(sorted(unbekannt))}. Erlaubt: {', '.join(sorted(erlaubt))}.")
    for pflicht in ("name", "meldepflicht", "weg", "grundlage"):
        if not daten.get(pflicht):
            raise RegelwerkFehler(f"{wo}: Angabe „{pflicht}“ fehlt.")
    try:
        weg = Meldeweg(daten["weg"])
    except ValueError:
        raise RegelwerkFehler(f"{wo}: weg „{daten['weg']}“ ist unbekannt (erlaubt: demis, sachsen, klaerung).") from None
    if weg is Meldeweg.KEINER:
        raise RegelwerkFehler(f"{wo}: weg „keiner“ ist in Regeln nicht vorgesehen. Nicht meldepflichtige Diagnosen einfach weglassen.")
    pflicht = daten["meldepflicht"]
    if not isinstance(pflicht, list) or not pflicht or not set(pflicht) <= {"V", "E", "T"}:
        raise RegelwerkFehler(f"{wo}: meldepflicht muss eine Liste aus V, E und T sein, z. B. [E, T].")
    kuerzel = daten.get("demis")
    if weg is Meldeweg.DEMIS and not (isinstance(kuerzel, str) and re.fullmatch(r"[A-Z]{4}", kuerzel)):
        raise RegelwerkFehler(f"{wo}: Bei weg demis ist das DEMIS-Kürzel aus vier Großbuchstaben nötig (z. B. demis: CDFD).")
    if weg is not Meldeweg.DEMIS and kuerzel:
        raise RegelwerkFehler(f"{wo}: Ein DEMIS-Kürzel ist nur bei weg demis sinnvoll.")
    return Ziel(str(daten["name"]).strip(), weg, frozenset(pflicht), str(daten["grundlage"]).strip(), kuerzel, (daten.get("hinweis") or None))


def _codes(werte, wo: str, feld: str) -> tuple[str, ...]:
    if werte is None:
        return ()
    if not isinstance(werte, list) or not werte:
        raise RegelwerkFehler(f"{wo}: {feld} muss eine Liste von ICD-10-GM-Codes sein, z. B. [A15, A16].")
    codes = tuple(str(w).strip().upper() for w in werte)
    for c in codes:
        if not ICD_MUSTER.match(c):
            raise RegelwerkFehler(f"{wo}: „{c}“ ist kein gültiger ICD-10-GM-Code oder Code-Anfang (Beispiele: A15, A04.7, U07.1).")
    return codes


def _regel(nr: int, daten: dict, wo: str) -> Regel:
    if not isinstance(daten, dict):
        raise RegelwerkFehler(f"{wo}: Eine Regel muss aus Angaben wie name, icd, weg bestehen.")
    unbekannt = set(daten) - REGEL_SCHLUESSEL
    if unbekannt:
        tipp = "Tippfehler?"
        if any(daten[k] is None for k in unbekannt):  # {name: A, B, icd: …} liest YAML als Angabe "B" ohne Wert
            tipp = "Steht im Namen ein Komma? Dann den Namen in Anführungszeichen setzen, z. B. name: \"A, B\"."
        raise RegelwerkFehler(f"{wo}: unbekannte Angabe(n) {', '.join(sorted(unbekannt))}. {tipp}")
    ziel = _ziel({k: v for k, v in daten.items() if k in SONST_SCHLUESSEL}, wo, SONST_SCHLUESSEL)
    icd = _codes(daten.get("icd"), wo, "icd")
    if not icd:
        raise RegelwerkFehler(f"{wo}: Angabe „icd“ fehlt.")
    bedingung = daten.get("bedingung")
    if bedingung is not None and bedingung not in BEDINGUNGEN:
        raise RegelwerkFehler(f"{wo}: bedingung „{bedingung}“ ist unbekannt (erlaubt: {', '.join(sorted(BEDINGUNGEN))}).")
    sonst = None
    if daten.get("sonst") is not None:
        if bedingung is None:
            raise RegelwerkFehler(f"{wo}: „sonst“ ist nur zusammen mit einer bedingung sinnvoll.")
        sonst = _ziel(daten["sonst"], f"{wo}, sonst", SONST_SCHLUESSEL)
    return Regel(nr, _schluessel(ziel.name), icd, _codes(daten.get("ausser_icd"), wo, "ausser_icd"), ziel, bedingung, sonst)


def lade_regelwerk(pfad: Path | str | None = None) -> Regelwerk:
    pfad = Path(pfad or os.environ.get("MELDE_REGELWERK") or STANDARD_DATEI)
    try:
        daten = yaml.safe_load(pfad.read_text(encoding="utf-8"))
    except OSError as fehler:
        raise RegelwerkFehler(f"Regelwerk nicht lesbar: {pfad} ({fehler.strerror}).") from None
    except yaml.YAMLError as fehler:
        zeile = getattr(getattr(fehler, "problem_mark", None), "line", None)
        raise RegelwerkFehler(f"Regelwerk {pfad.name}: Schreibfehler" + (f" in Zeile {zeile + 1}" if zeile is not None else "") + ". Häufig: fehlende Anführungszeichen bei Namen mit Komma.") from None
    if not isinstance(daten, dict) or not isinstance(daten.get("regeln"), list):
        raise RegelwerkFehler(f"Regelwerk {pfad.name}: Abschnitt „regeln“ fehlt.")
    regeln = []
    for i, eintrag in enumerate(daten["regeln"], start=1):
        name = eintrag.get("name", "?") if isinstance(eintrag, dict) else "?"
        regeln.append(_regel(i, eintrag, f"Regel {i} ({name})"))
    tod = None
    if daten.get("tod_sonstige_infektion"):
        t = dict(daten["tod_sonstige_infektion"])
        t.setdefault("meldepflicht", ["T"])
        tod = _regel(0, t, "tod_sonstige_infektion")
        if tod.ziel.meldepflicht != {"T"}:
            raise RegelwerkFehler("tod_sonstige_infektion: meldepflicht darf nur [T] sein (§ 1 Abs. 2 SächsIfSMeldeVO).")
    gesehen: dict[str, Regel] = {}
    for r in regeln:
        if r.schluessel in gesehen:
            raise RegelwerkFehler(f"Regel {r.nr} ({r.ziel.name}): Name kommt doppelt vor (auch Regel {gesehen[r.schluessel].nr}).")
        gesehen[r.schluessel] = r
    warnungen = []
    for r in regeln:  # Regeln, die nie greifen können, weil eine frühere Regel alle ihre Codes abdeckt
        for code in r.icd:
            vorher = next((f for f in regeln if f.nr < r.nr and f.bedingung is None and f.passt(code)), None)
            if vorher:
                warnungen.append(f"Regel {r.nr} ({r.ziel.name}): Code {code} wird schon von Regel {vorher.nr} ({vorher.ziel.name}) erfasst.")
    meta = daten.get("regelwerk") or {}
    return Regelwerk(tuple(regeln), tod, str(meta.get("stand") or "") or None, meta.get("fachlich_geprueft") or None, tuple(warnungen))


@lru_cache(maxsize=1)
def standard_regelwerk() -> Regelwerk:
    return lade_regelwerk()


# ---- Bewerten ----------------------------------------------------------------------------------------------
def _meldeart(fall: FallUebersicht, d: Diagnose) -> str | None:
    if d.sicherheit in (Diagnosesicherheit.AUSGESCHLOSSEN, Diagnosesicherheit.ZUSTAND_NACH):
        return None
    if fall.verstorben is Verstorben.JA:
        return "T"
    return "V" if d.sicherheit is Diagnosesicherheit.VERDACHT else "E"


def _bewertung(ziel: Ziel, regel: Regel, d: Diagnose, art: str, zusatz: str = "") -> Bewertung:
    weg_text = {
        Meldeweg.DEMIS: f"Ärztliche Meldung über DEMIS (Meldetatbestand {ziel.kuerzel}).",
        Meldeweg.SACHSEN: "Landesmeldung an das Gesundheitsamt (nicht über DEMIS).",
        Meldeweg.KLAERUNG: "Kein automatischer Meldeweg: bitte mit der Krankenhaushygiene klären.",
    }[ziel.weg]
    grund = f"{ziel.name} ({MELDEART_TEXT[art]}): {weg_text} Grundlage: {ziel.grundlage}.{zusatz}"
    return Bewertung(ziel.weg, ziel.kuerzel, grund, d, regel.schluessel, ziel.name, art, ziel.grundlage, ziel.hinweis)


def _bedingung_erfuellt(regel: Regel, fall: FallUebersicht, alle: list[FallUebersicht]) -> tuple[bool, str]:
    if regel.bedingung == "schwerer_verlauf":
        if fall.verstorben is Verstorben.JA:
            return True, " Schwerer Verlauf angenommen: Patient verstorben."
        if fall.intensivstation:
            return True, " Schwerer Verlauf angenommen: Behandlung auf der Intensivstation."
        return False, " Kein Hinweis auf schweren Verlauf im KIS (keine Intensivstation, nicht verstorben)."
    if regel.bedingung == "haeufung":
        gleiche = [f for f in alle if f.laufend and fall.station and f.station == fall.station and any(regel.passt(x.icd_code) for x in f.diagnosen)]
        if fall.laufend and len(gleiche) >= 2:
            return True, f" {len(gleiche)} Fälle auf derselben Station."
        return False, ""
    return True, ""


def bewerte_alle(fall: FallUebersicht, alle: list[FallUebersicht], regelwerk: Regelwerk | None = None) -> list[Bewertung]:
    """Alle Meldungen, die ein Fall auslöst (eine je Regel), in der Reihenfolge des Regelwerks."""
    rw = regelwerk or standard_regelwerk()
    ergebnis: dict[str, Bewertung] = {}
    ohne_regel: list[Diagnose] = []
    for d in fall.diagnosen:
        regel = next((r for r in rw.regeln if r.passt(d.icd_code)), None)
        if regel is None:
            ohne_regel.append(d)
            continue
        art = _meldeart(fall, d)
        if art is None or regel.schluessel in ergebnis:
            continue
        erfuellt, zusatz = _bedingung_erfuellt(regel, fall, alle)
        haupt_ok = art in regel.ziel.meldepflicht
        neben_ok = regel.sonst is not None and art in regel.sonst.meldepflicht
        # Begründungszusatz nur am gewählten Weg; die umschaltbare Alternative ohne ihn
        if erfuellt and haupt_ok:
            alt = _bewertung(regel.sonst, regel, d, art) if neben_ok else None
            ergebnis[regel.schluessel] = replace(_bewertung(regel.ziel, regel, d, art, zusatz), alternative=alt)
        elif not erfuellt and neben_ok:
            alt = _bewertung(regel.ziel, regel, d, art) if haupt_ok else None
            ergebnis[regel.schluessel] = replace(_bewertung(regel.sonst, regel, d, art, zusatz), alternative=alt)
    t = rw.tod_sonstige
    if t and fall.verstorben is Verstorben.JA:
        d = next((x for x in ohne_regel if t.passt(x.icd_code) and _meldeart(fall, x) == "T"), None)
        if d is not None:
            ergebnis[t.schluessel] = _bewertung(t.ziel, t, d, "T")
    reihenfolge = {r.schluessel: r.nr for r in rw.regeln}
    return sorted(ergebnis.values(), key=lambda b: reihenfolge.get(b.regel, 10_000))


def bewerte(fall: FallUebersicht, alle: list[FallUebersicht], regelwerk: Regelwerk | None = None) -> Bewertung:
    """Die erste (wichtigste) Meldung eines Falls oder ``KEINE_MELDUNG``."""
    treffer = bewerte_alle(fall, alle, regelwerk)
    return treffer[0] if treffer else KEINE_MELDUNG


def icd_fuer_kuerzel(kuerzel: str, regelwerk: Regelwerk | None = None) -> tuple[str, ...]:
    """ICD-10-GM-Anfänge aller Regeln, die zum DEMIS-Kürzel führen (für die Vorbelegung des Meldebogens)."""
    rw = regelwerk or standard_regelwerk()
    return tuple(c for r in rw.regeln for z in (r.ziel, r.sonst) if z and z.kuerzel == kuerzel for c in r.icd) or ("\0",)


# ---- Prüfwerkzeug für die Hygiene ----------------------------------------------------------------------------
def _demis_kuerzel() -> set[str] | None:
    try:
        from meldeassistent.demis.pakete import standard_pakete

        codes = standard_pakete().codesystem_codes("https://demis.rki.de/fhir/CodeSystem/notificationDiseaseCategory")
    except Exception:  # Pakete fehlen: Kürzel-Prüfung wird übersprungen
        return None
    return {c.upper() for c in codes} or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Regelwerk prüfen; optional einen ICD-Code durchspielen")
    parser.add_argument("--pruefen", action="store_true", required=True)
    parser.add_argument("--datei", help="Regelwerk-Datei (Standard: config/regelwerk.yaml)")
    parser.add_argument("--icd", help="ICD-10-GM-Code durchspielen, z. B. A04.70")
    parser.add_argument("--verdacht", action="store_true", help="mit --icd: Diagnose ist ein Verdacht")
    parser.add_argument("--tod", action="store_true", help="mit --icd: Patient verstorben")
    parser.add_argument("--its", action="store_true", help="mit --icd: Behandlung auf der Intensivstation")
    args = parser.parse_args(argv)
    try:
        rw = lade_regelwerk(args.datei)
    except RegelwerkFehler as fehler:
        print(f"FEHLER: {fehler}")
        return 1
    print(f"Regelwerk gelesen: {len(rw.regeln)} Regeln, Stand {rw.stand or '–'}, fachlich geprüft: {rw.fachlich_geprueft or 'NOCH NICHT'}")
    fehler = 0
    bekannt = _demis_kuerzel()
    if bekannt is None:
        print("Hinweis: DEMIS-Pakete fehlen, die DEMIS-Kürzel werden nicht geprüft (tools/einrichten.py).")
    else:
        for r in rw.regeln:
            for z in filter(None, (r.ziel, r.sonst)):
                if z.kuerzel and z.kuerzel not in bekannt:
                    print(f"FEHLER: Regel {r.nr} ({z.name}): DEMIS kennt das Kürzel {z.kuerzel} nicht.")
                    fehler += 1
    for w in rw.warnungen:
        print(f"WARNUNG: {w}")
    print("Ergebnis:", "FEHLER gefunden" if fehler else "in Ordnung")
    if args.icd:
        d = Diagnose(icd_code=args.icd.strip().upper(), sicherheit=Diagnosesicherheit.VERDACHT if args.verdacht else Diagnosesicherheit.GESICHERT)
        fall = FallUebersicht(
            kis_fall_id="probe", patient_name="Probe", laufend=not args.tod, station="Probe",
            verstorben=Verstorben.JA if args.tod else Verstorben.NEIN, intensivstation=args.its, diagnosen=[d],
        )
        treffer = bewerte_alle(fall, [fall], rw)
        print(f"\n{d.icd_code} ({'Verdacht' if args.verdacht else 'gesichert'}{', verstorben' if args.tod else ''}{', Intensivstation' if args.its else ''}):")
        for b in treffer or [KEINE_MELDUNG]:
            print(f"  → {b.grund}")
            if b.alternative:
                print(f"    Umschaltbar auf: {b.alternative.grund}")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
