"""Das amtliche Arzt-Meldeformular (LUA Sachsen, Stand August 2024) als ausgefülltes PDF.

Die Vorlage ``vorlagen/LUA-HM-Arzt-Meldebogen.pdf`` ist kein ausfüllbares Formular. Deshalb wird eine Textebene
(reportlab) passgenau über Seite 1 gelegt (pypdf). Die Koordinaten wurden mit pdfplumber aus der Vorlage
gemessen (Einheit: Punkt, ``oben`` = Abstand vom oberen Seitenrand wie in pdfplumber).

Passt ein Text nicht in sein Feld, wird er gekürzt mit „(s. Beiblatt)“ eingetragen und vollständig auf einem
Beiblatt (Seite 3) wiederholt. So geht nie stillschweigend etwas verloren.

Schrift: Helvetica (Zeichensatz Windows-1252). Zeichen außerhalb davon (z. B. „ł“) werden im PDF ersetzt
(„l“); der JSON-Datensatz enthält immer den Originaltext.
"""

from __future__ import annotations

import hashlib
import io
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import Color, black
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .modell import MELDEART_TEXT, TEXTFELDER, Landesmeldung

VORLAGE = Path(__file__).resolve().parents[3] / "vorlagen" / "LUA-HM-Arzt-Meldebogen.pdf"
# Prüfsumme der gemessenen Vorlage: Ändert die LUA das Formular, passen die Koordinaten nicht mehr.
VORLAGE_PRUEFSUMME = "153ca369a5cf2da7def1f84548e8c3b84e34295683ed8c4ae4ce447f99f7e429"
SCHRIFT, FETT = "Helvetica", "Helvetica-Bold"
BLAU = Color(0.05, 0.15, 0.55)  # Eintragungen in Blau, damit sie sich vom Vordruck abheben

# ---- Koordinaten (gemessen) -------------------------------------------------------------------------------
# Kästchen für Ziffern: Grenzen der Zellen (x) und Oberkante/Höhe
GEB_ZELLEN = (207.5, 218.1, 228.9, 239.7, 250.6, 261.4, 269.2)
LINKS_ZELLEN = (109.4, 121.3, 133.1, 145.0, 157.0, 168.7, 180.6)
RECHTS_ZELLEN = (250.8, 262.7, 274.6, 286.3, 298.2, 310.0, 321.6)
DIAG_ZELLEN = (100.1, 111.1, 121.9, 132.8, 143.5, 153.7, 164.4)
IMPF_ZELLEN = (414.4, 425.7, 437.5, 449.2, 460.6, 472.5, 483.3)
LABNR_ZELLEN = (420.7, 433.9, 447.2, 460.6, 473.8, 485.1, 496.5, 507.4, 517.6)
DATUM_ZEILE = {  # Feld -> (Zellen, oben, Höhe)
    "geburtsdatum": (GEB_ZELLEN, 69.0, 11.3),
    "erkrankt_am": (LINKS_ZELLEN, 281.0, 10.0),
    "gestorben_am": (LINKS_ZELLEN, 302.5, 10.5),
    "erste_konsultation": (LINKS_ZELLEN, 323.5, 10.5),
    "aufnahme_am": (RECHTS_ZELLEN, 302.5, 10.5),
    "entlassen_am": (RECHTS_ZELLEN, 377.5, 11.5),
    "diagnostiziert_am": (DIAG_ZELLEN, 474.0, 11.4),
    "letzte_impfung": (IMPF_ZELLEN, 536.0, 11.4),
}
# Ankreuzkästchen: (x0, x1, oben, unten)
KREUZ = {
    ("geschlecht", "maennlich"): (56.4, 67.8, 198.0, 208.8),
    ("geschlecht", "weiblich"): (125.2, 136.2, 198.0, 208.8),
    ("geschlecht", "divers"): (207.5, 218.1, 198.0, 208.8),
    ("meldeart", "E"): (56.6, 67.6, 215.0, 225.8),
    ("meldeart", "V"): (125.2, 136.2, 215.0, 225.8),
    ("meldeart", "T"): (56.6, 67.6, 232.0, 242.8),
    ("krankenhaus", True): (262.7, 274.6, 279.5, 291.0),
    ("krankenhaus", False): (298.2, 310.0, 279.5, 291.0),
    ("its", True): (262.7, 274.6, 323.5, 334.0),
    ("its", False): (298.2, 310.0, 323.5, 334.0),
    ("beatmung", True): (262.7, 274.6, 355.5, 368.0),
    ("beatmung", False): (298.2, 310.0, 355.5, 368.0),
    ("abgesondert", True): (121.3, 133.1, 377.5, 389.0),
    ("abgesondert", False): (157.0, 168.7, 377.5, 389.0),
    ("impfstatus", "unbekannt"): (117.0, 125.5, 523.5, 532.0),
    ("impfstatus", "ungeimpft"): (117.0, 125.5, 538.5, 547.0),
    ("impfstatus", "unvollstaendig"): (282.0, 290.5, 523.5, 532.0),
    ("impfstatus", "vollstaendig"): (282.0, 290.5, 538.5, 547.0),
    ("taetigkeit_medizin", True): (282.0, 290.5, 578.5, 587.0),
    ("taetigkeit_lebensmittel", True): (282.0, 290.5, 606.5, 615.0),
    ("betreuung_einrichtung", True): (282.0, 290.5, 635.5, 644.0),
    ("spende", "ja"): (95.6, 106.7, 667.0, 677.8),
    ("spende", "nein"): (138.4, 149.5, 667.0, 677.8),
    ("spende", "unbekannt"): (194.4, 205.6, 667.0, 677.8),
}
SOFORT = {"a": (121.9, 132.8), "b": (133.4, 145.2), "c": (145.8, 157.1), "d": (180.0, 191.9), "e": (192.4, 204.6)}
SOFORT_OBEN, SOFORT_UNTEN = 727.0, 737.8
# Textfelder: (x, oben, Breite, Höhe, Schriftgröße)
TEXT = {
    "patient": (51.0, 100.0, 214.0, 43.0, 9.0),
    "aufenthaltsort": (62.0, 155.0, 203.0, 38.0, 8.5),
    "krankheit": (128.0, 250.0, 424.0, 22.0, 9.5),
    "geburtsland_staatsangehoerigkeit": (412.0, 291.0, 140.0, 10.0, 8.0),
    "taetigkeit": (336.0, 316.0, 216.0, 10.0, 8.0),
    "arbeitsstelle": (436.0, 326.0, 116.0, 30.0, 7.5),
    "krankenhaus_anschrift": (336.0, 368.0, 216.0, 40.0, 7.5),
    "gesundheitsamt": (275.0, 109.5, 275.0, 32.0, 8.5),
    "symptome": (212.0, 420.0, 340.0, 22.0, 8.5),
    "labordaten": (182.0, 450.0, 370.0, 18.0, 8.5),
    "labor": (232.0, 477.0, 180.0, 10.0, 8.0),
    "impfungen_anzahl": (420.0, 519.0, 30.0, 10.0, 9.0),
    "einrichtung": (308.0, 570.0, 244.0, 78.0, 8.0),
    "herkunft_tb_hep": (259.0, 668.0, 292.0, 20.0, 8.0),
    "epi_hinweise": (54.0, 703.0, 498.0, 19.0, 8.0),
    "unterschrift": (232.0, 741.0, 180.0, 14.0, 8.0),
    "stempel": (418.0, 744.0, 134.0, 30.0, 7.0),
}


def _zeichen(text: str) -> str:
    """Text auf den Zeichensatz der Standardschrift bringen (Windows-1252)."""
    ergebnis = []
    for z in text:
        try:
            z.encode("cp1252")
            ergebnis.append(z)
        except UnicodeEncodeError:
            ohne = "".join(c for c in unicodedata.normalize("NFKD", z) if not unicodedata.combining(c))
            try:
                ohne.encode("cp1252")
                ergebnis.append(ohne or "?")
            except UnicodeEncodeError:
                ergebnis.append({"ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i"}.get(z, "?"))
    return "".join(ergebnis)


def _umbrechen(text: str, breite: float, groesse: float, schrift: str = SCHRIFT) -> list[str]:
    zeilen: list[str] = []
    for absatz in text.split("\n"):
        aktuell = ""
        for wort in absatz.split():
            versuch = f"{aktuell} {wort}".strip()
            if stringWidth(versuch, schrift, groesse) <= breite:
                aktuell = versuch
                continue
            if aktuell:
                zeilen.append(aktuell)
            # sehr lange Wörter hart trennen
            while stringWidth(wort, schrift, groesse) > breite:
                teil = wort
                while len(teil) > 1 and stringWidth(teil, schrift, groesse) > breite:
                    teil = teil[:-1]
                zeilen.append(teil)
                wort = wort[len(teil):]
            aktuell = wort
        if aktuell:
            zeilen.append(aktuell)
    return zeilen


@dataclass
class _Ebene:
    c: Canvas
    hoehe: float
    beiblatt: list[tuple[str, str]] = field(default_factory=list)

    def y(self, oben: float, groesse: float) -> float:
        """Grundlinie für Text, dessen Oberkante bei ``oben`` liegt."""
        return self.hoehe - oben - groesse * 0.78

    def text(self, x: float, oben: float, text: str, groesse: float, schrift: str = SCHRIFT) -> None:
        self.c.setFont(schrift, groesse)
        self.c.drawString(x, self.y(oben, groesse), text)

    def feld(self, name: str, text: str | None, titel: str | None = None, fett_erste: bool = False) -> None:
        """Mehrzeiliges Textfeld; verkleinert die Schrift bis 6,5 pt und nutzt sonst das Beiblatt."""
        if not text:
            return
        x, oben, breite, hoehe, groesse = TEXT[name]
        text = _zeichen(text)
        g = groesse
        while True:
            zeilen = _umbrechen(text, breite, g)
            abstand = g * 1.12
            if len(zeilen) * abstand <= hoehe + 0.5 or g <= 6.5:
                break
            g = round(g - 0.5, 1)
        passend = max(1, int((hoehe + 0.5) // abstand))
        if len(zeilen) > passend:
            hinweis = " (s. Beiblatt)"
            letzte = zeilen[passend - 1]
            while letzte and stringWidth(letzte + " …" + hinweis, SCHRIFT, g) > breite:
                letzte = letzte[:-1]
            zeilen = zeilen[: passend - 1] + [letzte.rstrip() + " …" + hinweis]
            self.beiblatt.append((titel or name, text))
        for i, zeile in enumerate(zeilen):
            self.text(x, oben + i * abstand, zeile, g, FETT if (fett_erste and i == 0) else SCHRIFT)

    def ziffern(self, zellen: tuple[float, ...], oben: float, hoehe: float, zeichen: str, groesse: float = 8.5) -> None:
        self.c.setFont(SCHRIFT, groesse)
        y = self.hoehe - oben - hoehe / 2 - groesse * 0.35
        for i, z in enumerate(zeichen[: len(zellen) - 1]):
            mitte = (zellen[i] + zellen[i + 1]) / 2
            self.c.drawCentredString(mitte, y, z)

    def datum(self, feld: str, wert: date | None) -> None:
        if wert is None:
            return
        zellen, oben, hoehe = DATUM_ZEILE[feld]
        self.ziffern(zellen, oben, hoehe, wert.strftime("%d%m%y"))

    def kreuz(self, x0: float, x1: float, oben: float, unten: float) -> None:
        rand = min(x1 - x0, unten - oben) * 0.2
        y0, y1 = self.hoehe - unten + rand, self.hoehe - oben - rand
        self.c.setLineWidth(1.1)
        self.c.line(x0 + rand, y0, x1 - rand, y1)
        self.c.line(x0 + rand, y1, x1 - rand, y0)

    def kreis(self, x0: float, x1: float, oben: float, unten: float) -> None:
        self.c.setLineWidth(1.0)
        self.c.ellipse(x0 - 0.5, self.hoehe - unten - 0.5, x1 + 0.5, self.hoehe - oben + 0.5, stroke=1, fill=0)


def _stempel(zeilen: tuple[str, ...]) -> str:
    """Anschrift kompakt für das kleine Stempelfeld: Name / Straße, PLZ Ort / Telefon."""
    if len(zeilen) < 3:
        return "\n".join(zeilen)
    return "\n".join((zeilen[0], f"{zeilen[1]}, {zeilen[2]}", *zeilen[3:]))


def _patient_text(m: Landesmeldung) -> str:
    zeilen = [f"{m.nachname or ''}, {m.vorname or ''}".strip(", ")]
    if m.hauptwohnsitz:
        zeilen.append(m.hauptwohnsitz)
    if m.kontakt:
        zeilen.append(m.kontakt)
    return "\n".join(zeilen)


def _ebene_seite1(m: Landesmeldung, breite: float, hoehe: float, vorgang: str, entwurf: bool) -> tuple[bytes, list[tuple[str, str]]]:
    puffer = io.BytesIO()
    c = Canvas(puffer, pagesize=(breite, hoehe), pageCompression=1)
    e = _Ebene(c, hoehe)
    c.setFillColor(BLAU)
    c.setStrokeColor(BLAU)

    e.feld("patient", _patient_text(m), "Name, Vorname, Hauptwohnsitz, Kontaktdaten", fett_erste=True)
    e.feld("aufenthaltsort", m.aufenthaltsort, TEXTFELDER["aufenthaltsort"][0])
    e.feld("gesundheitsamt", "\n".join(m.gesundheitsamt), "Gesundheitsamt")
    e.feld("krankheit", m.krankheit, TEXTFELDER["krankheit"][0])
    for feld in DATUM_ZEILE:
        e.datum(feld, getattr(m, feld))
    for (feld, wert), kasten in KREUZ.items():
        if getattr(m, feld) == wert and getattr(m, feld) is not None:
            e.kreuz(*kasten)
    for feld in ("geburtsland_staatsangehoerigkeit", "taetigkeit", "arbeitsstelle", "symptome", "labordaten", "labor", "einrichtung", "herkunft_tb_hep", "epi_hinweise"):
        e.feld(feld, getattr(m, feld), TEXTFELDER[feld][0])
    e.feld("krankenhaus_anschrift", "\n".join(m.krankenhaus_anschrift), "Anschrift und Kontaktdaten des Krankenhauses")
    if m.labornummer:
        nummer = _zeichen(m.labornummer)
        if len(nummer) <= len(LABNR_ZELLEN) - 1:
            e.ziffern(LABNR_ZELLEN, 474.0, 11.4, nummer, 8.0)
        else:
            e.text(LABNR_ZELLEN[0] + 1, 476.0, nummer[:24], 6.5)
    if m.impfungen_anzahl is not None:
        e.feld("impfungen_anzahl", str(m.impfungen_anzahl))
    for k in m.sofortmassnahmen:
        e.kreis(*SOFORT[k], SOFORT_OBEN, SOFORT_UNTEN)
    datum = m.datum.strftime("%d.%m.%Y") if m.datum else ""
    e.feld("unterschrift", f"{datum}  {m.melder_name or ''}" + (f", Tel. {m.melder_telefon}" if m.melder_telefon else ""))
    e.feld("stempel", _stempel(m.krankenhaus_anschrift), "Stempel (Krankenhaus)")

    c.setFillColor(black)
    c.setFont(SCHRIFT, 6)
    c.drawString(42, hoehe - 812, _zeichen(f"Ausgefüllt mit dem Meldeassistenten · Vorgang {vorgang}" + (" · siehe Beiblatt (Seite 3)" if e.beiblatt else "")))
    if entwurf:
        _wasserzeichen(c, breite, hoehe)
    c.showPage()
    c.save()
    return puffer.getvalue(), e.beiblatt


def _wasserzeichen(c: Canvas, breite: float, hoehe: float) -> None:
    c.saveState()
    c.setFillColor(Color(0.8, 0.1, 0.1, alpha=0.18))
    c.setFont(FETT, 64)
    c.translate(breite / 2, hoehe / 2)
    c.rotate(50)
    c.drawCentredString(0, 0, "ENTWURF")
    c.setFont(FETT, 18)
    c.drawCentredString(0, -30, "nicht an das Gesundheitsamt senden")
    c.restoreState()


TESTKOPF = "TESTMELDUNG – ausschließlich erfundene Testdaten – keine echte Meldung, bitte nicht bearbeiten"


def _testkopf(c: Canvas, breite: float, hoehe: float) -> None:
    c.saveState()
    c.setFillColor(Color(0.8, 0.05, 0.05))
    c.setFont(FETT, 9)
    c.drawCentredString(breite / 2, hoehe - 14, _zeichen(TESTKOPF))
    c.restoreState()


def _beiblatt(m: Landesmeldung, eintraege: list[tuple[str, str]], breite: float, hoehe: float, vorgang: str, entwurf: bool) -> bytes:
    puffer = io.BytesIO()
    c = Canvas(puffer, pagesize=(breite, hoehe), pageCompression=1)
    e = _Ebene(c, hoehe)
    oben = 50.0
    e.text(52, oben, "Beiblatt zum Arzt-Meldeformular (SächsIfSMeldeVO)", 13, FETT)
    oben += 22
    geb = m.geburtsdatum.strftime("%d.%m.%Y") if m.geburtsdatum else "–"
    e.text(52, oben, _zeichen(f"Patient/in: {m.nachname or ''}, {m.vorname or ''}, geb. {geb}"), 10)
    oben += 14
    kopf = _zeichen(f"Krankheit: {m.krankheit or '–'} · Meldung wegen: {MELDEART_TEXT.get(m.meldeart or '', '–')}")
    for zeile in _umbrechen(kopf, breite - 104, 9):
        e.text(52, oben, zeile, 9)
        oben += 11
    oben += 13
    for titel, text in eintraege:
        if oben > hoehe - 80:
            c.showPage()
            oben = 50.0
        e.text(52, oben, _zeichen(titel), 9.5, FETT)
        oben += 14
        for zeile in _umbrechen(text, breite - 104, 9.5):
            if oben > hoehe - 60:
                c.showPage()
                oben = 50.0
            e.text(52, oben, zeile, 9.5)
            oben += 12
        oben += 10
    c.setFont(SCHRIFT, 6)
    c.drawString(42, hoehe - 812, _zeichen(f"Ausgefüllt mit dem Meldeassistenten · Vorgang {vorgang}"))
    if entwurf:
        _wasserzeichen(c, breite, hoehe)
    c.showPage()
    c.save()
    return puffer.getvalue()


class VorlageFehlt(Exception):
    pass


def pruefe_vorlage(pfad: Path = VORLAGE) -> PdfReader:
    if not pfad.is_file():
        raise VorlageFehlt(f"Die Formularvorlage fehlt: {pfad}. Bitte das Repository vollständig auschecken.")
    inhalt = pfad.read_bytes()
    if hashlib.sha256(inhalt).hexdigest() != VORLAGE_PRUEFSUMME:
        raise VorlageFehlt(
            "Die Formularvorlage wurde geändert. Die Positionen der Eintragungen müssen neu vermessen werden "
            "(siehe sachsen/pdf.py), bevor das Formular verwendet werden kann."
        )
    return PdfReader(io.BytesIO(inhalt))


def erzeuge_pdf(m: Landesmeldung, vorgang: str, entwurf: bool = False, vorlage: Path = VORLAGE, test: bool = False) -> bytes:
    """Das ausgefüllte Formular (2 Seiten wie die Vorlage, bei Bedarf mit Beiblatt).

    ``test``: Testbetrieb. Jede Seite trägt oben in Rot „TESTMELDUNG“, damit ein Empfänger sie nie für echt hält.
    """
    schreiber = PdfWriter(clone_from=pruefe_vorlage(vorlage))
    seite1, seite2 = schreiber.pages[0], schreiber.pages[1]
    breite, hoehe = float(seite1.mediabox.width), float(seite1.mediabox.height)
    ebene, beiblatt = _ebene_seite1(m, breite, hoehe, vorgang, entwurf)
    seite1.merge_page(PdfReader(io.BytesIO(ebene)).pages[0])
    if entwurf:
        puffer = io.BytesIO()
        c = Canvas(puffer, pagesize=(breite, hoehe))
        _wasserzeichen(c, breite, hoehe)
        c.showPage()
        c.save()
        seite2.merge_page(PdfReader(io.BytesIO(puffer.getvalue())).pages[0])
    if beiblatt:
        for seite in PdfReader(io.BytesIO(_beiblatt(m, beiblatt, breite, hoehe, vorgang, entwurf))).pages:
            schreiber.add_page(seite)
    if test:
        puffer = io.BytesIO()
        c = Canvas(puffer, pagesize=(breite, hoehe))
        _testkopf(c, breite, hoehe)
        c.showPage()
        c.save()
        kopf = PdfReader(io.BytesIO(puffer.getvalue())).pages[0]
        for seite in schreiber.pages:
            seite.merge_page(kopf)
    # Metadaten ohne Patientenbezug (die der Vorlage werden ersetzt)
    schreiber.metadata = None
    schreiber.add_metadata({"/Title": ("TEST – " if test else "") + "Arzt-Meldeformular Sachsen" + (" (ENTWURF)" if entwurf else ""), "/Producer": "Meldeassistent", "/Creator": "Meldeassistent"})
    ausgabe = io.BytesIO()
    schreiber.write(ausgabe)
    return ausgabe.getvalue()
