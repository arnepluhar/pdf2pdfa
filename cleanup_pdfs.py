#!/usr/bin/env python3
"""
PDF Cleanup - Paperless-ngx inspired preprocessing pipeline.
- Deskew (straighten tilted scans)
- Background removal (bleed-through, shadows)
- Grayscale conversion for B/W documents
- OCR improvement via re-OCR
- PDF/A-2b output
"""

import argparse
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed


def run_cmd(cmd: list[str], timeout: int = 300) -> tuple[str, str, int]:
    """Run command and return stdout, stderr, returncode."""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.stdout, result.stderr, result.returncode
    except subprocess.TimeoutExpired:
        return "", "timeout", -1
    except FileNotFoundError:
        return "", f"command not found: {cmd[0]}", -1


def check_dependencies():
    """Check required tools are installed."""
    required = ["unpaper", "convert", "ocrmypdf", "pdftoppm"]
    missing = []
    for tool in required:
        _, _, rc = run_cmd(["which", tool])
        if rc != 0:
            missing.append(tool)
    
    if missing:
        print(f"Missing required tools: {', '.join(missing)}", file=sys.stderr)
        print("Install with: brew install unpaper imagemagick ocrmypdf poppler", file=sys.stderr)
        sys.exit(1)


def pdf_to_images(pdf_path: Path, output_dir: Path, dpi: int = 300) -> list[Path]:
    """Convert PDF pages to images using pdftoppm."""
    prefix = output_dir / "page"
    _, stderr, rc = run_cmd([
        "pdftoppm", "-png", "-r", str(dpi), str(pdf_path), str(prefix)
    ], timeout=600)
    
    if rc != 0:
        print(f"  pdftoppm error: {stderr}", file=sys.stderr)
        return []
    
    return sorted(output_dir.glob("page-*.png"))


def run_unpaper(input_path: Path, output_path: Path, grayscale: bool = False) -> bool:
    """Run unpaper for deskew and background cleanup."""
    cmd = [
        "unpaper",
        "--dpi", "300",
        "--no-mask-scan",
        "--no-mask-center",
        "--no-border-scan",
        "--no-border-align",
        "--deskew-scan-direction", "left,right",
        "--overwrite",
    ]
    
    if grayscale:
        cmd.extend(["--type", "gray"])
    
    cmd.extend([str(input_path), str(output_path)])
    
    _, stderr, rc = run_cmd(cmd, timeout=120)
    return rc == 0


def remove_background(input_path: Path, output_path: Path, threshold: int = 95) -> bool:
    """Remove light background/bleed-through using ImageMagick."""
    cmd = [
        "convert", str(input_path),
        "-level", f"{threshold}%,100%",
        "-white-threshold", "98%",
        str(output_path)
    ]
    _, stderr, rc = run_cmd(cmd, timeout=60)
    return rc == 0


def convert_to_grayscale(input_path: Path, output_path: Path) -> bool:
    """Convert image to grayscale."""
    cmd = ["convert", str(input_path), "-colorspace", "Gray", str(output_path)]
    _, stderr, rc = run_cmd(cmd, timeout=60)
    return rc == 0


def images_to_pdf(image_paths: list[Path], output_path: Path) -> bool:
    """Combine images into PDF using ImageMagick."""
    cmd = ["convert"] + [str(p) for p in image_paths] + [str(output_path)]
    _, stderr, rc = run_cmd(cmd, timeout=300)
    return rc == 0


def run_ocrmypdf(input_path: Path, output_path: Path, language: str = "deu+eng", 
                 force_ocr: bool = False, redo_ocr: bool = True, grayscale: bool = False) -> bool:
    """Run ocrmypdf for OCR and PDF/A conversion.
    
    Modes:
    - redo_ocr=True (default): Replace OCR layer, keep original images (best for size)
      Note: --redo-ocr is NOT compatible with --deskew, --clean-final, --remove-background
    - force_ocr=True: Re-render entire PDF (slower, larger files, but allows deskew)
    - Both False + skip_text: Only convert to PDF/A if no text exists
    """
    cmd = [
        "ocrmypdf",
        "--output-type", "pdfa-2",
        "--pdfa-image-compression", "jpeg",
        "-l", language,
        "--rotate-pages",
        "--optimize", "1",
    ]
    
    if force_ocr:
        cmd.append("--force-ocr")
        cmd.append("--deskew")  # deskew only with force-ocr
    elif redo_ocr:
        cmd.append("--redo-ocr")
        # Note: --deskew NOT compatible with --redo-ocr
    else:
        cmd.append("--skip-text")
        cmd.append("--deskew")
    
    cmd.extend([str(input_path), str(output_path)])
    
    _, stderr, rc = run_cmd(cmd, timeout=600)
    if rc != 0 and "already has" not in stderr:
        print(f"  ocrmypdf warning: {stderr[:200]}", file=sys.stderr)
    return rc == 0


def cleanup_pdf(pdf_path: Path, output_dir: Path, options: dict) -> tuple[Path, bool, str]:
    """Process a single PDF through the cleanup pipeline."""
    output_path = output_dir / pdf_path.name
    
    if output_path.exists() and not options.get("overwrite"):
        return output_path, True, "skipped (exists)"
    
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        
        try:
            if options.get("full_pipeline"):
                pages = pdf_to_images(pdf_path, tmp, dpi=300)
                if not pages:
                    return output_path, False, "failed to extract pages"
                
                processed_pages = []
                for i, page in enumerate(pages):
                    out_page = tmp / f"processed-{i:04d}.png"
                    
                    if options.get("unpaper"):
                        unpaper_out = tmp / f"unpaper-{i:04d}.pnm"
                        pnm_in = tmp / f"input-{i:04d}.pnm"
                        run_cmd(["convert", str(page), str(pnm_in)])
                        
                        if run_unpaper(pnm_in, unpaper_out, options.get("grayscale")):
                            run_cmd(["convert", str(unpaper_out), str(out_page)])
                        else:
                            shutil.copy(page, out_page)
                    else:
                        shutil.copy(page, out_page)
                    
                    if options.get("remove_background"):
                        bg_out = tmp / f"nobg-{i:04d}.png"
                        if remove_background(out_page, bg_out, options.get("bg_threshold", 95)):
                            out_page = bg_out
                    
                    if options.get("grayscale"):
                        gray_out = tmp / f"gray-{i:04d}.png"
                        if convert_to_grayscale(out_page, gray_out):
                            out_page = gray_out
                    
                    processed_pages.append(out_page)
                
                intermediate_pdf = tmp / "intermediate.pdf"
                if not images_to_pdf(processed_pages, intermediate_pdf):
                    return output_path, False, "failed to create intermediate PDF"
                
                input_for_ocr = intermediate_pdf
            else:
                input_for_ocr = pdf_path
            
            if not run_ocrmypdf(input_for_ocr, output_path, 
                               language=options.get("language", "deu+eng"),
                               force_ocr=options.get("force_ocr", False),
                               redo_ocr=options.get("redo_ocr", True),
                               grayscale=options.get("grayscale", False)):
                if not output_path.exists():
                    shutil.copy(input_for_ocr, output_path)
                    return output_path, True, "ocrmypdf failed, copied original"
            
            original_size = pdf_path.stat().st_size
            new_size = output_path.stat().st_size
            reduction = (1 - new_size / original_size) * 100
            
            return output_path, True, f"OK ({reduction:+.1f}%)"
            
        except Exception as e:
            return output_path, False, str(e)


def process_folder(input_dir: Path, output_dir: Path, options: dict):
    """Process all PDFs in a folder."""
    output_dir.mkdir(parents=True, exist_ok=True)
    
    pdfs = sorted(input_dir.glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs found in {input_dir}")
        return
    
    print(f"Processing {len(pdfs)} PDFs...")
    print(f"Output: {output_dir}")
    print(f"Options: unpaper={options.get('unpaper')}, background={options.get('remove_background')}, "
          f"grayscale={options.get('grayscale')}, force_ocr={options.get('force_ocr')}")
    print("-" * 80)
    
    workers = options.get("workers", 1)
    
    if workers == 1:
        for i, pdf in enumerate(pdfs, 1):
            print(f"[{i}/{len(pdfs)}] {pdf.name[:50]}...", end=" ", flush=True)
            _, success, msg = cleanup_pdf(pdf, output_dir, options)
            status = "✓" if success else "✗"
            print(f"{status} {msg}")
    else:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(cleanup_pdf, pdf, output_dir, options): pdf for pdf in pdfs}
            
            for i, future in enumerate(as_completed(futures), 1):
                pdf = futures[future]
                try:
                    _, success, msg = future.result()
                    status = "✓" if success else "✗"
                    print(f"[{i}/{len(pdfs)}] {pdf.name[:50]}... {status} {msg}")
                except Exception as e:
                    print(f"[{i}/{len(pdfs)}] {pdf.name[:50]}... ✗ {e}")
    
    print("-" * 80)
    
    original_total = sum(p.stat().st_size for p in pdfs)
    output_pdfs = list(output_dir.glob("*.pdf"))
    new_total = sum(p.stat().st_size for p in output_pdfs) if output_pdfs else 0
    
    print(f"Total: {original_total / 1024 / 1024:.1f} MB -> {new_total / 1024 / 1024:.1f} MB "
          f"({(1 - new_total / original_total) * 100:+.1f}%)")


def main():
    parser = argparse.ArgumentParser(
        description="PDF Cleanup - Paperless-ngx inspired preprocessing pipeline"
    )
    parser.add_argument("input", help="Input PDF file or folder")
    parser.add_argument("-o", "--output", help="Output folder (default: ./cleaned)")
    parser.add_argument("--unpaper", action="store_true", 
                       help="Use unpaper for deskew/cleanup (slower but better for old scans)")
    parser.add_argument("--remove-background", action="store_true",
                       help="Remove light backgrounds and bleed-through")
    parser.add_argument("--bg-threshold", type=int, default=95,
                       help="Background removal threshold (default: 95)")
    parser.add_argument("--grayscale", action="store_true",
                       help="Convert to grayscale")
    parser.add_argument("--force-ocr", action="store_true",
                       help="Force re-OCR by re-rendering entire PDF (slower, larger files)")
    parser.add_argument("--skip-ocr", action="store_true",
                       help="Skip OCR, only convert to PDF/A-2b (fastest, may increase size)")
    parser.add_argument("-l", "--language", default="deu+eng",
                       help="OCR language(s) (default: deu+eng)")
    parser.add_argument("--full-pipeline", action="store_true",
                       help="Run full image preprocessing pipeline (extract->process->reassemble)")
    parser.add_argument("-j", "--workers", type=int, default=1,
                       help="Number of parallel workers")
    parser.add_argument("--overwrite", action="store_true",
                       help="Overwrite existing output files")
    
    args = parser.parse_args()
    
    check_dependencies()
    
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Error: Input not found: {input_path}", file=sys.stderr)
        sys.exit(1)
    
    output_dir = Path(args.output) if args.output else Path("./cleaned")
    
    options = {
        "unpaper": args.unpaper,
        "remove_background": args.remove_background,
        "bg_threshold": args.bg_threshold,
        "grayscale": args.grayscale,
        "force_ocr": args.force_ocr,
        "redo_ocr": not args.skip_ocr and not args.force_ocr,  # Default: redo-ocr mode
        "language": args.language,
        "full_pipeline": args.full_pipeline or args.unpaper or args.remove_background,
        "workers": args.workers,
        "overwrite": args.overwrite,
    }
    
    if input_path.is_file():
        output_dir.mkdir(parents=True, exist_ok=True)
        print(f"Processing: {input_path.name}")
        _, success, msg = cleanup_pdf(input_path, output_dir, options)
        status = "✓" if success else "✗"
        print(f"{status} {msg}")
    else:
        process_folder(input_path, output_dir, options)


if __name__ == "__main__":
    main()
