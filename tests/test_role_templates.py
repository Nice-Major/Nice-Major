"""
Comprehensive Unit & Integration Tests for Wave 2 Role Base Templates,
Document Quality Upgrades, Fixture Isolation, and Pre-Built Portfolio CVs.
Target Modules:
  - data/templates/roles/manifest.json + 9 role templates
  - tailoring/role_templates.py
  - tailoring/cv_tailor.py
  - tailoring/letter_tailor.py
  - tailoring/pdf_renderer.py
  - tailoring/rebuilder.py
  - scripts/build_portfolio_cvs.py
  - assets/cv/* (12 pre-built PDF/DOCX artifacts)
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from ingestion.models import CandidateInfo, CandidateProfile
from ingestion.parser import load_profile
from scheduler.control_loop import run_ci_guard
from scripts.build_portfolio_cvs import PORTFOLIO_CV_SPECS
from tailoring.cv_tailor import generate_cv
from tailoring.letter_tailor import generate_cover_letter
from tailoring.llm_tailor import verify_grounded_text
from tailoring.pdf_renderer import (
    render_markdown_to_docx_bytes,
    render_text_to_pdf_bytes,
)
from tailoring.rebuilder import get_pdf_page_count, markdown_to_cv_html
from tailoring.role_templates import (
    DEFAULT_TEMPLATES_DIR,
    build_pruned_competencies,
    list_role_templates,
    load_manifest,
    render_blueprint_paragraphs,
    resolve_role_template,
    should_apply_role_template,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_TEMPLATE_IDS = {
    "master_cv",
    "devops_core",
    "devsecops",
    "platform_sre",
    "cloud_architect",
    "ai_cloud_architect",
    "cloud_infra_linux",
    "l3_cloud_support",
    "ai_fellow",
}
PURSUING_ONLY_TERMS = (
    "wireshark",
    "tcpdump",
    "netflow",
    "mitre att&ck",
    "nist sp 800-61",
    "siem",
    "ids/ips",
    "cyber kill chain",
    "soc alert triage",
)


@pytest.fixture(scope="module")
def john_profile() -> CandidateProfile:
    return load_profile(PROJECT_ROOT / "data" / "profile-data.json")


@pytest.fixture
def taylor_profile() -> CandidateProfile:
    return CandidateProfile(
        candidate=CandidateInfo(
            full_name="Taylor Example",
            first_name="Taylor",
            last_name="Example",
            email="taylor@example.org",
            phone="",
            location="Remote",
            commitment="Systems Engineer",
        )
    )


class TestRoleTemplatesCatalog:
    def test_manifest_lists_all_9_templates_and_maps_all_profile_target_titles(self, john_profile):
        manifest = load_manifest(DEFAULT_TEMPLATES_DIR)
        assert manifest.get("schema_version") == 1
        assert set((manifest.get("templates") or {}).keys()) == EXPECTED_TEMPLATE_IDS

        # Every commercial targetTitle in profile-data.json resolves cleanly
        for _cat_key, role_cat in john_profile.role_categories.items():
            for title in role_cat.target_titles:
                tpl = resolve_role_template(title)
                assert tpl is not None, f"targetTitle '{title}' failed to resolve"
                assert tpl["template_id"] in EXPECTED_TEMPLATE_IDS

        # Fellowship titles resolve to ai_fellow
        for fellowship_title in (
            "AI Fellow",
            "Mozilla Foundation Fellow",
            "OpenAI Foundation Fellow",
            "Public-Interest Technology Fellow",
        ):
            tpl = resolve_role_template(fellowship_title)
            assert tpl is not None
            assert tpl["template_id"] == "ai_fellow"

        # Master CV resolves to master_cv
        assert resolve_role_template("Master CV")["template_id"] == "master_cv"
        assert resolve_role_template("", template_id="master_cv")["template_id"] == "master_cv"

    def test_specific_role_mappings(self):
        cases = {
            "DevOps Engineer": "devops_core",
            "Azure/AWS DevOps Engineer": "devops_core",
            "DevSecOps Engineer": "devsecops",
            "Dev(Sec)Ops Engineer": "devsecops",
            "Platform Engineer": "platform_sre",
            "Site Reliability Engineer (SRE)": "platform_sre",
            "Cloud Solutions Architect": "cloud_architect",
            "Cloud Engineer": "cloud_architect",
            "AI Cloud Architect": "ai_cloud_architect",
            "MLOps Engineer": "ai_cloud_architect",
            "Cloud Infrastructure Engineer": "cloud_infra_linux",
            "Linux Systems Engineer": "cloud_infra_linux",
            "System Administrator": "cloud_infra_linux",
            "Technical Support Engineer (L3)": "l3_cloud_support",
            "Cloud Support Engineer": "l3_cloud_support",
            "IT Specialist / Administrator": "l3_cloud_support",
            "AI Fellow": "ai_fellow",
        }
        for title, expected_id in cases.items():
            tpl = resolve_role_template(title)
            assert tpl is not None
            assert tpl["template_id"] == expected_id, f"Expected '{title}' -> '{expected_id}', got '{tpl['template_id']}'"

    def test_all_9_templates_pass_fact_judge_v2_and_hygiene_rules(self, john_profile):
        templates = list_role_templates(DEFAULT_TEMPLATES_DIR)
        assert set(templates.keys()) == EXPECTED_TEMPLATE_IDS

        for tid, tpl in templates.items():
            for field in (
                "template_id",
                "display_name",
                "headline",
                "summary",
                "skill_category_order",
                "pruned_skills",
                "ats_keyword_bank",
                "certification_priority",
                "cover_letter_blueprint",
            ):
                assert tpl.get(field), f"Template '{tid}' missing '{field}'"

            raw_file_text = (DEFAULT_TEMPLATES_DIR / f"{tid}.json").read_text(encoding="utf-8")
            assert "credly.com" not in raw_file_text.lower()
            assert "youracclaim.com" not in raw_file_text.lower()
            assert "{{" not in raw_file_text and "}}" not in raw_file_text
            assert "(mailto:" not in raw_file_text.lower()

            # Summary grounded in SSOT via Fact Judge v2
            ok_sum, errs_sum = verify_grounded_text(tpl["summary"], john_profile)
            assert ok_sum, f"Template '{tid}' summary failed Fact Judge v2: {errs_sum}"

            # Pruned skills grounded + zero pursuingSkills
            pruned_text = " ".join(
                item for items in tpl["pruned_skills"].values() for item in items
            )
            ok_ps, errs_ps = verify_grounded_text(pruned_text, john_profile)
            assert ok_ps, f"Template '{tid}' pruned_skills failed Fact Judge v2: {errs_ps}"
            for forbidden in PURSUING_ONLY_TERMS:
                assert forbidden not in pruned_text.lower(), (
                    f"Pursuing-only skill '{forbidden}' leaked into {tid}.pruned_skills"
                )

            # Commercial/master templates keep pruned_skills base concise (~80-120 words)
            if tid != "ai_fellow":
                word_count = len(pruned_text.split())
                assert 75 <= word_count <= 125, (
                    f"Template '{tid}' pruned_skills word count {word_count} outside 75..125 target"
                )

            # Blueprint paragraphs grounded via Fact Judge v2
            paras = render_blueprint_paragraphs(
                tpl,
                company_name="Acme Cloud",
                target_role=tpl["display_name"],
            )
            assert len(paras) == 4, f"Template '{tid}' expected 4 blueprint paragraphs, got {len(paras)}"
            ok_bp, errs_bp = verify_grounded_text("\n\n".join(paras), john_profile)
            assert ok_bp, f"Template '{tid}' blueprint failed Fact Judge v2: {errs_bp}"

    def test_pruned_competencies_pull_verified_jd_skills_under_word_cap(self, john_profile):
        tpl = resolve_role_template("DevOps Engineer")
        assert tpl is not None
        jd = (
            "Seeking DevOps Engineer experienced with AWS Systems Manager, Azure Functions, "
            "Azure Container Apps, Podman, Terraform, and Kubernetes."
        )
        rows = build_pruned_competencies(john_profile, tpl, job_text=jd, max_extra_jd_skills=4, max_words=135)
        total_words = sum(len(item.split()) for _, items in rows for item in items)
        assert total_words <= 135, f"Pruned competencies exceeded 135-word cap: {total_words}"


class TestRoleTemplateFixtureIsolation:
    def test_should_apply_role_template_isolates_non_john_fixtures(self, john_profile, taylor_profile):
        assert should_apply_role_template(john_profile) is True
        assert should_apply_role_template(taylor_profile) is False
        assert should_apply_role_template(taylor_profile, template_id="devops_core") is True

    def test_non_john_cv_and_cover_letter_never_inherit_john_templates(self, taylor_profile):
        jd = "Senior DevOps Engineer with Terraform, Kubernetes, AWS, and Azure OpenAI."
        cv_md = generate_cv(taylor_profile, job_text=jd, target_role="DevOps Engineer", output_format="md")
        letter_md = generate_cover_letter(
            taylor_profile,
            job_text=jd,
            target_role="DevOps Engineer",
            company_name="Example Corp",
            output_format="md",
        )
        for leaked in ("GVOC", "TeKnowledge", "99.9%", "University of Nigeria", "NovaPay", "Azure OpenAI"):
            assert leaked not in cv_md, f"Leaked John fact '{leaked}' into non-John CV"
            assert leaked not in letter_md, f"Leaked John fact '{leaked}' into non-John Cover Letter"


class TestDocumentQualityUpgrades:
    def test_pdf_renderer_strips_mailto_scheme_in_docx_and_fallback_pdf(self):
        md = (
            "# John Victor Aniekwe\n"
            "**Cloud Engineer**\n\n"
            "Lagos | +2348130004114 | [aniekwevictor9@gmail.com](mailto:aniekwevictor9@gmail.com) | "
            "[GitHub](https://github.com/Nice-Major)\n"
        )
        docx_bytes = render_markdown_to_docx_bytes(md)
        assert docx_bytes.startswith(b"PK")
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert "aniekwevictor9@gmail.com" in doc_xml
        assert "mailto:" not in doc_xml.lower()
        assert "(mailto:" not in doc_xml.lower()

        pdf_bytes = render_text_to_pdf_bytes(md)
        assert pdf_bytes.startswith(b"%PDF")
        assert b"mailto:" not in pdf_bytes.lower()
        assert b"aniekwevictor9@gmail.com" in pdf_bytes

    def test_cv_has_no_double_dividers_no_clunky_stitching_and_executive_css(self, john_profile):
        jd = "Senior DevSecOps Engineer with Terraform, Kubernetes, Azure Key Vault, AWS IAM, and CI/CD."
        cv_md = generate_cv(john_profile, job_text=jd, target_role="DevSecOps Engineer", output_format="md")
        cv_html = generate_cv(john_profile, job_text=jd, target_role="DevSecOps Engineer", output_format="html")

        # Zero double --- dividers
        assert not re.search(r"---\s*\n\s*---", cv_md), "Consecutive --- dividers found in CV Markdown"
        # Zero clunky deterministic tack-on clause
        assert "directly aligned with this role across" not in cv_md.lower()
        assert "directly aligned with this role across" not in cv_html.lower()
        # Verified projects included
        assert "NovaPay" in cv_md and "sre-assessment" in cv_md
        assert "NovaPay" in cv_html and "sre-assessment" in cv_html
        # Clean typographic dashes preserved
        assert "–" in cv_md or "—" in cv_md
        # Executive 9.8pt / 1.42 A4 CSS with ligatures disabled
        assert "9.8pt" in cv_html
        assert "1.42" in cv_html
        assert "font-variant-ligatures: none" in cv_html
        assert "size: A4" in cv_html

    def test_rebuilder_strips_stray_italics_asterisks_and_uses_executive_css(self, john_profile):
        cv_md = generate_cv(john_profile, target_role="Cloud Solutions Architect", output_format="md")
        rebuilt_html = markdown_to_cv_html(cv_md, doc_title="Architect CV")
        assert "9.8pt" in rebuilt_html
        assert "1.42" in rebuilt_html
        assert "font-variant-ligatures: none" in rebuilt_html
        # No stray *asterisks* inside rendered experience dates
        assert '<span class="exp-dates">*' not in rebuilt_html
        assert "*</span>" not in rebuilt_html

    def test_cover_letter_uses_clean_blueprint_and_passes_context_to_llm(self, john_profile):
        jd = "Senior Cloud Solutions Architect owning AWS, Azure, Kubernetes, Terraform, and FinOps."
        letter_md = generate_cover_letter(
            john_profile,
            job_text=jd,
            target_role="Cloud Solutions Architect",
            company_name="Nimbus Global",
            output_format="md",
            use_llm=False,
        )
        assert "Nimbus Global" in letter_md
        assert "directly addressed challenges closely aligned with" not in letter_md.lower()
        assert "99.9%" in letter_md and "99%" in letter_md and ">60%" in letter_md and "15 minutes" in letter_md

        # Verify template summary & blueprint context are passed to LLM when use_llm=True
        captured_cv_jd: list[str] = []
        captured_cl_jd: list[str] = []

        def fake_cv_llm(profile, job_text="", target_role="", **kwargs):
            captured_cv_jd.append(job_text)
            return "Cloud Solutions Architect with 5+ years delivering AWS, Azure, Kubernetes, and 99.9% uptime."

        def fake_cl_llm(profile, job_text="", target_role="", company_name="", tone="professional", **kwargs):
            captured_cl_jd.append(job_text)
            return [
                f"I am applying for {target_role} at {company_name}.",
                "At TeKnowledge I sustained 99.9% uptime and 99% L3 first-day resolution.",
                "At GVOC I delivered >60% AI prediction success rate with Azure OpenAI on AKS.",
                "I look forward to contributing under 15 minutes IaC discipline.",
            ]

        with patch("tailoring.llm_tailor.draft_llm_cv_summary", side_effect=fake_cv_llm):
            cv_llm = generate_cv(
                john_profile,
                job_text=jd,
                target_role="Cloud Solutions Architect",
                output_format="md",
                use_llm=True,
            )
        assert captured_cv_jd and "ROLE_TEMPLATE_BASELINE_SUMMARY" in captured_cv_jd[0]
        assert "99.9% uptime" in cv_llm

        with patch("tailoring.llm_tailor.draft_llm_cover_letter_paragraphs", side_effect=fake_cl_llm):
            cl_llm = generate_cover_letter(
                john_profile,
                job_text=jd,
                target_role="Cloud Solutions Architect",
                company_name="Nimbus Global",
                output_format="md",
                use_llm=True,
            )
        assert captured_cl_jd and "ROLE_TEMPLATE_BLUEPRINT" in captured_cl_jd[0]
        assert "Nimbus Global" in cl_llm


class TestPortfolioCvAssets:
    def test_all_12_prebuilt_assets_exist_and_meet_strict_hygiene_and_page_limits(self):
        assets_dir = PROJECT_ROOT / "assets" / "cv"
        assert assets_dir.is_dir(), "assets/cv/ directory does not exist"

        expected_stems = [spec["stem"] for spec in PORTFOLIO_CV_SPECS]
        assert len(expected_stems) == 6

        for stem in expected_stems:
            pdf_path = assets_dir / f"{stem}.pdf"
            docx_path = assets_dir / f"{stem}.docx"
            assert pdf_path.is_file(), f"Missing pre-built PDF: {pdf_path}"
            assert docx_path.is_file(), f"Missing pre-built DOCX: {docx_path}"

            # PDF checks: valid %PDF header, substantial size, <= 2 pages
            pdf_bytes = pdf_path.read_bytes()
            assert pdf_bytes.startswith(b"%PDF"), f"{pdf_path.name} missing %PDF header"
            assert len(pdf_bytes) > 5_000, f"{pdf_path.name} unexpectedly tiny ({len(pdf_bytes)} bytes)"
            pages = get_pdf_page_count(pdf_path)
            assert 1 <= pages <= 2, f"{pdf_path.name} has {pages} pages (max allowed: 2)"

            # DOCX checks: valid PK ZIP, clean word/document.xml, zero mailto/Credly/ligatures
            docx_bytes = docx_path.read_bytes()
            assert docx_bytes.startswith(b"PK"), f"{docx_path.name} missing PK header"
            with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
                assert "word/document.xml" in zf.namelist()
                xml_text = zf.read("word/document.xml").decode("utf-8", errors="replace")
            assert "John Victor Aniekwe" in xml_text
            assert "+2348130004114" in xml_text
            assert "aniekwevictor9@gmail.com" in xml_text
            assert "mailto:" not in xml_text.lower(), f"Raw mailto: leak in {docx_path.name}"
            assert "credly.com" not in xml_text.lower(), f"Credly link in {docx_path.name}"
            assert not re.search(r"[\u01af\u01b0\ufb00-\ufb06]", xml_text), f"Ligature glitch in {docx_path.name}"

    def test_ci_guard_passes_with_templates_and_assets(self):
        guard = run_ci_guard(PROJECT_ROOT)
        assert guard["passed"] is True, f"CI guard failed: {guard['failures']}"
