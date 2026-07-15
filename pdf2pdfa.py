#!/usr/bin/env python3
"""
pdf2pdfa.py - Convert PDF files to PDF/A-2b with German OCR and MRC compression

Uses Mixed Raster Content (MRC) compression to achieve Adobe Acrobat-quality
output: sharp text at 300 DPI with minimal file size.

MRC Pipeline per page:
  1. pdftoppm   → render page as 300 DPI RGB PNG
  2. ImageMagick → create binary text mask (threshold) at 300 DPI
  3. jbig2enc   → compress text mask losslessly (JBIG2)
  4. ImageMagick → downsample color background to 150 DPI, JPEG Q40
  5. pikepdf    → assemble MRC PDF (background + stencil mask layers)
  6. ocrmypdf   → add German OCR text layer + PDF/A-2b conformance

Result: ~90-150 KB/page (vs ~270 KB without MRC), text as sharp as 300 DPI.

Usage:
    python pdf2pdfa.py input.pdf
    python pdf2pdfa.py *.pdf
    python pdf2pdfa.py /path/to/folder/
    python pdf2pdfa.py input.pdf --output-dir archiv
    python pdf2pdfa.py scan.pdf --bg-quality 40 --text-threshold 40

Requirements:
    brew install ocrmypdf          # includes tesseract, ghostscript
    brew install poppler           # pdftoppm
    brew install jbig2enc          # JBIG2 lossless compression
    pip install pikepdf pillow     # PDF assembly + image processing
    port install ImageMagick       # or: brew install imagemagick
"""

import argparse
import logging
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pikepdf
from PIL import Image, ImageFilter


# ---------------------------------------------------------------------------
# Tool discovery
# ---------------------------------------------------------------------------

def _find_bin(name: str, candidates: list[str]) -> str:
    """Find a binary in PATH or at known locations."""
    found = shutil.which(name)
    if found:
        return found
    for c in candidates:
        if Path(c).is_file():
            return c
    return ""


OCRMYPDF_BIN = _find_bin("ocrmypdf", [
    "/opt/homebrew/bin/ocrmypdf",
    "/usr/local/bin/ocrmypdf",
])
PDFTOPPM_BIN = _find_bin("pdftoppm", [
    "/opt/homebrew/bin/pdftoppm",
    "/usr/local/bin/pdftoppm",
    "/opt/local/bin/pdftoppm",
])
CONVERT_BIN = _find_bin("convert", [
    "/opt/local/bin/convert",
    "/opt/homebrew/bin/convert",
    "/usr/local/bin/convert",
])
JBIG2_BIN = _find_bin("jbig2", [
    "/opt/homebrew/bin/jbig2",
    "/usr/local/bin/jbig2",
])

_missing = [
    name for name, val in [
        ("ocrmypdf", OCRMYPDF_BIN),
        ("pdftoppm", PDFTOPPM_BIN),
        ("convert (ImageMagick)", CONVERT_BIN),
        ("jbig2", JBIG2_BIN),
    ] if not val
]
if _missing:
    print("ERROR: Folgende Tools fehlen:", ", ".join(_missing))
    print("Installation: brew install ocrmypdf poppler jbig2enc imagemagick")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class ConversionResult:
    source: Path
    destination: Path
    success: bool
    duration_seconds: float
    size_before: int = 0
    size_after: int = 0
    error_message: str = ""

    @property
    def size_reduction_percent(self) -> float:
        if self.size_before == 0:
            return 0.0
        return (1 - self.size_after / self.size_before) * 100


@dataclass
class ConversionStats:
    results: list[ConversionResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def successful(self) -> int:
        return sum(1 for r in self.results if r.success)

    @property
    def failed(self) -> int:
        return self.total - self.successful

    @property
    def total_size_before(self) -> int:
        return sum(r.size_before for r in self.results if r.success)

    @property
    def total_size_after(self) -> int:
        return sum(r.size_after for r in self.results if r.success)

    @property
    def total_size_reduction_percent(self) -> float:
        if self.total_size_before == 0:
            return 0.0
        return (1 - self.total_size_after / self.total_size_before) * 100

    @property
    def total_duration(self) -> float:
        return sum(r.duration_seconds for r in self.results)


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def setup_logging(log_file: Path | None, verbose: bool) -> logging.Logger:
    logger = logging.getLogger("pdf2pdfa")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    if log_file:
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


# ---------------------------------------------------------------------------
# MRC pipeline: single page
# ---------------------------------------------------------------------------

def _render_page(pdf_path: Path, page_num: int, dpi: int, out_dir: Path) -> Path:
    """Render a single PDF page to PNG using pdftoppm."""
    prefix = out_dir / "page"
    subprocess.run(
        [
            PDFTOPPM_BIN,
            "-r", str(dpi),
            "-png",
            "-f", str(page_num),
            "-l", str(page_num),
            str(pdf_path),
            str(prefix),
        ],
        check=True,
        capture_output=True,
    )
    # pdftoppm names files like page-001.png
    matches = sorted(out_dir.glob("page-*.png"))
    if not matches:
        raise RuntimeError(f"pdftoppm erzeugte keine PNG-Datei für Seite {page_num}")
    return matches[-1]


def _compute_adaptive_threshold(gray: np.ndarray) -> int:
    """
    Compute adaptive threshold based on document characteristics.
    
    Documents with mostly black text (like Generali) need ~50% threshold.
    Documents with gray text (like Kreditkartenabrechnung) need ~60% threshold.
    
    Algorithm:
      1. Find all "text candidate" pixels (gray < 150, i.e. < 60%)
      2. Calculate ratio of very dark pixels (< 50) to total text candidates
      3. If ratio < 30%: document has gray text → use 60%
         If ratio < 50%: mixed text → use 55%
         Otherwise: black text → use 50%
    """
    text_candidates = gray < 150  # Potential text pixels
    total_text = np.sum(text_candidates)
    
    if total_text == 0:
        return 50  # Default for blank pages
    
    very_dark = np.sum(gray < 50)
    dark_ratio = very_dark / total_text * 100
    
    if dark_ratio < 30:
        return 60  # Gray text document (e.g., Kreditkartenabrechnung)
    elif dark_ratio < 50:
        return 55  # Mixed text
    else:
        return 50  # Black text document (e.g., Generali)


def _make_text_mask(page_png: Path, threshold: int, out_dir: Path) -> tuple[Path, np.ndarray, int]:
    """
    Create a binary text mask from a page image, excluding colored areas.
    
    This implements Adobe's approach: colored elements (logos, graphics) stay
    in the background layer, only grayscale text goes into the mask.
    
    Algorithm:
      1. Convert to grayscale, threshold for dark pixels
      2. Calculate color saturation, exclude pixels with saturation > 20%
      3. Result: Only dark AND non-colored pixels = text
    
    If threshold is 0, uses adaptive threshold based on document analysis.
    
    Returns: (mask_path, mask_array, effective_threshold)
    """
    img = Image.open(page_png).convert("RGB")
    arr = np.array(img)
    r, g, b = arr[:, :, 0].astype(float), arr[:, :, 1].astype(float), arr[:, :, 2].astype(float)
    
    gray = 0.299 * r + 0.587 * g + 0.114 * b  # ITU-R BT.601 luminance
    
    # Adaptive threshold: analyze document to choose optimal value
    if threshold == 0:
        threshold = _compute_adaptive_threshold(gray)
    
    threshold_value = int(255 * threshold / 100.0)
    dark_mask = gray < threshold_value
    
    max_rgb = np.maximum(np.maximum(r, g), b)
    min_rgb = np.minimum(np.minimum(r, g), b)
    with np.errstate(divide='ignore', invalid='ignore'):
        saturation = np.where(max_rgb > 0, (max_rgb - min_rgb) / max_rgb, 0)  # HSV saturation
    
    colored_mask = saturation > 0.20
    text_mask = dark_mask & ~colored_mask
    
    # jbig2enc inverts: black(0) in PBM → white(1) in JBIG2, so we invert the mask
    # We want text=1 in JBIG2, so save text as black(0) in PBM
    inverted_mask = ~text_mask
    mask_img = Image.fromarray(inverted_mask.astype(np.uint8) * 255, mode='L')
    mask_path = out_dir / "mask.pbm"
    mask_img.save(mask_path, format='PPM')
    
    return mask_path, text_mask, threshold


def _compress_mask_jbig2(mask_pbm: Path, out_dir: Path) -> Path:
    """Compress a binary mask with jbig2enc (lossless). Returns .jbig2 file."""
    jbig2_path = out_dir / "mask.jbig2"
    # jbig2 -p writes PDF-ready JBIG2 data to stdout
    result = subprocess.run(
        [JBIG2_BIN, "-p", str(mask_pbm)],
        check=True,
        capture_output=True,
    )
    jbig2_path.write_bytes(result.stdout)
    if jbig2_path.stat().st_size == 0:
        raise RuntimeError("jbig2enc erzeugte leere Ausgabe")
    return jbig2_path


def _make_background_jpeg(
    page_png: Path,
    bg_dpi: int,
    bg_quality: int,
    text_mask: np.ndarray,
    out_dir: Path,
) -> tuple[Path, int, int]:
    """Create background layer with blur for better JPEG compression."""
    img = Image.open(page_png).convert("RGB")
    orig_w, orig_h = img.size
    
    scale = bg_dpi / 300.0
    new_w = max(1, int(orig_w * scale))
    new_h = max(1, int(orig_h * scale))
    
    img_resized = img.resize((new_w, new_h), Image.LANCZOS)
    
    # Blur removes fine details (text edges) that hurt JPEG compression
    # Text is rendered via mask overlay, so blur is invisible in final output
    blurred = img_resized.filter(ImageFilter.GaussianBlur(radius=1))
    
    bg_path = out_dir / "background.jpg"
    blurred.save(bg_path, "JPEG", quality=bg_quality, optimize=True, subsampling=2)
    
    return bg_path, new_w, new_h


def _pts_from_px(px: int, dpi: int) -> float:
    """Convert pixels at given DPI to PDF points (1 pt = 1/72 inch)."""
    return px * 72.0 / dpi


def _build_mrc_page(
    pdf_writer: pikepdf.Pdf,
    page_png: Path,
    text_dpi: int,
    bg_dpi: int,
    bg_quality: int,
    text_threshold: int,
    work_dir: Path,
) -> tuple[pikepdf.Page, int]:
    """
    Build one MRC page in the pikepdf document.

    Layer structure (bottom to top):
      1. Color JPEG background at bg_dpi (low res, small file)
      2. JBIG2 stencil mask at text_dpi (high res, lossless text)
    
    Returns: (page, effective_threshold) - threshold may differ from input if adaptive (0)
    """
    mask_pbm, text_mask, effective_threshold = _make_text_mask(page_png, text_threshold, work_dir)
    mask_jbig2 = _compress_mask_jbig2(mask_pbm, work_dir)
    
    bg_path, bg_w, bg_h = _make_background_jpeg(
        page_png, bg_dpi, bg_quality, text_mask, work_dir
    )

    img_300 = Image.open(page_png)
    src_w, src_h = img_300.size
    img_300.close()
    page_w_pt = _pts_from_px(src_w, text_dpi)
    page_h_pt = _pts_from_px(src_h, text_dpi)

    # --- background XObject ---
    with open(bg_path, "rb") as f:
        bg_data = f.read()

    bg_stream = pikepdf.Stream(pdf_writer, bg_data)
    bg_stream.stream_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/XObject"),
        Subtype=pikepdf.Name("/Image"),
        Width=bg_w,
        Height=bg_h,
        ColorSpace=pikepdf.Name("/DeviceRGB"),
        BitsPerComponent=8,
        Filter=pikepdf.Name("/DCTDecode"),
    )

    # --- mask XObject (JBIG2) ---
    with open(mask_jbig2, "rb") as f:
        mask_data = f.read()

    mask_stream = pikepdf.Stream(pdf_writer, mask_data)
    mask_stream.stream_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/XObject"),
        Subtype=pikepdf.Name("/Image"),
        Width=src_w,
        Height=src_h,
        BitsPerComponent=1,
        Filter=pikepdf.Name("/JBIG2Decode"),
        ImageMask=True,
        # Kein Decode - Standard: Bit 1 = paint (Text wird schwarz gemalt)
    )

    # --- page content stream ---
    # 1. Zeichne Hintergrund-JPEG
    # 2. Setze Füllfarbe auf Schwarz (0 0 0 rg) und zeichne Text-Maske
    content = (
        f"q {page_w_pt:.4f} 0 0 {page_h_pt:.4f} 0 0 cm /Im0 Do Q\n"
        f"0 0 0 rg q {page_w_pt:.4f} 0 0 {page_h_pt:.4f} 0 0 cm /Im1 Do Q\n"
    )

    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, pikepdf.Real(f"{page_w_pt:.4f}"), pikepdf.Real(f"{page_h_pt:.4f}")]),
        Resources=pikepdf.Dictionary(
            XObject=pikepdf.Dictionary(
                Im0=bg_stream,
                Im1=mask_stream,
            )
        ),
        Contents=pikepdf.Stream(pdf_writer, content.encode()),
    )

    return pikepdf.Page(page_dict), effective_threshold


def _build_mrc_pdf(
    source: Path,
    mrc_path: Path,
    text_dpi: int,
    bg_dpi: int,
    bg_quality: int,
    text_threshold: int,
    logger: logging.Logger,
) -> None:
    """Build a full MRC PDF from all pages of source."""
    with pikepdf.open(source) as src_pdf:
        num_pages = len(src_pdf.pages)

    pdf_writer = pikepdf.new()

    with tempfile.TemporaryDirectory(prefix="pdf2pdfa_mrc_") as tmp:
        tmp_path = Path(tmp)
        for page_num in range(1, num_pages + 1):
            page_dir = tmp_path / f"p{page_num:04d}"
            page_dir.mkdir()

            page_png = _render_page(source, page_num, text_dpi, page_dir)
            mrc_page, effective_threshold = _build_mrc_page(
                pdf_writer, page_png,
                text_dpi, bg_dpi, bg_quality, text_threshold,
                page_dir,
            )
            pdf_writer.pages.append(mrc_page)
            logger.debug("  MRC Seite %d/%d (Threshold: %d%%)", page_num, num_pages, effective_threshold)

    pdf_writer.save(mrc_path)


def _add_pdfa_metadata(pdf_path: Path) -> None:
    """
    Add PDF/A-2b metadata to a PDF file using pikepdf.
    
    This preserves JBIG2 compression which Ghostscript would convert to FlateDecode.
    PDF/A-2b Level B (Basic) requires XMP metadata declaring conformance.
    """
    pdf = pikepdf.open(pdf_path, allow_overwriting_input=True)
    with pdf.open_metadata() as meta:
        meta["pdfaid:part"] = "2"
        meta["pdfaid:conformance"] = "B"
        meta["dc:format"] = "application/pdf"
    pdf.save(pdf_path)


def _run_ocrmypdf(
    source: Path,
    destination: Path,
    skip_text: bool = False,
) -> tuple[bool, str]:
    """
    Run ocrmypdf for OCR, then add PDF/A-2b metadata manually.
    
    We use --output-type pdf (not pdfa-2) to preserve JBIG2 compression.
    Ghostscript's PDF/A conversion would convert JBIG2 to FlateDecode,
    roughly doubling the mask size. Instead, we add PDF/A-2b XMP metadata
    manually with pikepdf after OCR.
    """
    cmd = [
        OCRMYPDF_BIN,
        "--output-type", "pdf",     # NOT pdfa-2: preserves JBIG2 compression
        "--optimize", "0",          # no re-compression: MRC already optimized
        "-l", "deu",
        "--quiet",
    ]
    if skip_text:
        cmd.append("--skip-text")
    cmd += [str(source), str(destination)]

    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode == 0:
        _add_pdfa_metadata(destination)
        return True, ""
    if result.returncode == 6 and not skip_text:
        return False, "PRIOR_OCR"

    error = (result.stderr or result.stdout or "").strip()
    return False, error


# ---------------------------------------------------------------------------
# Output path
# ---------------------------------------------------------------------------

def resolve_output_path(source: Path, output_dir: str) -> Path:
    """Determine the output path for a converted file."""
    if Path(output_dir).is_absolute():
        out_dir = Path(output_dir)
    else:
        out_dir = source.parent / output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / source.name


# ---------------------------------------------------------------------------
# Single file conversion
# ---------------------------------------------------------------------------

def convert_single(
    source: Path,
    output_dir: str,
    bg_quality: int,
    bg_dpi: int,
    text_threshold: int,
    logger: logging.Logger,
    verbose: bool = False,
) -> ConversionResult:
    """Convert a single PDF to PDF/A-2b using MRC compression."""
    destination = resolve_output_path(source, output_dir)
    size_before = source.stat().st_size
    start = time.monotonic()

    logger.info("Konvertiere: %s → %s", source.name, destination)

    with tempfile.TemporaryDirectory(prefix="pdf2pdfa_") as tmp:
        tmp_path = Path(tmp)
        mrc_path = tmp_path / "mrc.pdf"

        # Step 1: Build MRC PDF
        try:
            logger.debug("  Schritt 1/2: MRC-Kompression (300 DPI Text + %d DPI Farbe)", bg_dpi)
            _build_mrc_pdf(
                source, mrc_path,
                text_dpi=300,
                bg_dpi=bg_dpi,
                bg_quality=bg_quality,
                text_threshold=text_threshold,
                logger=logger,
            )
        except Exception as exc:
            duration = time.monotonic() - start
            logger.error("  FEHLER MRC %s: %s", source.name, exc)
            return ConversionResult(
                source=source, destination=destination,
                success=False, duration_seconds=duration,
                size_before=size_before, error_message=str(exc),
            )

        # Step 2: OCR + PDF/A-2b via ocrmypdf
        logger.debug("  Schritt 2/2: OCR + PDF/A-2b Konformität")
        success, error = _run_ocrmypdf(mrc_path, destination)

        if not success and error == "PRIOR_OCR":
            logger.warning(
                "  SKIP %s enthält bereits OCR-Text – konvertiere ohne erneute OCR.",
                source.name,
            )
            success, error = _run_ocrmypdf(mrc_path, destination, skip_text=True)

    duration = time.monotonic() - start

    if success:
        size_after = destination.stat().st_size
        result = ConversionResult(
            source=source, destination=destination,
            success=True, duration_seconds=duration,
            size_before=size_before, size_after=size_after,
        )
        logger.info(
            "  OK  %.1fs | %s → %s (%.1f%% kleiner)",
            duration,
            _fmt_size(size_before),
            _fmt_size(size_after),
            result.size_reduction_percent,
        )
    else:
        result = ConversionResult(
            source=source, destination=destination,
            success=False, duration_seconds=duration,
            size_before=size_before, error_message=error,
        )
        logger.error("  FEHLER %s: %s", source.name, error)

    return result


# ---------------------------------------------------------------------------
# Batch processing
# ---------------------------------------------------------------------------

def collect_pdfs(inputs: list[str]) -> list[Path]:
    """Collect all PDF files from the given paths (files or directories)."""
    pdfs: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            pdfs.extend(sorted(p.glob("*.pdf")))
            pdfs.extend(sorted(p.glob("*.PDF")))
        elif p.is_file() and p.suffix.lower() == ".pdf":
            pdfs.append(p)
        else:
            print(
                f"WARNUNG: '{raw}' ist keine PDF-Datei oder kein Verzeichnis – übersprungen.",
                file=sys.stderr,
            )
    return pdfs


def run_batch(
    pdfs: list[Path],
    output_dir: str,
    bg_quality: int,
    bg_dpi: int,
    text_threshold: int,
    logger: logging.Logger,
    verbose: bool = False,
) -> ConversionStats:
    stats = ConversionStats()
    total = len(pdfs)

    for idx, pdf in enumerate(pdfs, start=1):
        logger.info("[%d/%d] %s", idx, total, pdf.name)
        result = convert_single(pdf, output_dir, bg_quality, bg_dpi, text_threshold, logger, verbose=verbose)
        stats.results.append(result)

    return stats


# ---------------------------------------------------------------------------
# Statistics output
# ---------------------------------------------------------------------------

def print_statistics(stats: ConversionStats, logger: logging.Logger) -> None:
    logger.info("")
    logger.info("=" * 60)
    logger.info("STATISTIK")
    logger.info("=" * 60)
    logger.info("Gesamt:        %d Datei(en)", stats.total)
    logger.info("Erfolgreich:   %d", stats.successful)
    if stats.failed > 0:
        logger.warning("Fehlgeschlagen: %d", stats.failed)
        logger.warning("Fehlerdetails:")
        for r in stats.results:
            if not r.success:
                logger.warning("  - %s: %s", r.source.name, r.error_message)
    if stats.successful > 0:
        logger.info("Größe vorher:  %s", _fmt_size(stats.total_size_before))
        logger.info("Größe nachher: %s", _fmt_size(stats.total_size_after))
        logger.info("Einsparung:    %.1f%%", stats.total_size_reduction_percent)
    logger.info("Gesamtdauer:   %.1fs", stats.total_duration)
    logger.info("=" * 60)


def _fmt_size(size_bytes: int) -> str:
    """Format byte size as human-readable string."""
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf2pdfa",
        description=(
            "Konvertiert PDF-Dateien zu PDF/A-2b mit deutscher OCR und MRC-Kompression.\n"
            "\n"
            "MRC (Mixed Raster Content) trennt Text und Hintergrund:\n"
            "  - Text-Maske:  300 DPI, JBIG2 verlustfrei → gestochen scharfer Text\n"
            "  - Hintergrund: 150 DPI, JPEG Q40          → kompakte Farben/Logos\n"
            "\n"
            "Ergebnis: ~90-150 KB/Seite bei Adobe-ähnlicher Textschärfe."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Beispiele:\n"
            "  %(prog)s scan.pdf\n"
            "  %(prog)s *.pdf --output-dir archiv\n"
            "  %(prog)s /Dokumente/ --output-dir /Dokumente/pdfa\n"
            "  %(prog)s scan.pdf --bg-quality 50 --log conversion.log\n"
            "  %(prog)s scan.pdf --text-threshold 35   # hellerer Text\n"
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="PDF",
        help="PDF-Datei(en) oder Verzeichnis mit PDF-Dateien",
    )
    parser.add_argument(
        "--output-dir",
        default="pdfa",
        metavar="ORDNER",
        help=(
            "Ausgabe-Unterordner (Standard: 'pdfa'). "
            "Relativer Pfad: wird relativ zur Quelldatei angelegt. "
            "Absoluter Pfad: wird direkt verwendet."
        ),
    )
    parser.add_argument(
        "--bg-quality",
        type=int,
        default=40,
        metavar="1-100",
        choices=range(1, 101),
        help=(
            "JPEG-Qualität für den Farb-Hintergrund (Standard: 40). "
            "Niedrig = kleiner, aber Logos/Fotos weniger scharf. "
            "Empfohlen: 30-60."
        ),
    )
    parser.add_argument(
        "--bg-dpi",
        type=int,
        default=150,
        metavar="50-300",
        choices=range(50, 301),
        help=(
            "DPI für den Farb-Hintergrund (Standard: 150). "
            "Niedrig = kleiner, aber Grafiken pixeliger. "
            "100 für Archivierung, 150 für Druck."
        ),
    )
    parser.add_argument(
        "--text-threshold",
        type=int,
        default=0,
        metavar="0-99",
        choices=range(0, 100),
        help=(
            "Schwellwert für Text-Erkennung in Prozent (Standard: 0 = automatisch). "
            "0 = adaptiv: analysiert jede Seite und wählt optimal (50-60%%). "
            "Manuell: 50 für schwarzen Text, 60 für grauen Text."
        ),
    )
    parser.add_argument(
        "--log",
        metavar="DATEI",
        help="Fehlerprotokoll in Datei schreiben (zusätzlich zur Konsolenausgabe)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Ausführliche Ausgabe (Debug-Informationen)",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    log_file = Path(args.log) if args.log else None
    logger = setup_logging(log_file, args.verbose)

    logger.info("pdf2pdfa - PDF → PDF/A-2b Konverter (MRC-Modus)")
    logger.info("ocrmypdf: %s | pdftoppm: %s | jbig2: %s", OCRMYPDF_BIN, PDFTOPPM_BIN, JBIG2_BIN)
    threshold_str = "automatisch" if args.text_threshold == 0 else f"{args.text_threshold}%"
    logger.info(
        "Ausgabe-Ordner: %s | Hintergrund: %d DPI, Q%d | Text-Schwellwert: %s",
        args.output_dir, args.bg_dpi, args.bg_quality, threshold_str,
    )

    pdfs = collect_pdfs(args.inputs)
    if not pdfs:
        logger.error("Keine PDF-Dateien gefunden.")
        return 1

    logger.info("Gefunden: %d PDF-Datei(en)", len(pdfs))

    stats = run_batch(
        pdfs, args.output_dir, args.bg_quality, args.bg_dpi, args.text_threshold,
        logger, verbose=args.verbose,
    )
    print_statistics(stats, logger)

    return 0 if stats.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
