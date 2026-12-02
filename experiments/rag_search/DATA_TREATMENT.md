# B 323 — Datenverarbeitungsdokumentation / Data Treatment Note

Stand: 12. November 2026

## 1. Überlieferte Daten / How the data was delivered

Ordnerinhalt wie eingetroffen:

- `B_323_509.zip` (589 MB)
- `transfer-01a1cba1.zip` (540 MB), Inhalt: `B_323_509.zip` und `B_323_510.zip` (Teilbestände 509 und 510 ein zweites Mal in dieser Übertragung)
- `B_323_511.zip` (589 MB) — gegenüber transfer-01a1cba1.zip die aktuelleste Überlieferung
- `pow_transcriptions.csv`, `pow_api_costs.csv`, `pow_failed.csv` (in B_323_511.zip) — Bearbeitungsprotokolle der Transkription

Einleitend wurde nur die oberste Ebene entpackt, danach `B_323_509.zip`, `B_323_510.zip`, `B_323_511.zip`. Es entstand:

```
jdcrp/
├── B_323_509/        224 Dateien: B_323_509_0001..NNN .jpg/.json/.txt
├── B 323_510/       1119 Dateien: B_323_510_0001..NNN .jpg/.json/.txt
├── B_323_511/       1399 Dateien: B_323_511_0001..NNN .jpg/.json/.txt + 3 CSV-Protokolle
├── B_323_509.zip, B_323_510.zip, B_323_511.zip, transfer-01a1cba1.zip
├── inventory_hits.csv   (eigene Auswertung, siehe Abschnitt 4)
└── __MACOSX/            (macOS-Metadaten aus der ZIP-Erstellung; entbehrlich)
```

Hinweise zur Herkunft: JSON-Dateipfade deuten auf Bearbeitung unter macOS (OneDrive, Nutzerin
Lizzy Jongma). Die ordnerinternen Nummernbezeichnungen der Archivalieneinheiten sind
B 323/509, B 323/510, B 323/511 des Bundesarchivs (Treuhandverwaltung für Kulturgut,
München, Post-War-Restitution von Kulturgut).

## 2. Was ist pro Blatt überliefert?

Pro Blattnummer NNN liegen drei Dateien vor:

- `....jpg` — gescannte Seite
- `....json` — maschinelle Transkription mit Metadaten
- `....txt` — **keine eigenständige Transkription**, sondern informatorische Duplikate der
  JSON-Transkription: Kopfzeile `--- OCR CONFIDENCE: 98% (Model: gemini-3.6-flash) ---`,
  danach wörtlich derselbe Transkriptionstext wie das Feld `transcriptie` der zugehörigen
  JSON. (Zusätzlich sind Zeilenumbrüche in den .txt mit Literalen `\n` gespeichert.)

JSON-Felder (Feldnamen in Niederländisch):

| Feld | Inhalt |
|---|---|
| `bestandsnaam` | Dateiname des Scans, z. B. `B_323_509_0001.jpg` |
| `mapnaam` | `Hoofdmap` (Hauptordner) |
| `volledig_pad` | ursprünglicher macOS-Pfad der Quelldatei |
| `betrouwbaarheid_score` | OCR-Konfidenz 0–100, ohne %-Zeichen |
| `transcriptie` | OCR-Transkriptionstext |
| `gebruikt_model` | OCR-Modell, im vorliegenden Material `gemini-3.6-flash` bzw. `gemini-3.7-flash` |
| `tijdstip` | Zeitstempel der Transkription (Beispiel: `2026-11-10 20:55:07`) |

## 3. Inhalt des Archivmaterials

Es handelt sich um **Fallakten-Außenkorrespondenz**, nicht um Inventare im eigentlichen
Sinne: Post-War-Schriftverkehr (überwiegend 1949–1953) zwischen der Treuhandverwaltung für
Kulturgut (München), dem Wiesbaden Central Collecting Point (Property Division, MFA&A),
Restitutionsanwälten und privaten Betroffenen zu Kunstgegenständen und Büchern.
Beispiele: David Teniers aus dem Besitz Hermann Glock (restituiert nach Holland), Vermeer
aus dem Besitz Graf Czernin, Korrespondenz zu beschlagnahmten Büchern in Wechterswinkel.

Einzelne Blätter enthalten jedoch tatsächlich Objektlisten (Künstler + Maße + Besitzer),
Einzelblatt-Karteinummern wie `F VIII 129` sowie Fallaktennummern (`VI/4943/51`,
`AG-007-MGBPR/B`, `TVK 616/53`).

Größenaufteilung aller 836 JSON-Transkriptionen:

| Einheit | JSON-Dateien | fast leer (< 200 Zeichen) | mittlere Länge |
|---|---|---|---|
| B 323/509 | 71 | 23 | 1 048 Zeichen |
| B 323/510 | 349 | 122 | 741 Zeichen |
| B 323/511 | 416 | 110 | 811 Zeichen |

Fast-leere Blätter sind überwiegend Deckblätter, Rückseiten, Stempel-/Aktenzeichen-Seiten
sowie ein Wischblatt-Einleiheblatt.

## 4. Bisherige Bearbeitungsschritte

1. **Entpacken** der ZIP-Archive (siehe Abschnitt 1).
2. **Abgleich .txt/.json**: pro Blattnummer verificiert, dass der .txt-Inhalt identisch ist
   mit dem JSON-Feld `transcriptie` (+ OCR-Kopfzeile). Die .txt-Dateien wurden deshalb
   als abgeleitet eingestuft und in der Weiterverarbeitung ignoriert; Grundlage ist das
   JSON.
3. **Regex-Extraktion** (Experiment: `inventory_hits.csv`, eine Zeile pro Blatt, Muster:
   Platzkarten, TVK-Verweise, Fallnummern, "restituiert…", "Besitz des…", Kunstnerverweise
   `Bild/Gemälde von …`, `"…"`, Maße `NN x NN cm`, `Nr. NNNN`). Ergebnis: 405 der 836
   Blätter mit mindestens einem Treffer — die Muster ROH muss noch bereinigt werden
   (z. B. fälschliche Ortsnamen wie `BADEN-BADEN`, US-Organisationen wie `US-HICOG` unter
   `slashed_codes`, OCR-nahe Künstlernamen wie "Dr. Distelhut", "Hünxe").
4. **JSON-Annotation** `/inventarisatie_extraktie` — in alle 836 JSONs geschrieben:

   ```json
   "inventarisatie_extraktie": {
     "afmetingen": ["180 x 115 cm"],
     "ag_nummers": ["AG-007-MGBPR/B"],
     "vi_nummers": ["VI/4943/51"],
     "ccp_plaatskaart": ["F VIII 129"],
     "tvk_verwijzing": ["457-09-55 E TVK 616/53"],
     "kunstenaars": ["David Teniers"],
     "titels": ["Flusslandschaft"],
     "verwijzingen_restitutie": ["restituiert)"],
     "inventarisatie_relevant": true
   }
   ```

   - `inventarisatie_relevant = true` nur bei **wenigstens einem sicheren Zeichen**:
     Objektmaße, AG-Nummer, VI-Fallnummer, CCP-Platzkartenummer oder TVK-Aktenverweis.
     Ergebnis: **98 von 836 Blättern** inventarrelevant (509: 6/71, 510: 32/349, 511: 60/416).
   - Die Felder `kunstenaars`, `titels` und `verwijzingen_restitutie` sind zusätzliche
     Kontexte ohne Flag-Bedeutung (lösen keinen Inventar-Relevanz-Marker aus, weil
     anfällig für OCR-Fehler).
   - Bestehende Felder wurden unverändert gelassen.

## 5. Nicht geschehen / offene Punkte

- Keine Deduplizierung zwischen transfer-01a1cba1.zip und den Einzel-ZIPs (Anpassung
  obiger Dateizählung noch offen); keine Prüfung, ob sich Überlappungen inhaltlich
  unterscheiden.
- Keine Normalisierung der OCR-Namen (Künstler-, Orts- und Personennamen);
  englischsprachige Museumslisten, geprüfte Namensformate und LLM-Sekundärkontrolle stehen
  aus.
- Die 738 Blätter ohne `inventarisatie_relevant`-Flag sind nicht als "unwichtig"
  klassifiziert — dort könnte eine semantische LLM-Auswertung weitere Fallakten-
  Sachverhalte (z. B. Verbleibsfragen, Beschlagnahmeorte) erkennen, die Regex nicht sieht.
- `pow_failed.csv` und `pow_api_costs.csv` wurden nur eingesehen, nicht ausgewertet;
  sie dienen der Bearbeitungskontrolle der Transkriptionsprotokolle.
