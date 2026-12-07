"""Landesmeldung Sachsen (SächsIfSMeldeVO): Formular als PDF und Datensatz für das Gesundheitsamt.

Diese Krankheiten können (Stand 3.0.0 der DEMIS-Pakete) nicht über DEMIS gemeldet werden. Der Meldeassistent
füllt deshalb das amtliche „Arzt-Meldeformular“ der LUA Sachsen (Stand August 2024) aus und erzeugt zusätzlich
einen maschinenlesbaren Datensatz (JSON). Übermittelt wird über einen austauschbaren Übermittler (Herunterladen,
Ablageordner; später KIM).

- ``modell``       Felder des Formulars und Prüfung
- ``vorbelegung``  Vorbelegung aus dem KIS
- ``pdf``          PDF auf der Vorlage ``vorlagen/LUA-HM-Arzt-Meldebogen.pdf``
- ``datensatz``    JSON-Datensatz (versioniert)
- ``uebermittlung`` Übermittler
"""

from .modell import FORMULAR_STAND, Landesmeldung, Pruefpunkt, pruefe
from .vorbelegung import vorbelegung

__all__ = ["FORMULAR_STAND", "Landesmeldung", "Pruefpunkt", "pruefe", "vorbelegung"]
