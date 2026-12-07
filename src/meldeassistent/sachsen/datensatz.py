"""Der maschinenlesbare Datensatz zur Landesmeldung (JSON), versioniert.

Format ``meldeassistent/landesmeldung-sachsen`` Version 1. Die Feldbeschreibung liegt als JSON-Schema in
``docs/landesmeldung-sachsen.schema.json`` (wird mit ``python -m meldeassistent.sachsen.datensatz --schema``
neu erzeugt; ein Test prüft, dass die Datei aktuell ist).

Neue Felder dürfen in derselben Version ergänzt werden (Empfänger müssen unbekannte Felder ignorieren).
Werden Felder umbenannt, entfernt oder in ihrer Bedeutung geändert, steigt die Version.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from .modell import FORMULAR_STAND, Landesmeldung

FORMAT = "meldeassistent/landesmeldung-sachsen"
VERSION = 1
SCHEMA_DATEI = Path(__file__).resolve().parents[3] / "docs" / "landesmeldung-sachsen.schema.json"


def erzeuge_datensatz(m: Landesmeldung, vorgang: str, erstellt: datetime, test: bool = False) -> dict:
    return {
        "format": FORMAT,
        "version": VERSION,
        "test": test,
        "formular": FORMULAR_STAND,
        "vorgang": vorgang,
        "erstellt": erstellt.isoformat(timespec="seconds"),
        "meldung": m.model_dump(mode="json"),
    }


def als_json(datensatz: dict) -> bytes:
    return json.dumps(datensatz, ensure_ascii=False, indent=2, sort_keys=False).encode("utf-8")


def lies_datensatz(inhalt: bytes) -> tuple[str, Landesmeldung]:
    """Liest einen Datensatz wieder ein (z. B. beim Empfänger). Gibt Vorgang und Meldung zurück."""
    daten = json.loads(inhalt)
    if daten.get("format") != FORMAT:
        raise ValueError("Kein Datensatz einer Landesmeldung Sachsen.")
    if daten.get("version") != VERSION:
        raise ValueError(f"Version {daten.get('version')} wird nicht unterstützt (erwartet: {VERSION}).")
    # Unbekannte Felder (aus neueren Programmversionen derselben Version) werden ignoriert
    bekannt = set(Landesmeldung.model_fields)
    meldung = {k: v for k, v in daten["meldung"].items() if k in bekannt}
    return daten["vorgang"], Landesmeldung.model_validate(meldung)


def json_schema() -> dict:
    schema = Landesmeldung.model_json_schema()
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Landesmeldung Sachsen (Datensatz des Meldeassistenten)",
        "description": f"Format {FORMAT}, Version {VERSION}. Felder wie im {FORMULAR_STAND}.",
        "type": "object",
        "required": ["format", "version", "formular", "vorgang", "erstellt", "meldung"],
        "properties": {
            "format": {"const": FORMAT},
            "version": {"const": VERSION},
            "test": {"type": "boolean", "description": "true: Testmeldung mit erfundenen Daten, keine echte Meldung"},
            "formular": {"type": "string"},
            "vorgang": {"type": "string", "description": "Vorgangsnummer (wie im Audit-Log)"},
            "erstellt": {"type": "string", "format": "date-time"},
            "meldung": {"$ref": "#/$defs/Landesmeldung"},
        },
        "$defs": {**schema.pop("$defs", {}), "Landesmeldung": schema},
    }


def schema_text() -> str:
    return json.dumps(json_schema(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    if sys.argv[1:] == ["--schema"]:
        SCHEMA_DATEI.write_text(schema_text(), encoding="utf-8")
        print(f"geschrieben: {SCHEMA_DATEI}")
    else:
        print("Aufruf: python -m meldeassistent.sachsen.datensatz --schema")
