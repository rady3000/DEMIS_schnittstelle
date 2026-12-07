# OFFENE FRAGEN

Stand: 07.12.2026 · Erledigt = ☑, offen = ☐.

## 0. Blocker der Entwicklungssitzung (Projektleitung/IT)
- ☑ Freigegeben und genutzt: GitHub-Clone (RKI), `packages2.fhir.org`, `wiki.gematik.de`, `simplifier.net`, PyPI, Docker Hub.
- ☑ Sachsen freigegeben: Verordnungstext SächsIfSMeldeVO (Stand 28.10.2026) gelesen.
- ☑ Landesformular (Stand 08/2024) wurde bereitgestellt: `vorlagen/LUA-HM-Arzt-Meldebogen.pdf`.
- ☑ `tx.fhir.org` und `www.bfarm.de` freigegeben (erreichbar). **Aber:** `tx.fhir.org` führt ICD-10-GM nicht (Lizenz). Für DEMIS unkritisch (DEMIS-Meldung enthält keine ICD-Codes);
  ob SNOMED-Antworten (z. B. im CDFD-Fragebogen) dort geprüft werden können, wird in Phase 3 getestet.
- ☑ **FHIR-Pakete (07.12.2026):** `packages2.fhir.org` leitet jetzt auf `packages-cdn.fhir.org` um; dieser Host und `test.demis.rki.de` wurden freigegeben.
- ☐ **Docker Hub:** In der Entwicklungssitzung liefert Docker Hub dauerhaft HTTP 429 (Abruflimit). Das HAPI-Image kam über den Spiegel `mirror.gcr.io`.
  Für die Klinik-VM ist das unkritisch (eigene IP), sollte aber beim Betrieb bedacht werden (ggf. Klinik-eigene Registry).
- ☐ **Noch gesperrt, nützlich für Phase 2:** `gemspec.gematik.de` (ISiK-Spezifikationstext; die Profile selbst sind über den Paketserver lesbar).
- Hinweis: WebFetch erreicht neu freigegebene Hosts nicht, `curl` in der Shell schon. Das ist ein Werkzeug-, kein Sicherheitsproblem.

## 1. Fachliche Klärung mit dem DEMIS-Support / RKI (`demis-support@rki.de`)
- ☐ **BLOCKER Phase 5 – Testzertifikat beantragen:** Seit der Wiki-Überarbeitung (18.11.2026) steht das Krankenhaus-Testzertifikat nicht mehr zum Download bereit,
  sondern wird per E-Mail beantragt. E-Mail-Entwurf mit allen Fragen dieses Abschnitts: `docs/anfrage-demis-support.md`. **Absender: Projektleitung.**
- ☐ **Passt die meldende Einrichtung zum Testzertifikat?** Wir melden in der Testumgebung als „Testkrankenhaus - gematik GmbH“ (IK 987654321). Prüft DEMIS die Einrichtung gegen das Zertifikat?
- ☐ **Häufung nach § 6 Abs. 3 IfSG (z. B. Norovirus-Ausbruch):** Der Code `6.3` existiert, im Paket 3.0.0 fehlt ein Profil.
  Wie meldet ein Krankenhaus das über die FHIR-Schnittstelle? Nur über das Meldeportal?
- ☐ **Endpunktversion:** Das Wiki nennt für Erkrankungsmeldungen `…/notifications/disease/v6/…` und
  „Zukünftig für striktes Erkrankungsprofil“ `…/disease/v7/…`. Stand 18.11.2026 listet die Testumgebung (`qs`, `prod-test`) nur `v6`.
  Der Meldeassistent sendet deshalb an `v6` (einstellbar: `DEMIS_API_VERSION`). Welche Version gehört zu `rki.demis.disease` 3.0.0, und wann wird `v7` Pflicht?
- ☐ **Altpfade:** Die alten Pfade `/notification-api/…` und `/hospitalization/…` sind laut Wiki „DEPRECATED“. Bestätigen, dass wir nur die neuen nutzen.
- ☐ **Zertifikate:** Zwei getrennte (§ 6 und ggf. § 7) oder nur § 6? Wir bräuchten nur § 6 (ärztliche Meldung). Pro IK-Nummer, 3 Jahre Laufzeit.
- ☐ **Client-ID/Passwort pro Softwareprodukt** (Realm `HOSPITAL`): Produktname für den Antrag festlegen (Vorschlag: „DEMIS-Meldeassistent DRK Chemnitz-Rabenstein“).
- ☐ **Terminologie:** Die Antworten im CDFD-Fragebogen sind SNOMED-Ausdrücke (z. B. `186431008:{288556008=305351004}`).
  Welchen Terminologieserver nutzt der Validator, und ist SNOMED-Lizenzierung für uns relevant?
- ☐ **Mehrere Krankenhausabschnitte:** Wird ein Aufenthalt Normalstation → ITS als eine oder als mehrere `Hospitalization`-Ressourcen gemeldet?
  (Die Beispiele im Paket zeigen je eine Ressource mit einer Fachabteilung.)
- ☐ **Offizielle Beispiele sind veraltet gegenüber Paket 3.0.0:** Im CDFD-Beispiel steht der Methodencode ohne geschweifte Klammern (`117963005:363701004=386126001`),
  die Wertemenge verlangt `117963005:{363701004=386126001}`; im MYTD-Beispiel hat die Region das Codesystem `snomed`, die Wertemenge `geographicRegion`. Wir folgen den Wertemengen.
  In Phase 5 an der DEMIS-Testumgebung bestätigen (und beim RKI nachfragen, welche Fassung gilt).
- ☐ **Anschriftsart:** Wir senden die KIS-Wohnanschrift als `primary` (Hauptwohnsitz) und die Klinik als `current`. Ist `ordinary` (gewöhnlicher Aufenthalt) passender?
- ☐ **Meldende Person (`Notifier`):** Wir senden Name und Telefon der Ärztin/des Arztes mit. Das Profil lässt die Person optional (das RKI-Beispiel hat sie nicht). Gewünscht?
- ☐ **BSNR:** Wir senden die Betriebsstättennummer mit dem Namensraum `https://fhir.kbv.de/NamingSystem/KBV_NS_Base_BSNR` (vom Validator akzeptiert). Bestätigen, dass DEMIS diese Kennung auswertet.
- ☐ **Validator ohne Terminologieserver:** Ist unser Vorgehen (`-tx n/a` plus eigene Fragebogen-Prüfung) vom RKI so empfohlen, oder gibt es einen offiziellen Weg, die deutsche SNOMED-Edition zu nutzen?
- ☐ **Verdachtsmeldung bei C. difficile:** Wir senden `unconfirmed`, wenn die KIS-Diagnose „Verdacht“ ist. Ist ein Verdacht beim Meldetatbestand „schwere Verlaufsform“ in DEMIS zulässig?
- ☐ Fehlende Felder des Papierformulars (Beatmung, Symptome, Isolierung …): Bestätigen, dass DEMIS sie in der Arztmeldung nicht vorsieht.
- ☐ **Landesspezifische Meldepflichten über DEMIS (neu, Phase 6):** Das Profil kennt `federal-state-specific-notificationCategory`, die Testumgebung ein Merkmal `FEATURE_FLAG_LV_DISEASE`,
  aber kein Paket enthält sächsische Kategorien. Ist geplant, dass Krankenhäuser Meldungen nach SächsIfSMeldeVO über DEMIS senden? Ab wann? Bis dahin: Landesformular (PDF + Datensatz).

## 2. An NEXUS
- ☐ Ist die ISiK-FHIR-R4-Schnittstelle im Haus lizenziert/aktiviert? Welche ISiK-Stufe/Version (verfügbar: Basismodul 3.1.1 und 4.0.3)?
- ☐ Laborbefunde (`Observation`/`DiagnosticReport`) per FHIR (ISiK-Labormodul)? Sonst: HL7-v2-ORU-Schnittstelle, Format, Ansprechpartner.
- ☐ Authentifizierung der FHIR-Schnittstelle (OAuth2/SMART, technischer Benutzer).
- ☐ Wird `Patient.deceased[x]` befüllt? Sind Diagnosen mit ICD-10-GM und Diagnosesicherheit (Verdacht/gesichert) verfügbar?
- ☐ Sind Fachabteilungsschlüssel (z. B. `3600` Intensivmedizin) je Aufenthaltsabschnitt (Abteilungs-/Versorgungsstellenkontakt) verfügbar?
- ☐ Gibt es Impfdaten (`Immunization`) und Schwangerschaftsstatus im FHIR-Export?
- ☐ NEXUS-Testsystem mit synthetischen Daten?
- ☐ **Suchfunktionen, auf die der KIS-Adapter angewiesen ist** (im Schein-KIS vorhanden, bei NEXUS zu bestätigen):
  `Encounter` suchen nach `type` (Kontaktebene), `status`, `date`, `part-of` sowie `_include=Encounter:patient` und `_revinclude=Condition:encounter`;
  `Condition?encounter=…`; `DiagnosticReport?encounter=…&_include=DiagnosticReport:result`. Ohne `_revinclude` muss der Adapter je Fall einzeln nachladen (langsamer).
- ☐ **Aufbau der Kontakte:** Verweist jeder Abteilungs-/Versorgungsstellenkontakt über `Encounter.partOf` auf den Einrichtungskontakt? (Der Adapter nutzt das für Stationen und ITS.)
- ☐ **Seitengröße und Anmeldung:** Maximale `_count`-Größe, Format des Zugangs-Tokens (Bearer?), Gültigkeitsdauer.

## 3. An die Klinik-IT
- ☐ VM im Kliniknetz; ausgehende Verbindung zu `demis.rki.de` und `test.demis.rki.de` (Port 443) freigeben.
- ☐ Zertifikatsablage (außerhalb des Repositories), technische Ansprechperson für das CSM-Portal der Bundesdruckerei.
- ☐ Hauptinstitutionskennzeichen (IK) der Klinik und Betriebsstättennummer (BSNR) für den Antrag und für `NotifierFacility`.
- ☐ LDAP/AD: Gruppen/Rollen für meldeberechtigte Ärzte.
- ☐ **KIM (Phase 6b):** Welche eigene KIM-Adresse nutzt der Meldeassistent (Hygiene? eigene Adresse „Meldungen“)? Und eine **zweite eigene KIM-Adresse** als Testempfänger.
- ☐ KIM-Clientmodul: Hersteller, Hostname und Port (SMTP), TLS-Art (implizit/STARTTLS), **CA-Zertifikat** des Clientmoduls (`KIM_CA_DATEI`),
  **Format des SMTP-Benutzernamens** (je Hersteller, oft KIM-Adresse plus Mandant/Clientsystem/Arbeitsplatz), Passwort des Postfachs als Datei auf der VM.
  Darf die VM das Clientmodul erreichen (Firewall)? Ist die Anwendung im Infomodell des Konnektors als Clientsystem eingetragen?
- ☐ Erster Test auf der Klinik-VM: `python -m meldeassistent.sachsen.kim --verbindung`, danach `--testnachricht` an die zweite eigene Adresse – **nur nach Freigabe durch den Auftraggeber**.

## 4. An das Gesundheitsamt / Hygiene
- ☐ **Norovirus-Häufung (§ 6 Abs. 3):** Ist sie in Sachsen vom Gesundheitsamt anders geregelt (Formular, Telefon, Portal)? Die Landesverordnung enthält Norovirus nicht.
- ☐ **C. difficile:** Sachsen verlangt Meldung jeder toxinbildenden CDI (§ 1 Abs. 1 Nr. 5), DEMIS nur die schwere Verlaufsform.
  **Umgesetzt (Phase 6):** schwer (ITS oder Tod laut KIS) → nur DEMIS; nicht schwer → nur Landesmeldung; die Ärztin/der Arzt kann umschalten. Bestätigen, oder bei schwerem Verlauf zusätzlich Landesmeldung?
- ☐ **Tod bei Infektionskrankheit** (§ 1 Abs. 2): Gilt dies auch bei MRGN-Kolonisation, an der der Patient nicht verstarb? (Wortlaut: „Tod *infolge*“.) Fachliche Auslegung durch Hygiene.
- ☐ **Herpes zoster, Influenza u. a.:** Werden Sachsen-Fälle mit DEMIS-Kategorie `vzzd` angenommen (DEMIS flaggt `vzzd` nur für `DE-ST`)?
- ☐ **Frist** der Landesmeldung (Verordnung nennt keine; § 6 IfSG gilt als Rahmen): bestätigen.
- ☐ **KIM-Adresse des Gesundheitsamts** für Meldungen nach SächsIfSMeldeVO (Anfrage durch den Auftraggeber gestellt). Gibt es eine vorgegebene **Dienstkennung** oder einen Betreff?
  Falls kein KIM: welcher Ende-zu-Ende-verschlüsselte Weg (S/MIME, PGP)? **Stand Phase 6b:** KIM-Versand programmiert; Fax bewusst nicht (nicht DSGVO-konform, nur manuell).
  Wird der JSON-Datensatz (Schema `docs/landesmeldung-sachsen.schema.json`) zusätzlich gewünscht (`KIM_MIT_DATENSATZ=1`), oder reicht das PDF?
- ☐ **Anschrift des zuständigen Gesundheitsamts** für das Empfängerfeld (`SACHSEN_GESUNDHEITSAMT`) und eine Faxnummer bzw. ein sicherer Übermittlungsweg.
- ☐ **Unterschrift:** Das PDF trägt Datum und Namen der meldenden Ärztin/des meldenden Arztes, aber keine Unterschrift. Reicht das, oder muss ausgedruckt und unterschrieben werden?
- ☐ **Häufungen (§ 6 Abs. 3):** Die Arbeitsliste zeigt „Klärung nötig“, wenn auf einer Station mehrere Gastroenteritis-Fälle (A02–A09, ohne die eigenen Regeln) zusammenkommen.
  Schwelle derzeit: ≥ 2 laufende Fälle derselben Station. Passt das, und soll daraus später ein vorbelegtes Landesformular (Zeile „zwei oder mehr nosokomiale Infektionen“) werden?
- ☑ **ICD-10-GM-Codes der Testdaten** wurden vom Auftraggeber am 28.10.2026 bestätigt (A04.71, A15.0, B05.9, J10.1, A08.1, A41.58) und mit Anzeigetext in `faelle.py` eingetragen.
- ☐ Bleibt das Papierformular für die Landesmeldung verbindlich? Darf ein PDF + Datensatz an seine Stelle treten?
- ☐ Wer pflegt das YAML-Regelwerk fachlich (Hygiene)? Die Datei hat das Feld `fachlich_geprueft` (derzeit leer): bitte nach Durchsicht mit Datum und Namen füllen.

## 5. Fachliche Entscheidungen für den Chefarzt
- ☑ **Testfälle entschieden (28.10.2026):** Influenza und MRGN testen den Sachsen-Weg; ein DEMIS-Fall mit Todesfolge (C. difficile) wird ergänzt.
  Der Norovirus-Fall testet nicht den Sachsen-Weg (Norovirus steht nicht in der Verordnung), sondern den Rückfallzweig „kein automatischer Meldeweg“.
- ☑ Soll der Assistent bei „nicht über DEMIS meldbar“ (z. B. saisonale Influenza) trotzdem die Landesmeldung vorbereiten? **Ja, umgesetzt in Phase 6.**
- ☐ Soll das Meldeportal (SMC-B) als dokumentierter Rückfallweg im Handbuch genannt werden, falls die FHIR-Anbindung ausfällt?

## 5a. Offene Punkte der Oberfläche (Phase 4)
- ☐ **Abnahme durch Sie:** „Ich kann eine Meldung allein durchklicken“ und eine echte Zeitmessung (siehe `docs/zeitmessung.md`; die Tuberkulose-Meldung ist mit 22 Eingaben am knappsten).
- ☐ **„Tätigkeit in einer infektionsschutzrelevanten Einrichtung“ mit Ja** ist noch nicht möglich (braucht eine eigene Einrichtungsangabe als Ressource). Die Oberfläche sperrt „Ja“ mit Hinweis. Soll das in Phase 4b nachgerüstet werden?
- ☑ **C. difficile: schwer oder nicht schwer?** Erledigt mit dem Regelwerk (Phase 6), siehe Abschnitt 4. Früherer Stand: Die Arbeitsliste ordnete jede toxinbildende CDI (A04.7) dem DEMIS-Weg zu. Nicht schwere Verläufe wären nur Landesmeldung (§ 1 Abs. 1 Nr. 5 SächsIfSMeldeVO). Die Entscheidung „schwer“ trifft derzeit der Bogen
  (Vorschlag „Intensivstation“); eine saubere Unterscheidung kommt mit dem Regelwerk in Phase 6.
- ☐ **Meldende Person:** Aktuell ein fester Test-Melder aus der Konfiguration. Im Echtbetrieb muss Name und Telefon der angemeldeten Ärztin/des Arztes aus dem Klinik-Verzeichnis (LDAP/AD) kommen.
- ☐ **Entwürfe nur im Arbeitsspeicher:** Ein Neustart der Anwendung verwirft angefangene Meldungen (gewollt wegen Datenschutz). Reicht das, oder soll es einen geschützten, befristeten Zwischenspeicher geben (Entscheidung mit dem Datenschutzbeauftragten)?
- ☐ **Länder- und Regionsnamen** der Antwortlisten sind Übersetzungen aus `pycountry` bzw. die Texte der DEMIS-Wertemenge. Bitte stichprobenartig gegenlesen.
- ☐ **Barrierefreiheit/Browser:** Bedienung per Tastatur ist vorgesehen (Beschriftungen, Fokus, keine Maus nötig), aber noch nicht mit Screenreader und Klinik-Browsern geprüft.

## 6. Datenschutz / Entscheidungen der Projektleitung
- ☐ Darf die DEMIS-Quittung (PDF mit Meldungsdaten) gespeichert werden (Regel 5)? Aufbewahrungsdauer? Zugriffsrechte?
  **Stand Phase 5:** Sie wird nicht gespeichert, sondern einmalig zum Herunterladen angeboten. Alternative: Ablage im KIS (braucht eine Schreibschnittstelle zu NEXUS).
- ☐ **DEMIS-Vorgangsnummer im Audit-Log:** Neu ist das Feld `demis_id` (zufällige UUID ohne Patientenbezug), damit Rückfragen von Gesundheitsamt/DEMIS zuzuordnen sind. Einverstanden?
- ☐ **„Versand unklar“:** Bricht die Verbindung nach dem Abschicken ab, sperrt der Assistent erneutes Senden bis zur Bestätigung „geklärt: nicht angekommen“. Wer klärt das im Haus (IT? Hygiene?) und wie (Rückfrage beim Gesundheitsamt)?
- ☐ Datenschutzbeauftragten früh einbinden (Zuarbeit in Phase 7).
- ☐ Besonderheit der Testumgebung: Das Wiki verlangt dort ausschließlich Testdaten. Das ist mit unserer Regel 1 identisch, Verstöße wären aber nicht rückholbar.

## 7. Aus der Recherche notiert (zur Kenntnis)
- Ihr Auftrag nennt `demis@rki.de`. Das Wiki nennt durchgängig `demis-support@rki.de` für Zertifikate, Testzugang und Client-ID. Bitte diese Adresse verwenden.
- Test-Zugangsdaten stehen öffentlich im Wiki (Seite „Informationen zur DEMIS-Testumgebung“; die Werte stehen bewusst nicht in diesem Repository). Sie gehören trotzdem **nur** in die Konfiguration, nicht in Code oder Repository.
- Das Testzertifikat ist an eine Test-IK (987654321, „Testkrankenhaus – gematik GmbH“) gebunden. Unsere `NotifierFacility` muss in der Testumgebung zu diesem Zertifikat passen.
