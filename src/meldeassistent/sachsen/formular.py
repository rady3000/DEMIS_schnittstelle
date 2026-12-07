"""Eingaben aus dem HTML-Formular in eine Landesmeldung übernehmen (reine Logik, ohne HTTP).

Unverständliche Eingaben (z. B. ein Datum „31.02.2026“) werden nicht still verworfen, sondern in
``ungueltig`` zurückgegeben und im Formular mit Fehlermeldung wieder angezeigt.
"""

from __future__ import annotations

from datetime import date

from meldeassistent.web.anzeige import datum_aus_eingabe

from .modell import ANKREUZ, AUSWAHL, DATUMSFELDER, JANEIN, SOFORTMASSNAHMEN, TEXTFELDER, Landesmeldung

# Felder, die nur aus Konfiguration/Regelwerk kommen und im Formular nicht geändert werden können
FEST = {"regel", "grundlage", "erlaubte_meldearten", "icd_code", "krankenhaus_anschrift", "melder_name", "melder_telefon", "gesundheitsamt", "datum"}


def _text(roh: str, hoechstens: int) -> str | None:
    # Steuerzeichen entfernen (außer Zeilenumbruch); Zeilenumbrüche werden im PDF zu Leerzeichen
    sauber = "".join(z for z in roh if z == "\n" or z >= " ").replace("\r", "")
    sauber = " ".join(sauber.split())
    return sauber[:hoechstens] or None


def _datum(roh: str) -> date | None | str:
    roh = roh.strip()
    if not roh:
        return None
    iso = datum_aus_eingabe(roh)
    if iso is None or len(iso) != 10:
        return "ungueltig"
    return date.fromisoformat(iso)


def wende_formular_an(meldung: Landesmeldung, daten: dict[str, list[str]]) -> tuple[Landesmeldung, dict[str, str]]:
    """Neue Landesmeldung mit den Formulareingaben und die nicht verstandenen Eingaben (Feld -> Text)."""
    werte = meldung.model_dump()
    ungueltig: dict[str, str] = {}

    def eins(feld: str) -> str:
        return (daten.get(feld) or [""])[0]

    for feld, (_, laenge) in TEXTFELDER.items():
        if feld in daten:
            werte[feld] = _text(eins(feld), laenge)
    for feld in DATUMSFELDER:
        if feld in daten:
            wert = _datum(eins(feld))
            if wert == "ungueltig":
                ungueltig[feld] = eins(feld)[:20]
            else:
                werte[feld] = wert
    for feld in JANEIN:
        if feld in daten:
            werte[feld] = {"ja": True, "nein": False}.get(eins(feld))
    for feld, (_, optionen) in AUSWAHL.items():
        if feld in daten:
            wert = eins(feld)
            werte[feld] = wert if wert in optionen else None
    # Ankreuzfelder: Der Browser schickt nur angekreuzte. "_ankreuz" zeigt an, dass der Abschnitt im Formular war.
    if "_ankreuz" in daten:
        for feld in ANKREUZ:
            werte[feld] = eins(feld) == "ja"
        werte["sofortmassnahmen"] = tuple(k for k in SOFORTMASSNAHMEN if k in (daten.get("sofortmassnahme") or []))
    if "impfungen_anzahl" in daten:
        roh = eins("impfungen_anzahl").strip()
        if not roh:
            werte["impfungen_anzahl"] = None
        elif roh.isdigit() and int(roh) <= 20:
            werte["impfungen_anzahl"] = int(roh)
        else:
            ungueltig["impfungen_anzahl"] = roh[:20]
    for feld in FEST:
        werte[feld] = getattr(meldung, feld)
    return Landesmeldung.model_validate(werte), ungueltig
