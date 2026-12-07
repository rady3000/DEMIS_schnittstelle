"""Vorbelegung der Landesmeldung aus dem KIS und der Konfiguration.

Nur was das KIS sicher liefert, wird eingetragen. Jede vorbelegte Angabe wird in ``herkunft`` als „kis“
markiert, damit die Oberfläche sie kennzeichnen kann (die Ärztin/der Arzt prüft und kann alles ändern).
"""

from __future__ import annotations

from datetime import date, datetime

from meldeassistent.demis.angaben import Melder, MelderKonfig
from meldeassistent.modell import Geschlecht, KisFall, Verstorben
from meldeassistent.modell.kis import vergleichswert
from meldeassistent.regelwerk import Bewertung, Meldeweg, standard_regelwerk

from .modell import Landesmeldung

GESCHLECHT = {Geschlecht.MAENNLICH: "maennlich", Geschlecht.WEIBLICH: "weiblich", Geschlecht.DIVERS: "divers"}


def _tag(wert: datetime | date | None) -> date | None:
    if wert is None:
        return None
    return wert.date() if isinstance(wert, datetime) else wert


def _anschrift(fall: KisFall) -> str | None:
    a = fall.patient.adresse
    if a is None:
        return None
    strasse = " ".join(filter(None, (a.strasse, a.hausnummer))) or ", ".join(a.zeilen)
    ort = " ".join(filter(None, (a.plz, a.ort)))
    land = a.land if a.land and a.land.upper() not in ("DE", "DEU", "DEUTSCHLAND") else None
    return ", ".join(filter(None, (strasse, ort, land))) or None


def erlaubte_meldearten(regel: str) -> tuple[str, ...]:
    """Meldearten (V/E/T) des sächsischen Ziels einer Regel laut Regelwerk."""
    rw = standard_regelwerk()
    for r in (*rw.regeln, *((rw.tod_sonstige,) if rw.tod_sonstige else ())):
        if r.schluessel == regel:
            for z in (r.ziel, r.sonst):
                if z is not None and z.weg is Meldeweg.SACHSEN:
                    return tuple(a for a in "VET" if a in z.meldepflicht)
    return ("E", "T")


def _krankheit(b: Bewertung) -> str | None:
    """Bezeichnung wie im Landesformular, ergänzt um die auslösende Diagnose (ICD-Code und Klartext)."""
    d = b.diagnose
    zusatz = " ".join(filter(None, (d.icd_code, d.icd_text or d.freitext))) if d else ""
    text = f"{b.krankheit} ({zusatz})" if b.krankheit and zusatz else (b.krankheit or zusatz or None)
    return text[:200] if text else None


def krankenhaus_zeilen(konfig: MelderKonfig) -> tuple[str, ...]:
    e = konfig.einrichtung
    zeilen = [e.name, e.anschrift.strasse, f"{e.anschrift.plz} {e.anschrift.ort}", f"Tel. {e.telefon}"]
    if e.email:
        zeilen.append(e.email)
    return tuple(zeilen)


def vorbelegung(
    fall: KisFall, bewertung: Bewertung, konfig: MelderKonfig, melder: Melder, gesundheitsamt: tuple[str, ...], heute: date,
) -> tuple[Landesmeldung, set[str]]:
    """Landesmeldung aus KIS-Fall und Bewertung. Gibt die Meldung und die Namen der aus dem KIS belegten Felder zurück."""
    p, a = fall.patient, fall.aufenthalt
    d = bewertung.diagnose
    werte: dict = {}

    werte["nachname"], werte["vorname"] = p.nachname, p.vorname
    werte["geburtsdatum"] = p.geburtsdatum
    werte["geschlecht"] = GESCHLECHT.get(p.geschlecht)
    werte["hauptwohnsitz"] = _anschrift(fall)
    werte["kontakt"] = ", ".join(filter(None, (p.telefon, p.email))) or None
    if a.laufend:
        station = a.aktuelle_station
        werte["aufenthaltsort"] = konfig.einrichtung.name + (f", {station}" if station else "")

    if d is not None:
        werte["erkrankt_am"] = d.erkrankungsbeginn
        werte["icd_code"] = d.icd_code
    if p.verstorben is Verstorben.JA:
        werte["gestorben_am"] = _tag(p.verstorben_am)

    # Der Fall stammt aus dem stationären KIS: Einweisung ins Krankenhaus ist damit gegeben
    werte["krankenhaus"] = True
    werte["aufnahme_am"] = _tag(a.beginn)
    if a.abschnitte:  # ohne Abschnitte ist ITS unbekannt (nicht "nein")
        werte["its"] = a.hatte_intensivstation
    if not a.laufend and not a.entlassen_wegen_tod:
        werte["entlassen_am"] = _tag(a.ende)

    if fall.laborbefunde:
        mit_datum = [b for b in fall.laborbefunde if b.datum]
        befund = max(mit_datum, key=lambda b: vergleichswert(b.datum)) if mit_datum else fall.laborbefunde[-1]
        werte["labordaten"] = "; ".join(
            f"{b.untersuchung or 'Befund'}: {b.ergebnis or 'Ergebnis nicht angegeben'}" for b in fall.laborbefunde
        )
        werte["diagnostiziert_am"] = _tag(befund.datum)
        werte["labor"] = befund.labor or (konfig.hauslabor.name if konfig.hauslabor else None)
        werte["labornummer"] = befund.labornummer

    kis_felder = {k for k, v in werte.items() if v is not None and k != "icd_code"}
    meldung = Landesmeldung(
        regel=bewertung.regel,
        grundlage=bewertung.grundlage,
        erlaubte_meldearten=erlaubte_meldearten(bewertung.regel),
        meldeart=bewertung.meldeart,
        krankheit=_krankheit(bewertung),
        krankenhaus_anschrift=krankenhaus_zeilen(konfig),
        melder_name=f"{melder.vorname} {melder.nachname}",
        melder_telefon=melder.telefon,
        gesundheitsamt=gesundheitsamt,
        datum=heute,
        **werte,
    )
    return meldung, kis_felder
