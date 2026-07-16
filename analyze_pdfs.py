#!/usr/bin/env python3
"""
PDF Analyzer - Analyzes PDFs for cleanup preprocessing.
Extracts: page count, resolution, OCR language, color mode, file size, PDF/A status.
"""

import subprocess
import sys
from pathlib import Path
from dataclasses import dataclass
import json
import re


@dataclass
class PDFInfo:
    path: Path
    pages: int = 0
    width_pt: float = 0
    height_pt: float = 0
    dpi_x: int = 0
    dpi_y: int = 0
    color_mode: str = "unknown"
    has_ocr: bool = False
    ocr_langs: list = None
    is_pdfa: bool = False
    pdfa_version: str = ""
    file_size_kb: int = 0
    image_count: int = 0
    needs_deskew: bool = False
    has_transparency: bool = False
    
    def __post_init__(self):
        if self.ocr_langs is None:
            self.ocr_langs = []


def run_cmd(cmd: list[str], timeout: int = 30) -> tuple[str, str, int]:
    """Run command and return stdout, stderr, returncode."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        return result.stdout, result.stderr, result.returncode
    except subprocess.TimeoutExpired:
        return "", "timeout", -1
    except FileNotFoundError:
        return "", f"command not found: {cmd[0]}", -1


def get_pdfinfo(pdf_path: Path) -> dict:
    """Get basic PDF info using pdfinfo (poppler)."""
    stdout, stderr, rc = run_cmd(["pdfinfo", str(pdf_path)])
    if rc != 0:
        return {}
    
    info = {}
    for line in stdout.splitlines():
        if ":" in line:
            key, val = line.split(":", 1)
            info[key.strip()] = val.strip()
    return info


def get_image_info(pdf_path: Path) -> list[dict]:
    """Get embedded image info using pdfimages -list.
    
    pdfimages -list output format:
    page num type width height color comp bpc enc interp object ID x-ppi y-ppi size ratio
    """
    stdout, stderr, rc = run_cmd(["pdfimages", "-list", str(pdf_path)])
    if rc != 0:
        return []
    
    images = []
    lines = stdout.strip().splitlines()
    if len(lines) < 2:
        return []
    
    for line in lines[2:]:
        parts = line.split()
        if len(parts) >= 12:
            def safe_int(s):
                try:
                    return int(s)
                except ValueError:
                    return 0
            
            images.append({
                "page": safe_int(parts[0]),
                "type": parts[2],
                "width": safe_int(parts[3]),
                "height": safe_int(parts[4]),
                "color": parts[5],
                "comp": safe_int(parts[6]),
                "bpc": safe_int(parts[7]),
                "enc": parts[8],
                "x_ppi": safe_int(parts[12]),
                "y_ppi": safe_int(parts[13]),
            })
    return images


def check_ocr_text(pdf_path: Path) -> tuple[bool, list[str]]:
    """Check if PDF has OCR text layer using pdftotext."""
    stdout, stderr, rc = run_cmd(["pdftotext", "-l", "1", str(pdf_path), "-"])
    has_text = bool(stdout.strip()) and len(stdout.strip()) > 10
    
    langs = []
    stdout2, _, rc2 = run_cmd(["pdffonts", str(pdf_path)])
    if rc2 == 0 and stdout2:
        pass
    
    return has_text, langs


def check_pdfa_status(pdf_path: Path) -> tuple[bool, str]:
    """Check PDF/A compliance using pikepdf metadata.
    
    Returns (is_pdfa, version_string) where version_string is like "PDF/A-2b".
    """
    try:
        import pikepdf
        with pikepdf.open(pdf_path) as pdf:
            meta = pdf.open_metadata()
            if meta:
                xml = str(meta)
                if "pdfaid:part" in xml.lower():
                    # Extract part (1, 2, 3) and conformance (A, B, U)
                    part_match = re.search(r'pdfaid:part[="\s>]+(\d+)', xml, re.IGNORECASE)
                    conf_match = re.search(r'pdfaid:conformance[="\s>]+([ABUabu])', xml, re.IGNORECASE)
                    
                    if part_match:
                        part = part_match.group(1)
                        conf = conf_match.group(1).lower() if conf_match else ""
                        return True, f"PDF/A-{part}{conf}"
                    return True, "PDF/A"
    except Exception:
        pass
    return False, ""


def detect_color_mode(images: list[dict]) -> str:
    """Detect predominant color mode from images."""
    if not images:
        return "unknown"
    
    color_counts = {"gray": 0, "rgb": 0, "cmyk": 0, "index": 0}
    for img in images:
        color = img.get("color", "").lower()
        if "gray" in color:
            color_counts["gray"] += 1
        elif "rgb" in color:
            color_counts["rgb"] += 1
        elif "cmyk" in color:
            color_counts["cmyk"] += 1
        elif "index" in color:
            color_counts["index"] += 1
    
    if color_counts["gray"] > 0 and color_counts["rgb"] == 0 and color_counts["cmyk"] == 0:
        return "grayscale"
    elif color_counts["rgb"] > 0 or color_counts["cmyk"] > 0:
        return "color"
    elif color_counts["index"] > 0:
        return "indexed"
    return "unknown"


def get_dpi_from_images(images: list[dict]) -> tuple[int, int]:
    """Get DPI directly from pdfimages x-ppi/y-ppi fields."""
    if not images:
        return 0, 0
    
    x_ppis = [img.get("x_ppi", 0) for img in images if img.get("x_ppi", 0) > 0]
    y_ppis = [img.get("y_ppi", 0) for img in images if img.get("y_ppi", 0) > 0]
    
    if not x_ppis:
        return 0, 0
    
    return max(x_ppis), max(y_ppis) if y_ppis else max(x_ppis)


def analyze_pdf(pdf_path: Path) -> PDFInfo:
    """Analyze a single PDF file."""
    info = PDFInfo(path=pdf_path)
    info.file_size_kb = pdf_path.stat().st_size // 1024
    
    pdfinfo = get_pdfinfo(pdf_path)
    info.pages = int(pdfinfo.get("Pages", 0))
    
    page_size = pdfinfo.get("Page size", "")
    if page_size:
        match = re.match(r"([\d.]+)\s*x\s*([\d.]+)", page_size)
        if match:
            info.width_pt = float(match.group(1))
            info.height_pt = float(match.group(2))
    
    images = get_image_info(pdf_path)
    info.image_count = len(images)
    info.color_mode = detect_color_mode(images)
    info.dpi_x, info.dpi_y = get_dpi_from_images(images)
    
    info.has_ocr, info.ocr_langs = check_ocr_text(pdf_path)
    info.is_pdfa, info.pdfa_version = check_pdfa_status(pdf_path)
    
    return info


def format_size(kb: int) -> str:
    """Format file size."""
    if kb < 1024:
        return f"{kb} KB"
    return f"{kb / 1024:.1f} MB"


def analyze_folder(folder: Path) -> list[PDFInfo]:
    """Analyze all PDFs in a folder."""
    pdfs = sorted(folder.glob("*.pdf"))
    results = []
    
    for i, pdf in enumerate(pdfs, 1):
        print(f"[{i}/{len(pdfs)}] Analyzing: {pdf.name[:50]}...", file=sys.stderr)
        try:
            info = analyze_pdf(pdf)
            results.append(info)
        except Exception as e:
            print(f"  Error: {e}", file=sys.stderr)
    
    return results


def print_table(results: list[PDFInfo]):
    """Print results as a formatted table."""
    print()
    print("=" * 140)
    print(f"{'Filename':<45} {'Pages':>5} {'Size':>8} {'DPI':>7} {'Color':>10} {'OCR':>4} {'PDF/A':>8} {'Images':>6}")
    print("=" * 140)
    
    for info in results:
        name = info.path.name[:44]
        dpi = f"{info.dpi_x}" if info.dpi_x > 0 else "-"
        ocr = "✓" if info.has_ocr else "✗"
        pdfa = info.pdfa_version if info.is_pdfa else "-"
        
        print(f"{name:<45} {info.pages:>5} {format_size(info.file_size_kb):>8} {dpi:>7} {info.color_mode:>10} {ocr:>4} {pdfa:>8} {info.image_count:>6}")
    
    print("=" * 140)
    
    total_size = sum(r.file_size_kb for r in results)
    total_pages = sum(r.pages for r in results)
    with_ocr = sum(1 for r in results if r.has_ocr)
    with_pdfa = sum(1 for r in results if r.is_pdfa)
    grayscale = sum(1 for r in results if r.color_mode == "grayscale")
    
    print(f"\nSummary: {len(results)} PDFs, {total_pages} pages, {format_size(total_size)} total")
    print(f"OCR: {with_ocr}/{len(results)}, PDF/A: {with_pdfa}/{len(results)}, Grayscale: {grayscale}/{len(results)}")


def export_json(results: list[PDFInfo], output_path: Path):
    """Export results to JSON."""
    data = []
    for info in results:
        data.append({
            "filename": info.path.name,
            "path": str(info.path),
            "pages": info.pages,
            "file_size_kb": info.file_size_kb,
            "width_pt": info.width_pt,
            "height_pt": info.height_pt,
            "dpi_x": info.dpi_x,
            "dpi_y": info.dpi_y,
            "color_mode": info.color_mode,
            "has_ocr": info.has_ocr,
            "is_pdfa": info.is_pdfa,
            "pdfa_version": info.pdfa_version,
            "image_count": info.image_count,
        })
    
    with open(output_path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"\nExported to: {output_path}")


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Analyze PDFs for cleanup preprocessing")
    parser.add_argument("folder", nargs="?", default="/Users/arnepluhar/Desktop/Scans 2",
                       help="Folder containing PDFs to analyze")
    parser.add_argument("--json", "-j", metavar="FILE", help="Export results to JSON file")
    
    args = parser.parse_args()
    folder = Path(args.folder)
    
    if not folder.exists():
        print(f"Error: Folder not found: {folder}", file=sys.stderr)
        sys.exit(1)
    
    results = analyze_folder(folder)
    print_table(results)
    
    if args.json:
        export_json(results, Path(args.json))
