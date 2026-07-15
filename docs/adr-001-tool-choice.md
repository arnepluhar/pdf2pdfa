# ADR-001: Tool-Wahl für PDF → PDF/A-2b Konvertierung mit OCR

## Status
Akzeptiert

## Datum
2026-07-15

## Kontext

Wir benötigen ein Kommandozeilen-Script, das gescannte PDF-Dokumente (überwiegend deutschsprachige Behörden- und Versicherungsschreiben) in das Langzeitarchivierungsformat PDF/A-2b konvertiert. Die Anforderungen:

- **OCR**: Texterkennung auf Deutsch (Tesseract-Engine)
- **PDF/A-2b**: ISO 19005-2 konformes Ausgabeformat
- **Mixed-Mode-Kompression**: JBIG2 (verlustfrei) für S/W-Textbereiche, JPEG (Quality 85) für farbige Elemente
- **Kleine Dateigröße**: Maximale Kompression ohne sichtbare Qualitätsverluste
- **Batch-Verarbeitung**: Mehrere Dateien in einem Durchlauf

### Dokumenttypen (analysierte Beispiele)
1. **Generali-Versicherung** (14 Seiten): Gescanntes S/W-Dokument, Tabellen, Barcodes, Unterschriften
2. **KNAPPSCHAFT-Schreiben** (5 Seiten): Farbiges Dokument mit rotem Logo, QR-Codes, SEPA-Überweisungsträger

---

## Entscheidung

**Gewähltes Tool: `ocrmypdf`**

---

## Begründung

### Warum ocrmypdf?

#### 1. Alle Anforderungen in einem Tool
`ocrmypdf` kombiniert OCR, PDF/A-Konvertierung und Bildoptimierung in einer einzigen Pipeline. Alternativen erfordern manuelle Verkettung mehrerer Tools.

#### 2. Nutzt vorhandene Infrastruktur
Die Systemumgebung hat bereits installiert:
- **Tesseract 5.5.2** (`/opt/homebrew/bin/tesseract`) — ocrmypdf nutzt dies direkt
- **Ghostscript 10.06.0+** (`/opt/local/bin/gs`) — ocrmypdf nutzt dies für PDF/A-Konvertierung

Kein Neuaufbau einer Verarbeitungspipeline nötig.

#### 3. Native JBIG2-Unterstützung
Mit `jbig2enc` als optionaler Abhängigkeit aktiviert ocrmypdf automatisch JBIG2-Kompression für Bi-Level-Bildbereiche (S/W-Text). Dies ist die effizienteste Kompression für gescannte Textdokumente.

#### 4. PDF/A-2b-Konformität
ocrmypdf erzeugt nativ PDF/A-2b-konforme Ausgaben via Ghostscript. PDF/A-2b (ISO 19005-2) unterstützt:
- JBIG2-Kompression (nicht in PDF/A-1 verfügbar)
- Moderne Schrifteinbettung
- Transparenz

#### 5. Python-basiert und erweiterbar
Als Python-Bibliothek und CLI-Tool lässt sich ocrmypdf einfach in eigene Scripts einbinden, mit Fortschrittsanzeige, Fehlerbehandlung und Statistiken.

#### 6. Aktive Wartung und Dokumentation
- GitHub: https://github.com/ocrmypdf/OCRmyPDF
- Letzte Version: 16.x (aktiv gepflegt)
- Umfangreiche Dokumentation: https://ocrmypdf.readthedocs.io/

---

## Verworfene Alternativen

### Pure Ghostscript
- ✅ Bereits installiert
- ❌ Keine OCR-Integration
- ❌ Manuelle Bildoptimierung erforderlich
- ❌ Komplexe Konfiguration für PDF/A-Konformität

### img2pdf + Tesseract (manuelle Pipeline)
- ✅ Volle Kontrolle über jeden Schritt
- ❌ Kein integriertes PDF/A-Output
- ❌ Keine automatische Bildoptimierung
- ❌ Deutlich mehr Code und Fehlerquellen

### pdftk / pdftk-java
- ✅ Bereits installiert
- ❌ Keine OCR-Funktion
- ❌ Keine PDF/A-Konvertierung
- ❌ Keine Bildkompression

### Adobe Acrobat / kommerzielle Tools
- ❌ Kostenpflichtig
- ❌ Keine Automatisierung ohne API
- ❌ Nicht Open Source

---

## Kompression: Mixed-Mode-Strategie

### Warum Mixed-Mode statt reinem JBIG2?

JBIG2 ist ein **Bi-Level-Format** (1-bit: nur schwarz/weiß). Farbige Elemente wie:
- Rote Firmenlogos (KNAPPSCHAFT)
- Gelbe Formularfelder (SEPA-Überweisungsträger)
- QR-Codes mit Farbhintergrund

...würden bei reiner JBIG2-Verarbeitung zu S/W degradiert oder verloren gehen.

### Gewählte Strategie

| Bildbereich | Kompression | Begründung |
|-------------|-------------|------------|
| S/W-Text, Linien | JBIG2 verlustfrei | Beste Kompression für Bi-Level-Inhalte |
| Farbige Elemente | JPEG Quality 85 | "Visuell verlustfrei" (Library of Congress Standard) |
| QR-Codes | JPEG Quality 85 | Reed-Solomon-Fehlerkorrektur macht QR-Codes robust |

ocrmypdf erkennt automatisch den Inhaltstyp pro Bildbereich und wählt die optimale Kompression.

### Warum nicht JPEG2000?

JPEG2000 wäre theoretisch ideal für farbige Bereiche in PDF/A-2b (ISO 15444-1 ist explizit erlaubt). **Jedoch**: Ghostscript konvertiert JPEG2000-Inhalte bei der PDF/A-Erstellung intern zu Standard-JPEG. ocrmypdf unterstützt keine JPEG2000-Ausgabe (GitHub Issue #445, geschlossen als "not planned").

JPEG Quality 85 ist der empfohlene Ersatz:
- Kompressionsrate ~8:1 (visuell verlustfrei für Scans)
- Bewährt nach NDNP/Library of Congress Standards
- Keine sichtbaren Artefakte bei Schrift oder Logos

---

## Konfiguration

```bash
ocrmypdf \
  --optimize 2 \
  --jpeg-quality 85 \
  --output-type pdfa-2 \
  -l deu \
  input.pdf output.pdf
```

### Parameter-Erklärung

| Parameter | Wert | Bedeutung |
|-----------|------|-----------|
| `--optimize` | `2` | Aktiviert JBIG2 + JPEG-Optimierung |
| `--jpeg-quality` | `85` | JPEG-Qualität für Farbbereiche (1-100) |
| `--output-type` | `pdfa-2` | PDF/A-2b Ausgabe |
| `-l` | `deu` | Tesseract OCR-Sprache: Deutsch |

---

## Konsequenzen

### Positiv
- Einfache Installation via `brew install ocrmypdf jbig2enc`
- Nutzt vorhandene Tesseract + Ghostscript Installation
- Automatische Mixed-Mode-Kompression ohne manuelle Konfiguration
- PDF/A-2b-Konformität out-of-the-box
- Gute Lesbarkeit von Schrift und QR-Codes

### Negativ / Einschränkungen
- Kein JPEG2000-Output (Ghostscript-Limitation)
- Verarbeitungszeit höher als reine Ghostscript-Konvertierung (OCR-Overhead)
- Abhängigkeit von externem Tool (ocrmypdf, jbig2enc)

### Risiken
- Bei sehr hellen Farben (z.B. hellgelbe Felder) kann JPEG Quality 85 leichte Farbverschiebungen erzeugen → ggf. auf Quality 90 erhöhen
- JBIG2 verlustfrei: kein Risiko für Zeichensubstitution (nur bei `--jbig2-lossy` relevant)
