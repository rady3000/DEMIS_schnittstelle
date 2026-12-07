# Changelog

## [Unveröffentlicht]

### Phase 6b – KIM-Versand der Landesmeldung (programmiert, wartet auf KIM-Zugang der Klinik, 07.12.2026)
- **KIM-Übermittler** (`meldeassistent.sachsen.kim`): „Freigeben und per KIM senden“ übergibt die Landesmeldung (PDF, optional JSON) per SMTP an das KIM-Clientmodul der Klinik;
  das Clientmodul signiert und verschlüsselt Ende-zu-Ende. Nur KIM-Adressen (`…kim.telematik`) als Absender und Empfänger; Empfänger fest aus der Konfiguration und vor der Freigabe sichtbar.
- Schutzregeln wie beim DEMIS-Versand: aus, bis `KIM_VERSAND=1`; TLS zum Clientmodul mit Zertifikatsprüfung (`KIM_CA_DATEI`), ohne TLS nur zu localhost; Passwort nur aus Datei/Umgebung,
  nie in `repr`, Fehlermeldungen oder Protokoll. Kein automatisches Wiederholen; Abbruch während/nach dem Abschicken = **„Versand unklar“**, erneutes Senden nur nach Bestätigung
  (gleiche Vorgangsnummer, damit das Gesundheitsamt Dubletten erkennt). Sperre gegen Doppelklick.
- **TEST-Kennzeichnung** im Testbetrieb: Betreff „TEST – …“, Hinweis im Text, roter Kopf „TESTMELDUNG“ auf jeder PDF-Seite, Feld `test` im Datensatz.
  Betreff und Dateinamen enthalten nur die Vorgangsnummer, keine Patientendaten.
- Oberfläche: Knopf und Ziel in der Vorschau, Testband nennt das KIM-Ziel, Ergebnisseite „per KIM gesendet“ (PDF/JSON weiter als Kopie), eigene Seite für „nicht gesendet“ und „unklar“.
  Audit: `versand_gestartet`, `gesendet` (mit `nachricht_id` = Message-ID), `versand_fehlgeschlagen`, `versand_unklar` – ohne Empfängeradresse und ohne Patientendaten.
- Kommandozeile für die IT: `python -m meldeassistent.sachsen.kim --verbindung` (Anmeldung und Empfänger prüfen, sendet nichts), `--testnachricht` (nur Testbetrieb, erfundene Daten).
- Behoben beim Testen: eine Ablehnung des Servers *nach* der Nachricht (z. B. 554) wurde von `smtplib` nicht als Fehler gemeldet; wird jetzt geprüft.
- Tests: 36 neue gegen einen nachgebauten Clientmodul-Server (Fehlerfälle, implizites TLS, STARTTLS, unbekanntes Zertifikat, Oberfläche); gesamt 466. Version 0.7.0.

### Phase 6 – Landesmeldung Sachsen (abgeschlossen, 07.12.2026)
- **Regelwerk als Datei** (`config/regelwerk.yaml`, 65 Regeln), pflegbar durch die Krankenhaushygiene: alle ärztlichen DEMIS-Meldetatbestände (§ 6 IfSG) mit Kürzel, die 23 Krankheiten
  der SächsIfSMeldeVO § 1 Abs. 1 mit den Spalten V/E/T des Landesformulars, Tod an sonstiger Infektion (§ 1 Abs. 2, außer AIDS), Häufungen (§ 6 Abs. 3) als „Klärung“.
  Verständliche Fehlermeldungen beim Laden; Prüfwerkzeug `python -m meldeassistent.regelwerk --pruefen [--icd A04.70 --tod --its]` (prüft auch die DEMIS-Kürzel gegen die Pakete).
- Regelwerk-Logik: mehrere Meldungen je Fall (z. B. Masern-Verdacht per DEMIS **und** Landesmeldung), Meldeart V/E/T, C. difficile: schwerer Verlauf (ITS oder Tod laut KIS) → DEMIS CDFD,
  sonst Landesmeldung; der Meldeweg lässt sich im Bogen umstellen.
- **Landesmeldung** (`meldeassistent.sachsen`): Formularmodell mit Prüfung (Pflichtangaben, zulässige Meldeart je Krankheit, Datumslogik, Widersprüche), Vorbelegung aus dem KIS
  (Patient, Aufenthalt, ITS, Labor, Tod), **PDF auf dem amtlichen Arzt-Meldeformular** (Stand 08/2024; Koordinaten vermessen, Prüfsumme der Vorlage, Beiblatt für zu lange Texte,
  Entwurf mit Wasserzeichen), **JSON-Datensatz** (Format `meldeassistent/landesmeldung-sachsen` Version 1, Schema in `docs/landesmeldung-sachsen.schema.json`).
- Übermittler: Herunterladen (Standard, nur Arbeitsspeicher, einmalig) oder zusätzlich Übergabeordner (`SACHSEN_ABLAGE`; Dateinamen nur mit Vorgangsnummer). KIM folgt.
- Oberfläche: eine Zeile je Meldung in der Arbeitsliste, Landesformular mit Herkunftsmarken, Vorschau, Entwurfs-PDF, Freigabe mit Download von PDF und Datensatz,
  Umschalten des Meldewegs (CDI), Hinweis auf das DEMIS-Meldeportal für DEMIS-Krankheiten ohne eigenen Meldebogen. Audit: Meldeweg `sachsen`, Status `geoeffnet`, `erstellt`,
  `erstellt_abgelegt`, `erstellung_fehlgeschlagen`, `verworfen`, `meldeweg_gewechselt`.
- Korrigiert (vorläufiges Regelwerk aus Phase 4): Zoonotische Influenza (J09) ist DEMIS, nicht Landesmeldung; nicht schwere CDI ist Landesmeldung, nicht DEMIS.
- Tests: 98 neue (Regelwerk, Landesmeldung, PDF-Positionen, Datensatz, Übermittlung, Oberfläche); gesamt 430.
- Neue Abhängigkeiten `pyyaml`, `reportlab`, `pypdf` (Entwicklung: `pdfplumber`). Version 0.6.0.

### Phase 5 – Versand an DEMIS (programmiert, wartet auf das Testzertifikat, 07.12.2026)
- DEMIS-Client (`meldeassistent.demis.client`): Anmeldung mit Klinik-Zertifikat (.p12, mTLS) und Token aus dem Realm HOSPITAL, Versand an `notifications/disease/v6/fhir/$process-notification`,
  Auswertung der Quittung (DEMIS-Vorgangsnummer, zuständiges Gesundheitsamt, PDF) und der Begründung bei Ablehnung. Endpunkte nach gematik-Wiki (Stand 18.11.2026).
- Schutzregeln: Versand nur mit `DEMIS_VERSAND=1`; Standard Testumgebung, andere Adressen im Testmodus abgelehnt; Echtbetrieb nur ausdrücklich und nur mit `https://demis.rki.de`.
  Kein automatisches Wiederholen; „Versand unklar“ bei Abbruch nach dem Abschicken, erneutes Senden nur nach Bestätigung; Sperre gegen Doppelklick/zweiten Tab.
  Geheimnisse nie in `repr`, Fehlermeldungen oder Protokoll.
- Oberfläche: „Freigeben und senden“ mit sichtbarem Ziel (Band und Knopf), Ergebnisseite mit Gesundheitsamt und Vorgangsnummer, PDF-Quittung einmalig herunterladbar (nur Arbeitsspeicher),
  eigene Seiten für „abgelehnt“, „nicht gesendet“ und „unklar“. Audit-Log: neue Status `versand_gestartet`, `gesendet`, `von_demis_abgelehnt`, `versand_fehlgeschlagen`, `versand_unklar`; Feld `demis_id`.
- Kommandozeile `python -m meldeassistent.demis.senden`: `--token-test` (nur Anmeldung), `--fall …` (bauen und prüfen), `--senden` (an die Testumgebung). Verweigert den Echtbetrieb.
- Tests: 40 neue (Client, Zertifikat, Oberfläche, Kommandozeile) gegen einen Nachbau der DEMIS-Schnittstelle (`tests/fake_demis.py`) und das offizielle Antwortbeispiel des RKI; gesamt 332.
  Mutationsprüfung: abgeschaltete Sperre bei „unklar“, abgeschalteter Testumgebungs-Schutz und Wiederholen nach Abbruch werden erkannt.
- Neue Abhängigkeit `cryptography` (Lesen des .p12-Zertifikats). Version 0.5.0.
- Geändert: Das Krankenhaus-Testzertifikat ist nicht mehr öffentlich im Wiki, es muss bei `demis-support@rki.de` beantragt werden (Entwurf der E-Mail: `docs/anfrage-demis-support.md`).
- Umgebung: FHIR-Pakete werden jetzt von `packages-cdn.fhir.org` ausgeliefert (Weiterleitung von `packages2.fhir.org`); Host freigegeben, ebenso `test.demis.rki.de`.

### Phase 4 – Oberfläche (abgeschlossen, 29.10.2026)
- Web-Anwendung (`python -m meldeassistent.web`): Anmeldung, Arbeitsliste der meldepflichtigen Befunde, Meldebogen, Vorschau, Freigabe (ohne Versand).
- Meldebogen aus dem offiziellen DEMIS-Fragebogen erzeugt: Bedingte Felder (z. B. TB-Angaben nur bei TB, Impfstoff nur bei „Ja“, Sterbedatum nur bei „verstorben“), Herkunft je Angabe farblich und textlich gekennzeichnet,
  Vorschläge müssen bestätigt werden, Stand-Kasten mit Sprungmarken, Pflichtfeldprüfung (kein „nicht erhoben“ beim Senden).
- Vorläufiges Regelwerk (`regelwerk.py`) für die Arbeitsliste: DEMIS (CDFD, MYTD, MSVD), Landesmeldung Sachsen (Influenza, Tod bei Infektionskrankheit außer AIDS), Klärung bei möglicher Häufung (Norovirus). Phase 6 ersetzt es durch das YAML-Regelwerk.
- Audit-Log (`audit.py`): nur Vorgangs-ID, Zeit, Benutzer, Meldeweg, Status, Dauer.
- Sicherheit: serverseitige Sitzungen, Sperre nach 5 Fehlversuchen, CSRF-Schutz, strikte Content-Security-Policy, keine externen Ressourcen (HTMX lokal, Lizenz 0BSD), Cookie HttpOnly/SameSite=Strict, Fallkennungen statt KIS-IDs in Adressen.
- Zeitmessung (`tools/zeitmessung.js`, `docs/zeitmessung.md`): vier DEMIS-Fälle im echten Browser, 11 bis 22 Eingaben, Systemwartezeit 3 bis 7 Sekunden, Schätzung 0:47 bis 1:33 min.
- Tests: Oberfläche (44), reine Logik (50). Mutationsprüfung: vier absichtlich eingebaute Sicherheitslücken (wirkungsloses CSRF, KIS-ID als Kennung, feste Sitzungs-ID, Name im Audit-Log) werden erkannt.
- Behoben (durch Tests gefunden): Eine zweite Arbeitsliste machte offene Meldebögen ungültig (Fallkennung jetzt stabil je Sitzung); teilweise abgeschickte Formulare löschten Antworten; Folgefragen wurden bei gleichzeitigem Absenden ignoriert; Jahre vor 1900 wurden akzeptiert.
- Offen: „Tätigkeit in infektionsschutzrelevanter Einrichtung = Ja“ noch nicht möglich; echte Zeitmessung mit einer Ärztin/einem Arzt.

### Phase 3 – Meldungs-Erzeugung und Validierung (abgeschlossen, 28.10.2026)
- Mapper `meldeassistent.demis`: aus internem KIS-Modell + Meldeangaben entsteht ein DEMIS-Bundle (`NotificationBundleDisease`) für C. difficile (CDFD), Tuberkulose (MYTD) und Masern (MSVD).
- Katalog der DEMIS-Pakete (`pakete.py`): Fragebögen und Wertemengen direkt aus den Paketen, auch verschachtelte Codes.
- Fragebogen-Builder und -Prüfer (`fragebogen.py`): Pflichtfragen, Bedingungen, Antworttyp, Zugehörigkeit zur Wertemenge; strenger Modus meldet unbeantwortete Fragen als „offen“.
  Geprüft an den offiziellen RKI-Beispielen (Round-Trip). Dabei zwei veraltete Antworten in den offiziellen Beispielen gefunden (siehe OFFENE_FRAGEN).
- Anbindung des offiziellen HL7-Validators 7.0.3 (Server-Modus) mit DEMIS-Paketen 3.0.0; Konfiguration und Begründung in `validator.py`/PLAN.md.
- Deutsche Fehlertexte (`fehlertexte.py`): Pflichtangaben, ungültige Codes, Folgefehler werden ausgeblendet, Rauschen herausgefiltert, Original bleibt für die IT.
- Vorbelegung aus dem KIS (`vorbelegung.py`) mit Herkunft je Angabe (kis / auto / arzt) für die farbige Kennzeichnung in Phase 4.
- `tools/einrichten.py` lädt Validator und Pakete mit festen SHA-256-Prüfsummen. `python -m meldeassistent.demis --fall cdi` baut und prüft eine Demo-Meldung (sendet nichts).
- Akzeptanz erfüllt: Für alle vier DEMIS-Testfälle (1, 2, 3, 7) entsteht eine Meldung, die der Validator ohne Fehler akzeptiert; Fragebogen-Prüfung ohne Befund.
- Datenschutz: Keine KIS-internen IDs, kein KIS-Freitext, keine ICD-Codes oder Laborwerte in der Meldung (getestet).
- Tests: 212 (davon Validator-Tests mit selbst gestartetem Java-Prozess). Mutationsprüfung: absichtliche Fehler werden erkannt.
- Behoben: Einrichtungsart `hospital` liegt im Codesystem verschachtelt unter `medFacility` (frühere Auflistung im Feldmapping war falsch).
- Wichtigste Erkenntnisse: Öffentliche Terminologieserver kennen die deutsche SNOMED-Edition nicht; DEMIS belegt alle Pflichtfragen mit „nicht erhoben“ vor.

### Nachträge nach Phase 2 (28.10.2026)
- Repository auf GitHub (`rady3000/DEMIS_schnittstelle`), Stand der Phasen 0–2 hochgeladen.
- Behoben: `pydantic` fehlte in `pyproject.toml` (in frischer Umgebung aufgefallen).
- ICD-10-GM-Codes der Testfälle vom Auftraggeber bestätigt; Anzeigetexte in den Testdaten ergänzt, Test festgeschrieben.
- Öffentliches DEMIS-Test-Passwort aus `OFFENE_FRAGEN.md` entfernt (gehört nicht in ein Repository).
- `tx.fhir.org` und `www.bfarm.de` freigegeben; `tx.fhir.org` kennt ICD-10-GM nicht.

### Phase 2 – KIS-Adapter (abgeschlossen, 28.10.2026)
- Internes Datenmodell `meldeassistent.modell` (pydantic, unveränderlich): Patient, Aufenthalt mit Abschnitten, Diagnose, Laborbefund, KisFall, FallUebersicht.
  Grundsatz: Was das KIS nicht liefert, bleibt leer bzw. „unbekannt“ (z. B. fehlende Todesangabe ist nicht „nein“).
- Schnittstelle `KisAdapter` (`liste_faelle`, `lade_fall`, `pruefe_verbindung`) mit verständlichen Fehlerklassen ohne Gesundheitsdaten.
- `IsikFhirAdapter` (ISiK/FHIR R4) und `isik_mapper` (reine Übersetzungsfunktionen). Seitenweises Lesen, Schutz vor Folgelinks auf fremde Server,
  Prüfung der FHIR-IDs, Hinweise auf Lücken in den KIS-Daten (`KisFall.hinweise`).
- `konfig.py`: Einstellung über Umgebungsvariablen `KIS_FHIR_BASIS_URL` (Standard: lokales Schein-KIS), `KIS_FHIR_TOKEN`, `KIS_FHIR_TIMEOUT`.
- Datenschutz: HTTP-Bibliothek protokolliert keine URLs mehr; Test stellt sicher, dass Logs weder Namen, Diagnosen noch IDs enthalten.
- Tests: 119 grün. Dieselben Prüfungen laufen gegen einen eingebauten Fake-Server und gegen das echte Schein-KIS (HAPI);
  zusätzlich Mapper-Sonderfälle, Fehlerverhalten, Datenschutz und Architekturgrenze. Mutationsprüfung: absichtliche Fehler werden erkannt.

### Phase 1 – Schein-KIS (abgeschlossen, 28.10.2026)
- `docker-compose.yml`: HAPI-FHIR `v8.12.0-2` (FHIR R4) als Schein-KIS, nur an `127.0.0.1:8080` gebunden, Datenhaltung im Arbeitsspeicher.
- `docker-compose.sandbox.yml`: nur für die Cloud-Entwicklungsumgebung (Docker ohne Netzwerkbrücke).
- Synthetische Testdaten (`src/meldeassistent/testdaten/`): 7 Testfälle, 9 Patienten, ISiK-Basismodul (Patient, Kontakt, Diagnose, Organisation, Standort), vereinfachte Laborbefunde.
- Einspiel-Skript `python -m meldeassistent.testdaten`: `--erzeugen`, `--einspielen`, `--pruefen`, `--uebersicht`. Wiederholbar (feste IDs, keine Duplikate).
  Schutz: nur lokale Ziele, alles Tag `SYNTHETISCH`, Prüfung auf fremde Patienten.
- 28 Tests grün (davon 1 gegen das laufende Schein-KIS), `docs/testfaelle.html` als lesbare Übersicht.
- Entscheidungen/Funde: Docker Hub lieferte dauerhaft HTTP 429, Image über `mirror.gcr.io` geladen; das Image hat keine Shell (kein healthcheck);
  H2-Datei im Volume scheiterte an Dateirechten, deshalb Arbeitsspeicher-Datenbank.
- Offen: ICD-10-GM-Codes der Testdaten nicht gegen BfArM geprüft (Server gesperrt).

### Phase 0 – Recherche und Plan (abgeschlossen, 28.10.2026)
- Projektgerüst und `.gitignore` angelegt (Zertifikate, Schlüssel, Meldeinhalte ausgeschlossen).
- Offizielle Quellen gelesen: RKI-Profile (`rki.demis.common` 3.0.0, `rki.demis.disease` 3.0.0),
  ISiK-Basismodul 4.0.3, gematik DEMIS-Wissensdatenbank (Endpunkte, Testumgebung, Zertifikate).
- `PLAN.md`: Architektur, Aufbau der DEMIS-Arztmeldung, Einordnung der sechs Testfälle, Quellenverzeichnis.
- `FELDMAPPING.md`: Formularfeld → ISiK → DEMIS-Profil/Fragebogen, inklusive Feldern ohne DEMIS-Ziel.
- `OFFENE_FRAGEN.md`: Fragen an DEMIS-Support, NEXUS, IT, Gesundheitsamt, Projektleitung.
- SächsIfSMeldeVO (19.07.2024, Stand 28.10.2026) im Original gelesen; Sachsen-Angaben in `PLAN.md` und `FELDMAPPING.md` belegt.
- Testfälle festgelegt: 7 Fälle (3× DEMIS, 1× DEMIS mit Todesfolge, Influenza und MRGN über Sachsen, Norovirus als Rückfallzweig).
- Korrektur: Norovirus fällt nicht unter die sächsische Verordnung.
- Landesformular vom Auftraggeber bereitgestellt (`vorlagen/LUA-HM-Arzt-Meldebogen.pdf`) und ins Feldmapping eingearbeitet (V/E/T-Matrix, § 6 Abs. 3 im Formular).

## Klick-Demo (zwischen Phase 4 und 5)
- `demo/DEMIS-Meldeassistent-Klickdemo.html`: eine einzelne HTML-Datei ohne Installation für Vorführungen. Erzeugt von `tools/klickdemo_bauen.py` (Vorlage: `tools/klickdemo/vorlage.html`) aus den echten Fragebögen, dem Schein-KIS und dem Regelwerk. Sendet nichts, speichert nichts.
