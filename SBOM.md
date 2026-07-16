# Software Bill of Materials (SBOM)

**Project:** pdf2pdfa  
**Version:** 1.1.0  
**Date:** 2026-07-16  
**Format:** CycloneDX-inspired Markdown

## Scripts

| Script | Purpose |
|--------|---------|
| pdf2pdfa.py | MRC compression + PDF/A-2b conversion for scanned documents |
| analyze_pdfs.py | Analyze PDFs: pages, DPI, color mode, OCR status, PDF/A version |
| cleanup_pdfs.py | Paperless-ngx inspired cleanup: deskew, background removal, re-OCR |

## Python Dependencies (Required)

| Component | Version | License | Purpose | Homepage |
|-----------|---------|---------|---------|----------|
| pikepdf | 10.10.0 | MPL-2.0 | PDF assembly, metadata | https://github.com/pikepdf/pikepdf |
| Pillow | 12.3.0 | MIT-CMU | Image processing | https://python-pillow.github.io |
| NumPy | 2.5.1 | BSD-3-Clause | Array operations, Sauvola | https://numpy.org |

## Python Dependencies (Optional)

| Component | Version | License | Purpose | Homepage |
|-----------|---------|---------|---------|----------|
| scikit-image | 0.26.0 | BSD-3-Clause | Zhang-Suen thinning (--thinning) | https://scikit-image.org |

## System Dependencies (Required)

| Component | Version | License | Purpose | Used By |
|-----------|---------|---------|---------|---------|
| ocrmypdf | 17.8.0 | MPL-2.0 | OCR + PDF/A metadata | pdf2pdfa.py, cleanup_pdfs.py |
| jbig2enc | 0.32 | Apache-2.0 | JBIG2 text mask compression | pdf2pdfa.py |
| poppler | 26.07.0 | GPL-2.0 | PDF rendering (pdftoppm, pdfinfo, pdfimages, pdftotext) | all scripts |
| ImageMagick | 6.9.13 | Apache-2.0 | Image format conversion | pdf2pdfa.py, cleanup_pdfs.py |
| unpaper | 7.0.0 | GPL-2.0 | Deskew, background cleanup | cleanup_pdfs.py |
| Tesseract | 5.5.2 | Apache-2.0 | OCR engine (via ocrmypdf) | pdf2pdfa.py, cleanup_pdfs.py |
| Ghostscript | 10.6.0 | AGPL-3.0 | PDF processing (via ocrmypdf) | pdf2pdfa.py, cleanup_pdfs.py |

## Transitive Dependencies

### pikepdf transitive
- qpdf (C++ library, Apache-2.0)
- lxml (BSD-3-Clause)

### Pillow transitive
- libjpeg-turbo (IJG/BSD)
- zlib (zlib License)
- libpng (PNG Reference Library License)

### NumPy transitive
- OpenBLAS (BSD-3-Clause, optional)

### scikit-image transitive
- scipy (BSD-3-Clause)
- imageio (BSD-2-Clause)
- networkx (BSD-3-Clause)

## License Summary

| License | Components |
|---------|------------|
| MIT / MIT-CMU | Pillow, pdf2pdfa |
| BSD-3-Clause | NumPy, scikit-image, scipy |
| MPL-2.0 | pikepdf, ocrmypdf |
| Apache-2.0 | jbig2enc, ImageMagick, Tesseract |
| GPL-2.0 | poppler |
| AGPL-3.0 | Ghostscript |

**Note:** Ghostscript's AGPL-3.0 license applies to its use as a subprocess. This project does not link against Ghostscript code directly.

## Verification

Generate current versions:
```bash
pip show pikepdf pillow numpy scikit-image | grep -E "^(Name|Version):"
ocrmypdf --version
jbig2 -V
pdftoppm -v
```
