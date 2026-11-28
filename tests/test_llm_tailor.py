"""
Hermetic tests for Validation-First LLM Tailoring, Anti-Hallucination Fact Judge,
JD-ranked deterministic CV/Cover Letter upgrades, and Markdown->HTML PDF rendering.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from ingestion.parser import load_profile
from tailoring.cv_tailor import generate_cv
from tailoring.letter_tailor import generate_cover_letter
from tailoring.llm_tailor import (
    ROBOTIC_PHRASES,
    draft_llm_cover_letter_paragraphs,
    draft_llm_cv_summary,
    resolve_llm_endpoint,
    verify_grounded_text,
)
from tailoring.rebuilder import markdown_to_cover_letter_html, markdown_to_cv_html


@pytest.fixture(scope="module")
def candidate_profile():
    return load_profile(Path("data/profile-data.json"))


class TestFactJudge:
    def test_accepts_verified_ssot_metrics_and_jd_numbers(self, candidate_profile):
        text = (
            "At SFS Capital, I maintained 99.9% uptime across hybrid AWS and Azure infrastructure, "
            "cut manual deployment effort by >60% with Terraform and Ansible, and kept incident recovery "
            "under 15 minutes. I am excited to bring this discipline to your 12 months cloud program."
        )
        ok, errors = verify_grounded_text(
            text,
            candidate_profile,
            job_text="We are hiring for a 12 months cloud infrastructure modernization program.",
        )
        assert ok is True, f"Unexpected errors: {errors}"
        assert errors == []

    def test_rejects_hallucinated_percentage_and_years(self, candidate_profile):
        text = (
            "With 14 years of experience, I boosted revenue by 420% and achieved 87.5% latency savings."
        )
        ok, errors = verify_grounded_text(text, candidate_profile, job_text="Cloud Engineer role")
        assert ok is False
        joined = " ".join(errors)
        assert "14 years" in joined
        assert "420%" in joined
        assert "87.5%" in joined

    def test_rejects_buzzwords_credly_and_robotic_phrases(self, candidate_profile):
        text = (
            "My profile lists AWS skills. I am a rockstar ninja engineer; "
            "verify my badges at https://credly.com/users/fake."
        )
        ok, errors = verify_grounded_text(text, candidate_profile)
        assert ok is False
        joined = " ".join(errors).lower()
        assert "credly" in joined
        assert "rockstar" in joined
        assert "my profile lists" in joined


class TestLLMAgentChain:
    def test_self_healing_retry_fixes_fact_violation(self, candidate_profile):
        calls = []

        def fake_caller(endpoint, messages, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return json.dumps({
                    "paragraphs": [
                        "With 15 years of cloud leadership, I grew throughput by 500%.",
                        "I built AWS and Azure Terraform pipelines.",
                        "I look forward to contributing to Acme Cloud.",
                    ]
                })
            return json.dumps({
                "paragraphs": [
                    "I am applying for the Senior Cloud Engineer role at Acme Cloud, bringing hands-on AWS, Azure, and Terraform production engineering experience.",
                    "At SFS Capital, I maintained 99.9% uptime across hybrid cloud infrastructure and reduced manual provisioning effort by >60% through Infrastructure as Code.",
                    "I would welcome the opportunity to discuss how this reliability focus can support Acme Cloud.",
                ]
            })

        result = draft_llm_cover_letter_paragraphs(
            candidate_profile,
            job_text="Senior Cloud Engineer with AWS, Azure, Terraform, Kubernetes.",
            target_role="Senior Cloud Engineer",
            company_name="Acme Cloud",
            caller=fake_caller,
        )
        assert result is not None
        assert len(calls) == 2
        assert len(result) == 3
        assert "99.9%" in " ".join(result)
        assert "500%" not in " ".join(result)

    def test_returns_none_when_violations_persist(self, candidate_profile):
        def always_hallucinating(endpoint, messages, **kwargs):
            return json.dumps({
                "paragraphs": [
                    "I have 20 years of experience and cut cloud spend by 93%.",
                    "I am a rockstar guru.",
                ]
            })

        result = draft_llm_cover_letter_paragraphs(
            candidate_profile,
            job_text="Platform Engineer with Kubernetes and Terraform.",
            target_role="Platform Engineer",
            company_name="Beta Corp",
            caller=always_hallucinating,
        )
        assert result is None

    def test_cv_summary_rejects_hallucination_and_accepts_grounded(self, candidate_profile):
        def grounded_caller(endpoint, messages, **kwargs):
            return (
                "Cloud and Platform Engineer with production experience across AWS, Azure, Terraform, "
                "and Kubernetes. Delivered 99.9% uptime and reduced manual provisioning by >60% while "
                "strengthening security operations and automated incident response."
            )

        summary = draft_llm_cv_summary(
            candidate_profile,
            job_text="Platform Engineer: AWS, Azure, Terraform, Kubernetes.",
            target_role="Platform Engineer",
            caller=grounded_caller,
        )
        assert summary is not None
        assert "99.9%" in summary

    def test_resolve_endpoint_respects_disable_flag_and_priority(self):
        with patch("tailoring.llm_tailor.load_dotenv_file", return_value={}):
            with patch.dict(os.environ, {"TAILOR_LLM_ENABLED": "false", "GITHUB_TOKEN": "tok"}, clear=True):
                assert resolve_llm_endpoint() is None

            with patch.dict(os.environ, {"GITHUB_TOKEN": "gh-tok", "GEMINI_API_KEY": "gem-tok"}, clear=True):
                ep = resolve_llm_endpoint()
                assert ep is not None
                assert ep["provider"] == "github_models"
                assert "models.github.ai" in ep["url"]

            with patch.dict(os.environ, {"GEMINI_API_KEY": "gem-tok"}, clear=True):
                ep = resolve_llm_endpoint()
                assert ep is not None
                assert ep["provider"] == "gemini"


class TestUpgradedDeterministicTailoringAndRebuilder:
    def test_cover_letter_has_no_robotic_phrases_and_renders_header_cleanly(self, candidate_profile):
        jd = (
            "Senior Site Reliability Engineer (Remote EMEA). "
            "Own Kubernetes clusters, Terraform IaC, AWS/Azure reliability, Prometheus observability, "
            "and fast incident response."
        )
        md = generate_cover_letter(
            candidate_profile,
            job_text=jd,
            target_role="Senior Site Reliability Engineer",
            company_name="Nimbus Cloud",
            output_format="md",
            use_llm=False,
        )
        lower = md.lower()
        for phrase in ROBOTIC_PHRASES:
            assert phrase not in lower, f"Robotic phrase '{phrase}' leaked into cover letter"
        assert "Nimbus Cloud" in md

        html_out = markdown_to_cover_letter_html(md, doc_title="Nimbus Cover Letter")
        assert "<header>" in html_out
        assert "<p>---</p>" not in html_out
        assert html_out.index("<header>") < html_out.index("Dear Hiring Team")

    def test_cv_markdown_renders_header_before_sections_without_stray_hr(self, candidate_profile):
        jd = (
            "Security Operations & Cloud Engineer (Remote Global). "
            "Manage Microsoft Sentinel SIEM, SOC triage, MITRE ATT&CK threat detection, "
            "and AWS/Azure security posture."
        )
        md = generate_cv(
            candidate_profile,
            job_text=jd,
            target_role="Security Operations Engineer",
            output_format="md",
            use_llm=False,
        )
        html_out = markdown_to_cv_html(md, doc_title="Security CV")
        assert "<header>" in html_out
        assert "<section>" in html_out
        assert "<p>---</p>" not in html_out
        assert html_out.index("<header>") < html_out.index("<section>")
