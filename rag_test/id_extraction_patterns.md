# Object-ID Extraction Patterns — B 323 (Treuhandverwaltung für Kulturgut)

Aus `chunks.jsonl` (1 301 Chunks über 834 Blätter) abgeleitete Regex-Muster.
Alle Treffer: `id_hits.jsonl` (jeder Treffer mit chunk_id, Aktenzeichen und Kontext).
Sprache der Dokumente: Englisch/Deutsch, OCR (gemini-3.6/3.7-flash) — Muster
sind OCR-tolerant bei Leerzeichen, nicht bei Zeichensubstitution.

## Empfohlene Muster (Prioritätsreihenfolge — erst matchen, dann deduplizieren)

| # | Familie | Regex | Beispiel | Treffer |
|---|---|---|---|---|
| 1 | CCP-Platzkarte (MFA&A Wiesbaden/CCP) | `\b[A-Z]\s+(?:[IVX]+|\d{1,3})\s+\d{1,4}\b` | `F VIII 126`, `L XVI 17`, `R 50 457` | 36 (21 Chunks) |
| 2 | TVK-Aktenzeichen (mit Präfix-Signatur) | `\b\d{2,3}-\d{2}-\d{2}\s*E?\s*TVK\s*\d{1,4}/\d{2}\b` | `457-09-55 E TVK 616/53` | 19 |
| 3 | TVK-Fallnummer allein | `\bTVK\s*\d{1,4}/\d{2}(?:\s*\(?[A-Z]\)?)?` | `TVK 527/53`, `TVK 137/54 S` | 39 |
| 4 | VI-Fallnummer (Wiedergutmachung) | `\b(?:VI|IV|V|VII|VIII)\s*\/\s*\d{2,6}\s*\/\s*(?:49|50|51|52|53|54|55)\b` | `VI/4943/51` | 43 |
| 5 | AG-/OMG-Behördenkürzel | `\bAG-\d{3}-[A-Z]{3,6}(?:/[A-Z])?\b` | `AG-007-MGBPR/B`, `AG-300-RECON/B` | 25 |
| 6 | Nackte Fallnummer `NNNNN/YY` | `(?<![\w/])\d{3,6}\/(?:49|5[0-5])\b` | `4943/51`, `20452/52` | 324 |
| 7 | Inventar-/Objektnummer | `\b(?:Nr\.?|No\.)\s*\d{3,6}\b` | `Nr. 457`, `Nr. 6256` | 156 |
| 8 | Datumsstempel (Kontext, keine ID) | `\b\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}\b` | `30.10.1946` | 235 |

## Anwendungshinweise

1. **Deduplizierung**: Muster 6 enthält die Nachläufe von 4 (`4943/51` aus `VI/4943/51`).
   Nach dem Matchen präfix-basiert deduplizieren: ein `VI/…`-Treffer verdrängt
   seinen nackten `/YY`-Treffer; ein `TVK-`-Treffer mit Präfix verdrängt den nackten.
2. **Negative Lookbehind** nötig bei 6, um Daten (`1946/47`) und Preise auszuschließen.
3. **False positives beobachtet**:
   - `B 323` (Aktenzeichen selbst) matcht Pattern 1-Form nicht (kein dritter Block), aber `R 50 457` kann Leitz-Ordnerzahl sein — Kontext prüfen.
   - `H. MUIR 1`, `E 33` — Namen/Zufallskombis → Pattern 1 nur mit mindestens zweibuchstabiger Hanndlung via \(?<=\s\) anwenden oder manuelle Plausibilisierung.
   - `AG-007-NUMBER/B` ist die OCR-gem. importierte Engl. „NUMBER“; `MGBER` vs `MGBPR/B` vs `OMGFR` sind Scanvarianten desselben Kürzels — Normalisierung nötig.
4. **Platzkartenformat**: die Karten sind nach Eingangsquelle (Land) alph. (A–L etc.)
   + röm. Kartenserie + Laufschn. gegliedert; vollständige Form: `^([A-Z])\s+(X{0,3}(?:IX|IV|V?I{0,3}))\s+(\d{1,4})$`.

## Statistik

Familien-Treffer gesamt im Korpus (raw): siehe Tabelle oben.
Chunks mit mindestens einem Platzkarten-/Fallnummern-Treffer: 205 (`vorgang_slash`),
29 (`vi_fallnr`), 21 (`ccp_strict`), 23 (`ag_nummer`).
