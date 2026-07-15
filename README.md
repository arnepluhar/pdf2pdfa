# pdf2pdfa

Konvertiert gescannte PDF-Dateien zu **PDF/A-2b** (ISO 19005-2) mit deutscher OCR und Mixed-Mode-Kompression.

## Funktionen

- **PDF/A-2b** – Langzeitarchivierungsformat nach ISO 19005-2
- **Deutsche OCR** – Texterkennung mit Tesseract (Sprache: Deutsch)
- **Mixed-Mode-Kompression**
  - JBIG2 verlustfrei für S/W-Text (5–10× besser als JPEG)
  - JPEG Quality 85 für farbige Bereiche (visuell verlustfrei)
- **QR-Code-sicher** – JBIG2 verlustfrei erhält QR-Codes exakt
- **Batch-Verarbeitung** – Einzeldateien, Glob-Muster oder ganze Ordner
- **Fortschrittsanzeige** – `[1/5] datei.pdf`
- **Fehlerprotokoll** – optionale Logdatei
- **Statistik** – Dateigröße vorher/nachher, Einsparung in %

## Voraussetzungen

### macOS (Homebrew)

```bash
brew install ocrmypdf
```

Das installiert automatisch alle Abhängigkeiten:
- `ocrmypdf` (v17+)
- `jbig2enc` – JBIG2-Encoder für verlustfreie S/W-Kompression
- `tesseract` – OCR-Engine
- `ghostscript` – PDF/A-Konvertierung

**Deutsche Sprachdaten prüfen:**

```bash
tesseract --list-langs | grep deu
```

Falls `deu` fehlt:

```bash
brew install tesseract-lang
```

### Linux (Debian/Ubuntu)

```bash
sudo apt install ocrmypdf tesseract-ocr-deu jbig2enc
```

### Python

Python 3.10+ wird benötigt. Das Script verwendet nur die Standardbibliothek plus `ocrmypdf`.

## Installation

```bash
git clone https://github.com/arnepluhar/pdf2pdfa.git
cd pdf2pdfa
```

Das Script `pdf2pdfa.py` ist direkt ausführbar – keine weitere Installation nötig.

Optional: Script global verfügbar machen:

```bash
chmod +x pdf2pdfa.py
ln -s "$(pwd)/pdf2pdfa.py" /usr/local/bin/pdf2pdfa
```

## Verwendung

### Einzelne Datei

```bash
python pdf2pdfa.py scan.pdf
# Ausgabe: scan.pdf → pdfa/scan.pdf
```

### Mehrere Dateien

```bash
python pdf2pdfa.py *.pdf
python pdf2pdfa.py rechnung.pdf vertrag.pdf brief.pdf
```

### Ganzer Ordner

```bash
python pdf2pdfa.py /Dokumente/Scans/
# Konvertiert alle *.pdf im Ordner → /Dokumente/Scans/pdfa/
```

### Ausgabe-Ordner anpassen

```bash
# Relativer Unterordner (wird neben der Quelldatei angelegt)
python pdf2pdfa.py *.pdf --output-dir archiv

# Absoluter Pfad
python pdf2pdfa.py /Scans/ --output-dir /Archiv/pdfa
```

### JPEG-Qualität anpassen

```bash
# Höhere Qualität für wichtige Dokumente mit Fotos
python pdf2pdfa.py *.pdf --jpeg-quality 90

# Kleinere Dateien (noch visuell akzeptabel)
python pdf2pdfa.py *.pdf --jpeg-quality 75
```

### Fehlerprotokoll

```bash
python pdf2pdfa.py /Scans/ --log konvertierung.log
```

### Ausführliche Ausgabe

```bash
python pdf2pdfa.py scan.pdf --verbose
```

## Optionen

| Option | Standard | Beschreibung |
|--------|----------|--------------|
| `PDF ...` | – | PDF-Datei(en) oder Verzeichnis |
| `--output-dir ORDNER` | `pdfa` | Ausgabe-Unterordner (relativ oder absolut) |
| `--jpeg-quality 1-100` | `85` | JPEG-Qualität für farbige Bereiche |
| `--log DATEI` | – | Fehlerprotokoll in Datei schreiben |
| `--verbose`, `-v` | – | Ausführliche Debug-Ausgabe |

## Beispielausgabe

```
2026-07-15 10:23:01 [INFO] pdf2pdfa - PDF → PDF/A-2b Konverter
2026-07-15 10:23:01 [INFO] Ausgabe-Ordner: pdfa | JPEG-Qualität: 85
2026-07-15 10:23:01 [INFO] Gefunden: 3 PDF-Datei(en)
2026-07-15 10:23:01 [INFO] [1/3] brief.pdf
2026-07-15 10:23:01 [INFO] Konvertiere: brief.pdf → pdfa/brief.pdf
2026-07-15 10:23:08 [INFO]   OK  7.2s | 4.2 MB → 1.8 MB (57.1% kleiner)
2026-07-15 10:23:08 [INFO] [2/3] rechnung.pdf
...
2026-07-15 10:23:45 [INFO] ============================================================
2026-07-15 10:23:45 [INFO] STATISTIK
2026-07-15 10:23:45 [INFO] ============================================================
2026-07-15 10:23:45 [INFO] Gesamt:       3 Datei(en)
2026-07-15 10:23:45 [INFO] Erfolgreich:  3
2026-07-15 10:23:45 [INFO] Größe vorher: 12.6 MB
2026-07-15 10:23:45 [INFO] Größe nachher: 5.4 MB
2026-07-15 10:23:45 [INFO] Einsparung:   57.1%
2026-07-15 10:23:45 [INFO] Gesamtdauer:  44.3s
2026-07-15 10:23:45 [INFO] ============================================================
```

## Technische Details

### Kompressionsstrategie

Das Script verwendet `--optimize 2` (ausgewogen), das ocrmypdf automatisch entscheiden lässt:

| Bildtyp | Kompression | Begründung |
|---------|-------------|------------|
| S/W-Text, QR-Codes | JBIG2 verlustfrei | 5–10× kleiner als JPEG, exakte Erhaltung |
| Farbige Bereiche, Logos | JPEG Quality 85 | Library-of-Congress-Standard, visuell verlustfrei |
| Graustufen | JPEG Quality 85 | Guter Kompromiss Qualität/Größe |

**Warum kein JPEG2000?**  
Ghostscript konvertiert JPEG2000-Inhalte beim PDF/A-Export automatisch zu JPEG (bekannte Einschränkung, GitHub Issue #445 – not planned). JPEG Quality 85 ist der empfohlene Ersatz.

### Dokumente mit vorhandenem OCR-Text

Falls ein PDF bereits OCR-Text enthält, wird automatisch auf `skip_text=True` zurückgegriffen: Das Dokument wird trotzdem zu PDF/A-2b konvertiert und komprimiert, aber nicht erneut per OCR verarbeitet.

### Ausgabe-Ordner-Logik

- **Relativer Pfad** (z. B. `pdfa`): Wird als Unterordner neben jeder Quelldatei angelegt
- **Absoluter Pfad** (z. B. `/Archiv/pdfa`): Alle Ausgabedateien landen in diesem Ordner

## Architektur-Entscheidungen

Siehe [docs/adr-001-tool-choice.md](docs/adr-001-tool-choice.md) für die vollständige Begründung der Tool-Wahl (ocrmypdf vs. Ghostscript direkt vs. pypdf2 etc.).

## Lizenz

MIT – siehe [LICENSE](LICENSE)
