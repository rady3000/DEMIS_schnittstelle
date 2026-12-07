"""Die Landesmeldung Sachsen: alle Felder des amtlichen Arzt-Meldeformulars und ihre Prüfung.

Grundsatz wie im übrigen Programm: „fehlt = unbekannt, nicht = nein“. Was weder das KIS liefert noch die
Ärztin/der Arzt einträgt, bleibt ``None`` und wird im Formular leer gelassen (keine Kreuze, keine Annahmen).

Die Feldnamen sind zugleich die Schlüssel im JSON-Datensatz und die Namen im HTML-Formular.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FORMULAR_STAND = "LUA Sachsen, Arzt-Meldeformular, Stand August 2024"

MELDEART_TEXT = {"V": "Verdacht einer Erkrankung", "E": "Erkrankung", "T": "Tod"}
GESCHLECHT_TEXT = {"maennlich": "männlich", "weiblich": "weiblich", "divers": "divers"}
IMPFSTATUS_TEXT = {
    "unbekannt": "unbekannt",
    "ungeimpft": "ungeimpft",
    "unvollstaendig": "unvollständig geimpft",
    "vollstaendig": "vollständig geimpft",
}
SPENDE_TEXT = {"ja": "ja", "nein": "nein", "unbekannt": "unbekannt"}
SOFORTMASSNAHMEN = {
    "a": "Entnahme von Untersuchungsmaterial vom Erkrankten",
    "b": "Beobachtung oder Absonderung oder Tätigkeits- und Besuchsbeschränkungen oder -verbot",
    "c": "Belehrung über das zweckmäßige Verhalten zur Verhütung einer Weiterverbreitung",
    "d": "Umgebung: Entnahme von Untersuchungsmaterial aus der vermuteten Infektionsquelle",
    "e": "Umgebung: Beobachtung oder Absonderung oder Tätigkeits- und Besuchsbeschränkungen",
}

# Feldarten für das Einlesen aus dem HTML-Formular (siehe formular.py) und die Anzeige
TEXTFELDER: dict[str, tuple[str, int]] = {  # Feld -> (Beschriftung, Höchstlänge)
    "nachname": ("Name", 80),
    "vorname": ("Vorname", 80),
    "hauptwohnsitz": ("Hauptwohnsitz", 160),
    "kontakt": ("Kontaktdaten (Telefon, E-Mail)", 120),
    "aufenthaltsort": ("Derzeitiger Aufenthaltsort, falls abweichend", 160),
    "krankheit": ("Krankheit/Erreger", 200),
    "geburtsland_staatsangehoerigkeit": ("Geburtsland/Staatsangehörigkeit", 80),
    "taetigkeit": ("Derzeitige Tätigkeit", 80),
    "arbeitsstelle": ("Arbeitsstelle/Gemeinschaftseinrichtung, Telefon", 160),
    "symptome": ("Für die klinische Diagnose relevante Symptome", 600),
    "labordaten": ("Vorliegende labordiagnostische Daten", 600),
    "labor": ("Durch Labor", 80),
    "labornummer": ("Labornummer", 30),
    "einrichtung": ("Name, Anschrift und Kontaktdaten der Einrichtung", 300),
    "herkunft_tb_hep": ("Bei Tuberkulose, Hepatitis B und C: Geburtsland, Staatsangehörigkeit, Jahr der Einreise", 120),
    "epi_hinweise": ("Angehörige der Wohngemeinschaft, Kontaktpersonen, Infektionsquelle", 600),
}
DATUMSFELDER: dict[str, str] = {
    "geburtsdatum": "Geburtsdatum",
    "erkrankt_am": "Erkrankt am",
    "gestorben_am": "Gestorben am",
    "erste_konsultation": "Erste Arzt-Konsultation",
    "aufnahme_am": "Datum der Einweisung",
    "entlassen_am": "Datum der Entlassung",
    "diagnostiziert_am": "Diagnostiziert am",
    "letzte_impfung": "Datum der letzten Impfung",
}
JANEIN: dict[str, str] = {
    "krankenhaus": "Krankenhaus-Einweisung",
    "its": "ITS",
    "beatmung": "Beatmungspflicht",
    "abgesondert": "Abgesondert zu Hause",
}
ANKREUZ: dict[str, str] = {
    "taetigkeit_medizin": "Tätigkeit in medizinischen Bereichen, Einrichtungen und Unternehmen der Pflege oder Gemeinschaftseinrichtungen",
    "taetigkeit_lebensmittel": "Tätigkeit im Lebensmittelbereich (§ 42 Abs. 1 IfSG)",
    "betreuung_einrichtung": "Betreuung oder Unterbringung in oder durch Einrichtungen oder Unternehmen",
}
AUSWAHL: dict[str, tuple[str, dict[str, str]]] = {
    "meldeart": ("Meldung wegen", MELDEART_TEXT),
    "geschlecht": ("Geschlecht", GESCHLECHT_TEXT),
    "impfstatus": ("Impfstatus", IMPFSTATUS_TEXT),
    "spende": ("Blut-/Organ-/Gewebespende in den letzten 6 Monaten", SPENDE_TEXT),
}


class Landesmeldung(BaseModel):
    """Inhalt eines Arzt-Meldeformulars. Patientendaten: nur im Arbeitsspeicher, nie in Logs."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    # ---- woraus die Meldung entstand (stabil, ohne Patientenbezug) ----
    regel: str = Field(description="Schlüssel der Regel im Regelwerk")
    grundlage: str | None = Field(default=None, description="Rechtsgrundlage, z. B. SächsIfSMeldeVO § 1 Abs. 1 Nr. 11")
    erlaubte_meldearten: tuple[str, ...] = Field(default=("E", "T"), description="Laut Regelwerk zulässige Meldearten")
    icd_code: str | None = None

    # ---- Patient ----
    nachname: str | None = None
    vorname: str | None = None
    geburtsdatum: date | None = None
    geschlecht: Literal["maennlich", "weiblich", "divers"] | None = None
    hauptwohnsitz: str | None = None
    kontakt: str | None = None
    aufenthaltsort: str | None = None

    # ---- Meldung ----
    meldeart: Literal["V", "E", "T"] | None = None
    krankheit: str | None = None

    # ---- Verlauf ----
    erkrankt_am: date | None = None
    gestorben_am: date | None = None
    erste_konsultation: date | None = None
    krankenhaus: bool | None = None
    aufnahme_am: date | None = None
    its: bool | None = None
    beatmung: bool | None = None
    entlassen_am: date | None = None
    abgesondert: bool | None = None
    geburtsland_staatsangehoerigkeit: str | None = None
    taetigkeit: str | None = None
    arbeitsstelle: str | None = None

    # ---- Klinik und Labor ----
    symptome: str | None = None
    labordaten: str | None = None
    diagnostiziert_am: date | None = None
    labor: str | None = None
    labornummer: str | None = None

    # ---- Impfstatus ----
    impfstatus: Literal["unbekannt", "ungeimpft", "unvollstaendig", "vollstaendig"] | None = None
    impfungen_anzahl: int | None = Field(default=None, ge=0, le=20)
    letzte_impfung: date | None = None

    # ---- Epidemiologische Hinweise ----
    taetigkeit_medizin: bool = False
    taetigkeit_lebensmittel: bool = False
    betreuung_einrichtung: bool = False
    einrichtung: str | None = None
    spende: Literal["ja", "nein", "unbekannt"] | None = None
    herkunft_tb_hep: str | None = None
    epi_hinweise: str | None = None
    sofortmassnahmen: tuple[Literal["a", "b", "c", "d", "e"], ...] = ()

    # ---- Melder und Empfänger (aus der Konfiguration) ----
    krankenhaus_anschrift: tuple[str, ...] = Field(default=(), description="Zeilen: Name, Straße, PLZ Ort, Telefon")
    melder_name: str | None = None
    melder_telefon: str | None = None
    gesundheitsamt: tuple[str, ...] = Field(default=(), description="Zeilen: Gesundheitsamt mit Anschrift, Telefon, Fax")
    datum: date | None = Field(default=None, description="Datum der Meldung")

    @property
    def anzeigename(self) -> str:
        return f"{self.nachname or '–'}, {self.vorname or '–'}"


@dataclass(frozen=True)
class Pruefpunkt:
    feld: str
    text: str
    art: Literal["fehler", "offen"]  # fehler: Freigabe nicht möglich; offen: Hinweis, Freigabe möglich


def pruefe(m: Landesmeldung, heute: date) -> list[Pruefpunkt]:
    """Was vor der Freigabe fehlt (``fehler``) und was nur ein Hinweis ist (``offen``)."""
    p: list[Pruefpunkt] = []

    def fehler(feld: str, text: str) -> None:
        p.append(Pruefpunkt(feld, text, "fehler"))

    def offen(feld: str, text: str) -> None:
        p.append(Pruefpunkt(feld, text, "offen"))

    for feld in ("nachname", "vorname"):
        if not getattr(m, feld):
            fehler(feld, f"{TEXTFELDER[feld][0]} der Patientin/des Patienten fehlt.")
    if m.geburtsdatum is None:
        fehler("geburtsdatum", "Geburtsdatum fehlt.")
    if not m.krankheit:
        fehler("krankheit", "Krankheit/Erreger fehlt.")
    if m.meldeart is None:
        fehler("meldeart", "Bitte angeben, ob die Meldung wegen Erkrankung, Verdacht oder Tod erfolgt.")
    elif m.meldeart not in m.erlaubte_meldearten:
        erlaubt = " oder ".join(MELDEART_TEXT[a] for a in m.erlaubte_meldearten)
        fehler("meldeart", f"Für diese Krankheit ist „{MELDEART_TEXT[m.meldeart]}“ nicht meldepflichtig (nur {erlaubt}).")
    if m.meldeart == "T" and m.gestorben_am is None:
        fehler("gestorben_am", "Bei Meldung wegen Tod bitte das Sterbedatum angeben.")
    if m.gestorben_am is not None and m.meldeart in ("V", "E"):
        offen("meldeart", "Ein Sterbedatum ist eingetragen, gemeldet wird aber nicht wegen Tod. Bitte prüfen.")

    for feld, name in DATUMSFELDER.items():
        wert = getattr(m, feld)
        if wert is not None and wert > heute:
            fehler(feld, f"{name} liegt in der Zukunft.")
    if m.geburtsdatum:
        for feld in ("erkrankt_am", "gestorben_am", "aufnahme_am", "entlassen_am", "diagnostiziert_am"):
            wert = getattr(m, feld)
            if wert is not None and wert < m.geburtsdatum:
                fehler(feld, f"{DATUMSFELDER[feld]} liegt vor dem Geburtsdatum.")
    if m.aufnahme_am and m.entlassen_am and m.entlassen_am < m.aufnahme_am:
        fehler("entlassen_am", "Das Entlassungsdatum liegt vor dem Einweisungsdatum.")
    if m.krankenhaus is False and (m.aufnahme_am or m.its or m.beatmung):
        fehler("krankenhaus", "„Krankenhaus-Einweisung: nein“ passt nicht zu den Angaben zu Einweisung, ITS oder Beatmung.")
    if m.impfstatus in ("ungeimpft", "unbekannt") and (m.impfungen_anzahl or m.letzte_impfung):
        fehler("impfstatus", f"Impfstatus „{IMPFSTATUS_TEXT[m.impfstatus]}“ passt nicht zu Anzahl oder Datum der Impfungen.")
    if any((m.taetigkeit_medizin, m.taetigkeit_lebensmittel, m.betreuung_einrichtung)) and not m.einrichtung:
        offen("einrichtung", "Bei Tätigkeit oder Betreuung in einer Einrichtung bitte Name und Anschrift der Einrichtung angeben.")

    if m.geschlecht is None:
        offen("geschlecht", "Geschlecht ist nicht angegeben.")
    if not m.hauptwohnsitz:
        offen("hauptwohnsitz", "Der Hauptwohnsitz fehlt. Das Gesundheitsamt braucht ihn für die Ermittlungen.")
    if m.erkrankt_am is None and m.meldeart != "T":
        offen("erkrankt_am", "Erkrankungsbeginn ist nicht angegeben.")
    if not m.gesundheitsamt:
        offen("gesundheitsamt", "Kein Gesundheitsamt eingerichtet (SACHSEN_GESUNDHEITSAMT). Das Feld bleibt im Formular leer.")
    if not m.melder_name:
        fehler("melder_name", "Meldende Ärztin/meldender Arzt fehlt.")
    return p
