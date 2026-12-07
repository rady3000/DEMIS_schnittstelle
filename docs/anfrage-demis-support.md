# E-Mail an die DEMIS-Geschäftsstelle (Entwurf)

**An:** demis-support@rki.de
**Betreff:** Antrag Testzertifikat (Krankenhaus, Erkrankungsmeldung § 6 IfSG über FHIR) und Rückfragen zur Anbindung

> Platzhalter in [eckigen Klammern] vor dem Versand ersetzen. Die Rückfragen 2–7 sind optional; Frage 1 ist der Blocker.

---

Sehr geehrte Damen und Herren,

das DRK Krankenhaus Chemnitz-Rabenstein entwickelt eine eigene Software für die ärztliche Erkrankungsmeldung nach § 6 IfSG über die DEMIS-FHIR-Schnittstelle
(Arbeitstitel „DEMIS-Meldeassistent DRK Chemnitz-Rabenstein“). Die Meldungen werden aus den Profilen `rki.demis.disease` 3.0.0 / `rki.demis.common` 3.0.0 erzeugt und vor dem Versand
mit dem HL7-Validator geprüft. Bisher sind die Meldetatbestände CDFD, MYTD und MSVD umgesetzt.

**1. Testzertifikat.** Wir bitten um ein Zertifikat für die DEMIS-Testumgebung (Realm HOSPITAL), um Erkrankungsmeldungen an
`https://test.demis.rki.de/prod-test/notifications/disease/v6/fhir/$process-notification` zu senden und die Quittungen zu prüfen.
Es werden ausschließlich synthetische Testdaten verwendet.

Kontakt:
- Name, Funktion: [Name, Funktion]
- Einrichtung: DRK Krankenhaus Chemnitz-Rabenstein gGmbH, Unritzstraße 23, 09117 Chemnitz
- Telefon / E-Mail: [Telefon] / [E-Mail]

Darüber hinaus hätten wir einige Rückfragen:

**2. Endpunktversion.** Ist für Erkrankungsmeldungen mit den Paketen 3.0.0 derzeit `…/notifications/disease/v6/…` zu verwenden? Ab wann wird `…/v7/…` („striktere Profilierung“) erwartet?

**3. Meldende Einrichtung in der Testumgebung.** Muss die `NotifierFacility` zum Test-IK des Zertifikats passen (z. B. „Testkrankenhaus – gematik GmbH“, IK 987654321), oder dürfen wir unsere eigenen Einrichtungsdaten verwenden?

**4. Häufungen nach § 6 Abs. 3 IfSG** (z. B. nosokomialer Norovirus-Ausbruch): Das Paket kennt den Meldetyp `6.3`, enthält aber kein Profil dafür. Können Krankenhäuser Häufungen über die FHIR-Schnittstelle melden, oder nur über das Meldeportal?

**5. SNOMED-Ausdrücke in den Beispielen.** Im CDFD-Beispiel steht der Methodencode als `117963005:363701004=386126001`, die Wertemenge enthält `117963005:{363701004=386126001}`. Welche Schreibweise gilt?
(Ähnlich im MYTD-Beispiel: Region mit Codesystem `snomed`, die Wertemenge nennt `geographicRegion`.)

**6. Produktivbetrieb.** Für den späteren Echtbetrieb benötigen wir eine Client-ID und ein Client-Secret für die Software sowie ein Zertifikat für unsere Einrichtung (§ 6). Welche Angaben brauchen Sie dafür?

**7. Landesspezifische Meldepflichten.** Sachsen hat eine erweiterte Arztmeldepflicht (SächsIfSMeldeVO, z. B. Influenza, nicht schwere C.-difficile-Infektion, Borreliose).
Das Profil enthält die Erweiterung `federal-state-specific-notificationCategory`, die veröffentlichten Pakete aber keine sächsischen Kategorien. Ist geplant, dass Krankenhäuser solche Meldungen
über DEMIS senden können (in der Testumgebung sahen wir ein Merkmal „LV_DISEASE“), und ab wann? Bis dahin melden wir mit dem Landesformular an das Gesundheitsamt.

Vielen Dank und freundliche Grüße

[Name]
[Funktion]
DRK Krankenhaus Chemnitz-Rabenstein gGmbH
