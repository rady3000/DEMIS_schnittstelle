"""Übermittlung der Landesmeldung an das Gesundheitsamt: austauschbare Übermittler.

- ``Herunterladen`` (Standard): PDF und Datensatz werden nur im Arbeitsspeicher erzeugt und einmalig zum
  Herunterladen angeboten. Die Ärztin/der Arzt übermittelt selbst (Fax oder sicherer Weg nach Absprache
  mit dem Gesundheitsamt).
- ``Ablageordner`` (``SACHSEN_ABLAGE=/pfad``): zusätzlich Ablage in einem Ordner, den z. B. die Poststelle
  oder ein späterer KIM-Versand abholt. Dateinamen enthalten nur die Vorgangsnummer, keine Patientendaten.
- KIM (Kommunikation im Medizinwesen) folgt, sobald die Gesundheitsämter Adressen dafür nennen.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class UebermittlungFehler(Exception):
    pass


@dataclass(frozen=True)
class Paket:
    vorgang: str
    pdf: bytes = field(repr=False)
    datensatz: bytes = field(repr=False)

    @property
    def dateiname(self) -> str:
        return f"Landesmeldung-{self.vorgang}"


@dataclass(frozen=True)
class Ergebnis:
    beschreibung: str  # verständlich, für die Bestätigungsseite
    abgelegt: bool = False


class Uebermittler(Protocol):
    beschreibung: str

    def uebermittle(self, paket: Paket) -> Ergebnis: ...


class Herunterladen:
    beschreibung = "Herunterladen (PDF ausdrucken oder faxen bzw. auf dem vereinbarten sicheren Weg senden)"

    def uebermittle(self, paket: Paket) -> Ergebnis:
        return Ergebnis("PDF und Datensatz stehen zum Herunterladen bereit. Bitte an das Gesundheitsamt übermitteln.")


class Ablageordner:
    def __init__(self, ordner: Path):
        self.ordner = ordner
        self.beschreibung = "Ablage im Übergabeordner (und Herunterladen)"

    def uebermittle(self, paket: Paket) -> Ergebnis:
        if not self.ordner.is_dir():
            raise UebermittlungFehler("Der Übergabeordner für Landesmeldungen ist nicht erreichbar. Bitte die IT informieren.")
        try:
            for endung, inhalt in (("pdf", paket.pdf), ("json", paket.datensatz)):
                ziel = self.ordner / f"{paket.dateiname}.{endung}"
                if ziel.exists():
                    raise UebermittlungFehler("Diese Landesmeldung liegt bereits im Übergabeordner.")
                # erst unter Zwischennamen schreiben, dann umbenennen: Abholer sehen nie halbe Dateien
                zwischen = self.ordner / f".{paket.dateiname}.{endung}.tmp"
                fd = os.open(zwischen, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as datei:
                    datei.write(inhalt)
                    datei.flush()
                    os.fsync(datei.fileno())
                os.replace(zwischen, ziel)
        except OSError as fehler:
            raise UebermittlungFehler(f"Ablage im Übergabeordner fehlgeschlagen ({fehler.strerror}). Bitte die IT informieren.") from None
        return Ergebnis("PDF und Datensatz liegen im Übergabeordner und stehen zusätzlich zum Herunterladen bereit.", abgelegt=True)


def erzeuge_uebermittler(umgebung: dict[str, str] | None = None) -> Uebermittler:
    env = os.environ if umgebung is None else umgebung
    ordner = env.get("SACHSEN_ABLAGE")
    if ordner:
        pfad = Path(ordner)
        if not pfad.is_dir():
            raise UebermittlungFehler(f"SACHSEN_ABLAGE: Ordner {pfad} existiert nicht.")
        return Ablageordner(pfad)
    return Herunterladen()


def gesundheitsamt_aus_umgebung(umgebung: dict[str, str] | None = None) -> tuple[str, ...]:
    """SACHSEN_GESUNDHEITSAMT: Zeilen durch „|“ getrennt, z. B. 'Gesundheitsamt Chemnitz|Am Rathaus 8|09111 Chemnitz|Fax ...'."""
    env = os.environ if umgebung is None else umgebung
    return tuple(z.strip() for z in env.get("SACHSEN_GESUNDHEITSAMT", "").split("|") if z.strip())
