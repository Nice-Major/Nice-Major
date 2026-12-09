"""
Portfolio Static CV Asset Builder (Master CV + 5 Portfolio Role Tracks).
Script: scripts/build_portfolio_cvs.py
Goal: G5 (Executive Portfolio + Clean Downloadable Master & Role CVs)

Deterministically generates all 6 PDF + 6 DOCX CVs under `assets/cv/` from
`data/profile-data.json` + `data/templates/roles/*.json` using Headless Chrome/Edge
for A4 PDF rendering (enforcing <= 2 pages, `%PDF` magic bytes, `PK` ZIP/OOXML
validity, zero `(mailto:` leaks, zero Credly links, and zero ligature glitches).
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ingestion.parser import load_profile
from tailoring.cv_tailor import generate_cv
from tailoring.pdf_renderer import (
    _find_browser_binary,
    render_html_to_pdf_bytes,
    render_markdown_to_docx_bytes,
)
from tailoring.rebuilder import get_pdf_page_count

DEFAULT_PROFILE_PATH = PROJECT_ROOT / "data" / "profile-data.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "assets" / "cv"

PORTFOLIO_CV_SPECS: List[Dict[str, str]] = [
    {
        "stem": "John_Victor_Aniekwe_Master_CV",
        "template_id": "master_cv",
        "target_role": "Master CV",
        "label": "Master CV (All Tracks)",
    },
    {
        "stem": "John_Victor_Aniekwe_DevSecOps_AI_Platform_CV",
        "template_id": "devsecops",
        "target_role": "DevSecOps Engineer",
        "label": "DevSecOps & AI Platform",
    },
    {
        "stem": "John_Victor_Aniekwe_Cloud_Solutions_Architect_CV",
        "template_id": "cloud_architect",
        "target_role": "Cloud Solutions Architect",
        "label": "Cloud Solutions Architect",
    },
    {
        "stem": "John_Victor_Aniekwe_Cloud_Infra_Linux_CV",
        "template_id": "cloud_infra_linux",
        "target_role": "Cloud Infrastructure Engineer",
        "label": "Cloud Infrastructure & Linux",
    },
    {
        "stem": "John_Victor_Aniekwe_L3_Cloud_Support_CV",
        "template_id": "l3_cloud_support",
        "target_role": "Technical Support Engineer (L3)",
        "label": "L3 Cloud Support",
    },
    {
        "stem": "John_Victor_Aniekwe_AI_Fellow_CV",
        "template_id": "ai_fellow",
        "target_role": "AI Fellow",
        "label": "AI Fellowship",
    },
]

_LIGATURE_RE = re.compile(r"[\u01af\u01b0\ufb00-\ufb06]")


def _validate_docx_bytes(docx_bytes: bytes) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    if not docx_bytes.startswith(b"PK"):
        return False, ["Missing PK ZIP header"]
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return False, ["Missing word/document.xml"]
            xml_text = zf.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        return False, [f"Corrupt DOCX archive: {exc}"]

    low = xml_text.lower()
    if "(mailto:" in low or "mailto:" in low:
        errors.append("Raw mailto: leak detected in DOCX")
    if "credly.com" in low or "youracclaim.com" in low:
        errors.append("Forbidden external tracker detected in DOCX")
    if _LIGATURE_RE.search(xml_text):
        errors.append("Broken ligature glyph detected in DOCX")
    return len(errors) == 0, errors


def build_all_portfolio_cvs(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    max_pages: int = 2,
    require_browser: bool = False,
) -> Dict[str, Any]:
    """Builds and validates all 6 PDF + 6 DOCX portfolio CV files."""
    profile = load_profile(profile_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    browser = _find_browser_binary()
    if require_browser and not browser:
        raise RuntimeError("Headless Chrome/Edge browser binary not found (--require-browser set).")

    results: List[Dict[str, Any]] = []
    failures: List[str] = []

    for spec in PORTFOLIO_CV_SPECS:
        stem = spec["stem"]
        template_id = spec["template_id"]
        target_role = spec["target_role"]

        html_cv = generate_cv(
            profile,
            job_text="",
            target_role=target_role,
            output_format="html",
            use_llm=False,
            template_id=template_id,
        )
        md_cv = generate_cv(
            profile,
            job_text="",
            target_role=target_role,
            output_format="md",
            use_llm=False,
            template_id=template_id,
        )

        pdf_path = out_dir / f"{stem}.pdf"
        docx_path = out_dir / f"{stem}.docx"

        pdf_bytes = render_html_to_pdf_bytes(
            html_cv,
            fallback_text=md_cv,
            output_pdf_path=pdf_path,
        )
        if not pdf_path.is_file():
            pdf_path.write_bytes(pdf_bytes)

        docx_bytes = render_markdown_to_docx_bytes(md_cv)
        docx_path.write_bytes(docx_bytes)

        pages = get_pdf_page_count(pdf_path)
        pdf_ok = pdf_bytes.startswith(b"%PDF") and pages <= max_pages
        docx_ok, docx_errors = _validate_docx_bytes(docx_bytes)

        item_errors: List[str] = []
        if not pdf_bytes.startswith(b"%PDF"):
            item_errors.append("Missing %PDF header")
        if pages > max_pages:
            item_errors.append(f"PDF page count {pages} exceeds max {max_pages}")
        if not docx_ok:
            item_errors.extend(docx_errors)
        if "---\n\n---" in md_cv:
            item_errors.append("Consecutive --- dividers in Markdown")
        if "credly.com" in md_cv.lower() or "credly.com" in html_cv.lower():
            item_errors.append("Forbidden Credly link detected")

        if item_errors:
            failures.append(f"{stem}: {'; '.join(item_errors)}")

        results.append({
            "stem": stem,
            "template_id": template_id,
            "label": spec["label"],
            "pdf_path": str(pdf_path),
            "docx_path": str(docx_path),
            "pdf_bytes": len(pdf_bytes),
            "docx_bytes": len(docx_bytes),
            "pages": pages,
            "passed": pdf_ok and docx_ok and not item_errors,
            "errors": item_errors,
        })

    return {
        "browser": browser or "fallback-pdf-1.4",
        "output_dir": str(out_dir),
        "built_count": len(results),
        "passed": len(failures) == 0,
        "failures": failures,
        "artifacts": results,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build all 6 portfolio PDF & DOCX CVs under assets/cv/.")
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE_PATH, help="Path to profile-data.json")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Output directory for CV assets")
    parser.add_argument("--max-pages", type=int, default=2, help="Maximum allowed PDF pages per CV (default: 2)")
    parser.add_argument("--require-browser", action="store_true", help="Fail if Headless Chrome/Edge is unavailable")
    args = parser.parse_args(argv)

    summary = build_all_portfolio_cvs(
        profile_path=args.profile,
        output_dir=args.output_dir,
        max_pages=args.max_pages,
        require_browser=args.require_browser,
    )

    print(f"Portfolio CV Builder | Renderer: {summary['browser']} | Output: {summary['output_dir']}")
    print("-" * 96)
    for art in summary["artifacts"]:
        status = "PASS" if art["passed"] else f"FAIL ({'; '.join(art['errors'])})"
        print(
            f"{art['stem']:52s} | tpl={art['template_id']:18s} | "
            f"PDF={art['pdf_bytes']/1024:5.1f}KB ({art['pages']}p) | "
            f"DOCX={art['docx_bytes']/1024:4.1f}KB | {status}"
        )
    print("-" * 96)
    if not summary["passed"]:
        print("BUILD FAILED:", "; ".join(summary["failures"]))
        return 1
    print(f"SUCCESS: Built {summary['built_count'] * 2} validated files ({summary['built_count']} PDF + {summary['built_count']} DOCX).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
