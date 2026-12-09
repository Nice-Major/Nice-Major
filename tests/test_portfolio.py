"""
Tests for the Executive Web Portfolio (`index.html`).

Covers:
  1. SEO, OpenGraph, Twitter Card, JSON-LD, and `font-variant-ligatures: none`.
  2. Clean desktop `h1` single-line fit and sticky above-the-fold role switcher.
  3. Primary Master CV CTA (PDF + DOCX) and all 6 Master/Role CV static links.
  4. Zero Credly/YourAcclaim tracker links and zero internal developer footer notes.
  5. Exact inline fallback JSON parity with `data/profile-data.json`.
  6. Headless Chrome/Edge DOM hydration across `file://`, HTTP, and all 6 role tabs:
     - Verified 4-card KPI proof strip
     - Featured projects (`NovaPay`, `sre-assessment`, GVOC AI Platform)
     - Zero empty experience cards across all 6 role tabs
     - Dynamic Capabilities reordering & strict separation of `pursuingSkills`
     - Status pills (`Active`, `Completed Training`, `Currently Pursuing`) & fixed `"Expired"` tense
     - Stepcon Solutions (`RC - 8284984`) B2B details
     - Dynamic Role CV download switching per tab
"""

from __future__ import annotations

import functools
import html as html_lib
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import threading
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML_PATH = REPO_ROOT / "index.html"
PROFILE_DATA_PATH = REPO_ROOT / "data" / "profile-data.json"

EXPECTED_ROLE_CVS: Dict[str, Tuple[str, str]] = {
    "all": (
        "assets/cv/John_Victor_Aniekwe_Master_CV.pdf",
        "assets/cv/John_Victor_Aniekwe_Master_CV.docx",
    ),
    "devops": (
        "assets/cv/John_Victor_Aniekwe_DevSecOps_AI_Platform_CV.pdf",
        "assets/cv/John_Victor_Aniekwe_DevSecOps_AI_Platform_CV.docx",
    ),
    "architect": (
        "assets/cv/John_Victor_Aniekwe_Cloud_Solutions_Architect_CV.pdf",
        "assets/cv/John_Victor_Aniekwe_Cloud_Solutions_Architect_CV.docx",
    ),
    "infra": (
        "assets/cv/John_Victor_Aniekwe_Cloud_Infra_Linux_CV.pdf",
        "assets/cv/John_Victor_Aniekwe_Cloud_Infra_Linux_CV.docx",
    ),
    "support": (
        "assets/cv/John_Victor_Aniekwe_L3_Cloud_Support_CV.pdf",
        "assets/cv/John_Victor_Aniekwe_L3_Cloud_Support_CV.docx",
    ),
    "fellowship": (
        "assets/cv/John_Victor_Aniekwe_AI_Fellow_CV.pdf",
        "assets/cv/John_Victor_Aniekwe_AI_Fellow_CV.docx",
    ),
}


def _find_headless_browser() -> Optional[str]:
    candidates = [
        os.environ.get("CHROME_BIN", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
        shutil.which("chrome") or "",
        shutil.which("msedge") or "",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


def _dump_dom(browser_bin: str, url: str) -> str:
    cmd = [
        browser_bin,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-extensions",
        "--virtual-time-budget=4000",
        "--dump-dom",
        url,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or "<html" not in proc.stdout.lower():
        # Fallback to legacy --headless flag if --headless=new fails
        cmd[1] = "--headless"
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=True,
        )
    return proc.stdout


class _TagCollector(HTMLParser):
    """Lightweight stdlib HTML parser extracting meta tags, anchors, scripts, and element text."""

    def __init__(self) -> None:
        super().__init__()
        self.metas: List[Dict[str, str]] = []
        self.anchors: List[Dict[str, str]] = []
        self.links: List[Dict[str, str]] = []
        self.buttons: List[Dict[str, str]] = []
        self.title: str = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if tag == "meta":
            self.metas.append(attr_map)
        elif tag == "a":
            self.anchors.append(attr_map)
        elif tag == "link":
            self.links.append(attr_map)
        elif tag == "button":
            self.buttons.append(attr_map)
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def _extract_element_inner_html(doc: str, elem_id: str) -> str:
    """Extracts inner HTML of an element by id (handles nested same-tag elements)."""
    open_re = re.compile(
        rf"<(?P<tag>[a-zA-Z0-9]+)\b[^>]*\bid=[\"']{re.escape(elem_id)}[\"'][^>]*>",
        re.IGNORECASE,
    )
    match = open_re.search(doc)
    assert match is not None, f"Element with id='{elem_id}' not found in DOM"
    tag = match.group("tag")
    start = match.end()
    token_re = re.compile(rf"<(/?){re.escape(tag)}\b[^>]*>", re.IGNORECASE)
    depth = 1
    for tok in token_re.finditer(doc, start):
        if tok.group(1) == "/":
            depth -= 1
            if depth == 0:
                return doc[start : tok.start()]
        elif not tok.group(0).endswith("/>"):
            depth += 1
    raise AssertionError(f"Unclosed <{tag} id='{elem_id}'> in DOM")


def _strip_tags(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


@pytest.fixture(scope="module")
def index_html() -> str:
    assert INDEX_HTML_PATH.is_file(), f"Missing {INDEX_HTML_PATH}"
    return INDEX_HTML_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def profile_data() -> dict:
    return json.loads(PROFILE_DATA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def parsed_html(index_html: str) -> _TagCollector:
    parser = _TagCollector()
    parser.feed(index_html)
    return parser


class TestPortfolioStaticContract:
    def test_title_seo_and_opengraph_metadata(self, parsed_html: _TagCollector, index_html: str) -> None:
        assert parsed_html.title.strip() == "John Victor Aniekwe — Cloud, DevSecOps & AI Platform Engineer"

        meta_by_name = {m.get("name", "").lower(): m.get("content", "") for m in parsed_html.metas if m.get("name")}
        meta_by_prop = {m.get("property", "").lower(): m.get("content", "") for m in parsed_html.metas if m.get("property")}

        assert "John Victor Aniekwe" in meta_by_name.get("description", "")
        assert meta_by_prop.get("og:type") == "website"
        assert "John Victor Aniekwe" in meta_by_prop.get("og:title", "")
        assert meta_by_prop.get("og:url") == "https://nice-major.github.io/Nice-Major/"
        assert len(meta_by_prop.get("og:description", "")) >= 40

        assert meta_by_name.get("twitter:card") in {"summary", "summary_large_image"}
        assert "John Victor Aniekwe" in meta_by_name.get("twitter:title", "")
        assert len(meta_by_name.get("twitter:description", "")) >= 40

        canonical_hrefs = [lk.get("href") for lk in parsed_html.links if lk.get("rel") == "canonical"]
        assert "https://nice-major.github.io/Nice-Major/" in canonical_hrefs

        # Valid JSON-LD Person block grounded in SSOT
        ld_match = re.search(
            r'<script\s+type="application/ld\+json"\s*>(.*?)</script>',
            index_html,
            re.DOTALL | re.IGNORECASE,
        )
        assert ld_match is not None
        ld_data = json.loads(ld_match.group(1))
        assert ld_data["@type"] == "Person"
        assert ld_data["name"] == "John Victor Aniekwe"
        assert ld_data["telephone"] == "+2348130004114"

    def test_typography_ligatures_h1_fit_and_sticky_role_switcher(self, index_html: str) -> None:
        assert "font-variant-ligatures: none" in index_html
        # Ensure clean desktop single-line h1 fit (no cramped 16ch cap)
        assert "max-width: 16ch" not in index_html
        assert "white-space: nowrap" in index_html
        # Sticky role switcher positioned above <main> (above the fold right beneath Hero)
        assert "position: sticky" in index_html
        role_bar_pos = index_html.find('id="role-switcher"')
        main_pos = index_html.find('<main ')
        assert 0 < role_bar_pos < main_pos, "Role switcher must appear above <main> (above the fold)"

    def test_all_six_role_tabs_present(self, parsed_html: _TagCollector) -> None:
        role_buttons = [b.get("data-role") for b in parsed_html.buttons if b.get("data-role")]
        assert role_buttons == ["all", "devops", "architect", "infra", "support", "fellowship"]

    def test_primary_and_all_six_master_role_cv_links(self, parsed_html: _TagCollector, index_html: str) -> None:
        hrefs = {a.get("href", "") for a in parsed_html.anchors}
        anchors_by_id = {a.get("id"): a for a in parsed_html.anchors if a.get("id")}

        # Primary Hero Download Resume CTA points directly to Master CV PDF & DOCX
        assert anchors_by_id["primary-cv-pdf"]["href"] == "assets/cv/John_Victor_Aniekwe_Master_CV.pdf"
        assert anchors_by_id["primary-cv-docx"]["href"] == "assets/cv/John_Victor_Aniekwe_Master_CV.docx"

        # Zero window.print() primary CTA hack
        assert "window.print()" not in index_html

        # All 12 Master + Role CV links present as real anchors
        for role_key, (pdf_path, docx_path) in EXPECTED_ROLE_CVS.items():
            assert pdf_path in hrefs, f"Missing PDF link for '{role_key}': {pdf_path}"
            assert docx_path in hrefs, f"Missing DOCX link for '{role_key}': {docx_path}"

    def test_zero_credly_links_and_zero_developer_footer_notes(self, index_html: str) -> None:
        lower = index_html.lower()
        assert "credly.com" not in lower
        assert "youracclaim.com" not in lower

        footer_match = re.search(r"<footer\b[^>]*>(.*?)</footer>", index_html, re.DOTALL | re.IGNORECASE)
        assert footer_match is not None
        footer_html = footer_match.group(1)
        footer_text = _strip_tags(footer_html)
        footer_lower = footer_text.lower()

        # Zero internal developer notes
        for forbidden_phrase in (
            "source file",
            "candidate source",
            "repository’s",
            "repository's",
            "profile-data.json",
            "tailored separately",
            "generated application documents",
        ):
            assert forbidden_phrase not in footer_lower, f"Developer note leaked into footer: '{forbidden_phrase}'"

        # Required recruiter-grade footer details
        assert "+2348130004114" in footer_text
        assert "aniekwevictor9@gmail.com" in footer_text
        assert "https://www.linkedin.com/in/victor-aniekwe" in footer_html
        assert "https://github.com/Nice-Major" in footer_html
        assert "Lagos" in footer_text and "WAT" in footer_text
        assert "Stepcon Solutions" in footer_text
        assert "RC - 8284984" in footer_text

    def test_inline_fallback_exact_parity_with_profile_data(self, index_html: str, profile_data: dict) -> None:
        fb_match = re.search(
            r'<script\s+id="profile-fallback-data"\s+type="application/json"\s*>(.*?)</script>',
            index_html,
            re.DOTALL | re.IGNORECASE,
        )
        assert fb_match is not None, "Missing inline #profile-fallback-data JSON script"
        fallback_data = json.loads(fb_match.group(1))
        assert fallback_data == profile_data, (
            "Inline fallback JSON in index.html drifted from data/profile-data.json"
        )


@pytest.fixture(scope="module")
def browser_bin() -> str:
    bin_path = _find_headless_browser()
    assert bin_path is not None
    return bin_path


@pytest.fixture(scope="module")
def local_server_url():
    class _QuietServer(socketserver.TCPServer):
        allow_reuse_address = True

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

    handler = functools.partial(_QuietHandler, directory=str(REPO_ROOT))
    httpd = _QuietServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.skipif(
    _find_headless_browser() is None,
    reason="Headless Chrome/Edge binary not available in this environment",
)
class TestPortfolioHeadlessHydration:

    def test_file_protocol_inline_fallback_hydrates_cleanly(
        self, browser_bin: str, profile_data: dict
    ) -> None:
        file_url = INDEX_HTML_PATH.resolve().as_uri()
        dom = _dump_dom(browser_bin, file_url)

        # Load status banner stays hidden (no CORS failure message)
        assert re.search(r'id="load-status"[^>]*hidden', dom) is not None

        # 1. 4-Card Verified KPI Proof Strip
        kpi_html = _extract_element_inner_html(dom, "kpi-grid")
        kpi_cards = re.findall(r'<article\s+class="kpi-card"', kpi_html)
        assert len(kpi_cards) == 4
        kpi_text = _strip_tags(kpi_html)
        assert "99.9%" in kpi_text
        assert "99%" in kpi_text
        assert ">60%" in kpi_text
        assert "<15 Min" in kpi_text and "Under 15 minutes" in kpi_text

        # 2. Featured Engineering Projects (GVOC + NovaPay + sre-assessment)
        proj_html = _extract_element_inner_html(dom, "projects-grid")
        assert "GVOC Growth Intelligence AI Platform" in proj_html
        assert "https://github.com/Nice-Major/NovaPay" in proj_html
        assert "https://github.com/Nice-Major/sre-assessment" in proj_html
        assert "AWS SAM" in proj_html and "OpenTelemetry" in proj_html

        # 3. Credentials status pills + fixed "Expired" tense + isolated pursuingSkills
        cert_html = _extract_element_inner_html(dom, "certification-list")
        assert "status-active" in cert_html and "Active" in cert_html
        assert "status-training" in cert_html and "Completed Training" in cert_html
        assert "status-pursuing" in cert_html and "Currently Pursuing" in cert_html
        # Expired cert tucked inside archive, NOT in active list
        assert "AWS Certified Cloud Practitioner" not in cert_html

        expired_html = _extract_element_inner_html(dom, "expired-certification-list")
        assert "AWS Certified Cloud Practitioner" in expired_html
        assert "Expired July 2025" in expired_html
        assert "Expires July 2025" not in expired_html

        # pursuingSkills rendered cleanly under Currently Pursuing and NEVER inside #skills-grid
        pursuing_html = _extract_element_inner_html(dom, "pursuing-skills-list")
        skills_html = _extract_element_inner_html(dom, "skills-grid").lower()
        for pskill in profile_data["pursuingSkills"]:
            assert pskill in html_lib.unescape(pursuing_html)
            assert pskill.lower() not in skills_html, f"Pursuing skill '{pskill}' leaked into verified skills grid"

        # 4. Stepcon Solutions B2B section
        stepcon = profile_data["stepconSolutions"]
        assert stepcon["cacNumber"] in dom
        assert stepcon["b2bConsultancyPitch"] in dom
        assert stepcon["synchronousHours"] in dom
        services_html = _extract_element_inner_html(dom, "services-list")
        for offering in stepcon["serviceOfferings"]:
            assert offering in html_lib.unescape(services_html)

    @pytest.mark.parametrize(
        "role_key,expected_exp_count,expected_first_skill_category",
        [
            ("all", 5, "AI-Augmented Engineering & MLOps"),
            ("devops", 3, "AI-Augmented Engineering & MLOps"),
            ("architect", 3, "Cloud Platforms (AWS & Microsoft Azure)"),
            ("infra", 5, "Linux/Windows Systems & Hybrid Networking"),
            ("support", 5, "Observability, SRE & DevSecOps Governance"),
            ("fellowship", 4, "AI-Augmented Engineering & MLOps"),
        ],
    )
    def test_role_tabs_update_hero_cv_links_skills_and_hide_empty_experience_cards(
        self,
        browser_bin: str,
        local_server_url: str,
        profile_data: dict,
        role_key: str,
        expected_exp_count: int,
        expected_first_skill_category: str,
    ) -> None:
        url = f"{local_server_url}/index.html?role={role_key}"
        dom = _dump_dom(browser_bin, url)

        # Active role tab has aria-pressed="true"
        active_tab_re = re.compile(
            rf'<button[^>]*data-role="{re.escape(role_key)}"[^>]*aria-pressed="true"',
            re.IGNORECASE,
        )
        assert active_tab_re.search(dom) is not None, f"Tab '{role_key}' was not marked aria-pressed='true'"

        # Dynamic Role CV download links switch cleanly
        expected_pdf, expected_docx = EXPECTED_ROLE_CVS[role_key]
        assert f'id="role-cv-pdf" href="{expected_pdf}"' in dom
        assert f'id="role-cv-docx" href="{expected_docx}"' in dom

        # Hero headline matches selected role
        headline_text = _strip_tags(_extract_element_inner_html(dom, "candidate-headline"))
        if role_key == "fellowship":
            assert headline_text == profile_data["fellowshipTrack"]["headline"]
            banner_text = _strip_tags(_extract_element_inner_html(dom, "role-context-banner"))
            assert "Mozilla Foundation Fellowship" in banner_text
            assert "OpenAI Foundation Fellowship" in banner_text
        elif role_key != "all":
            assert headline_text == profile_data["roleCategories"][role_key]["headline"]
        else:
            assert "Cloud, DevSecOps" in headline_text

        # Zero empty experience cards! Every rendered card MUST contain >= 1 <li> bullet
        exp_html = _extract_element_inner_html(dom, "experience-list")
        cards = re.findall(r"<article\b[^>]*class=\"experience-card[^\"]*\"[^>]*>.*?</article>", exp_html, re.DOTALL)
        assert len(cards) == expected_exp_count, (
            f"Role '{role_key}': expected {expected_exp_count} experience cards, got {len(cards)}"
        )
        for idx, card in enumerate(cards):
            bullets = re.findall(r"<li\b[^>]*>.*?</li>", card, re.DOTALL)
            assert len(bullets) >= 1, f"Role '{role_key}' rendered an empty experience card at index {idx}"

        # Capabilities reordered for role priority
        skills_html = _extract_element_inner_html(dom, "skills-grid")
        first_h3 = re.search(r"<h3[^>]*>(.*?)</h3>", skills_html, re.DOTALL)
        assert first_h3 is not None
        assert _strip_tags(first_h3.group(1)) == expected_first_skill_category
