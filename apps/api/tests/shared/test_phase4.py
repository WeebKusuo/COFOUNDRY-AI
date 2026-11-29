"""Port of packages/shared/test/phase4.test.ts."""

from __future__ import annotations

import copy
from typing import Any

from cofoundry_api.shared import (
    brief_publish_gaps,
    compensation_draft_from_terms,
    compensation_summary,
    empty_brief_draft,
    format_inr,
    has_skill_gap,
    redact_contact_details,
    resume_interview_readiness,
    sanitize_resume_filename,
    to_compensation_terms,
)

LONG = "x" * 60


def complete(**overrides: Any) -> dict[str, Any]:
    return {
        **empty_brief_draft("PayPilot"),
        "teaser": LONG,
        "problem": LONG,
        "solution": LONG,
        "industryTags": ["fintech"],
        "missionTags": ["reliability"],
        "teamSkills": [{"skillId": "nodejs", "level": 2}],
        "requiredSkills": [{"skillId": "nodejs", "level": 4, "importance": 2, "mandatory": False}],
        "hoursRequiredPerWeek": 8,
        "commitmentMonths": 3,
        "compensation": {
            "type": "paid",
            "amountMinor": 200_000,
            "paymentDueDays": 7,
            "methodNote": "UPI",
            "benefitDescription": "",
        },
        **overrides,
    }


def fields(gaps: list[dict[str, str]]) -> list[str]:
    return [g["field"] for g in gaps]


class TestBriefPublishRules:
    def test_accepts_a_complete_brief_and_lists_every_gap_of_an_empty_one(self) -> None:
        assert brief_publish_gaps(complete()) == []
        assert fields(brief_publish_gaps(empty_brief_draft("T"))) == [
            "teaser",
            "problem",
            "solution",
            "industryTags",
            "missionTags",
            "requiredSkills",
            "hoursRequiredPerWeek",
            "commitmentMonths",
            "compensation.amountMinor",
            "compensation.paymentDueDays",
            "compensation.methodNote",
        ]

    def test_checks_length_boundaries_in_code_points(self) -> None:
        assert brief_publish_gaps(complete(teaser="é" * 50)) == []
        assert fields(brief_publish_gaps(complete(teaser="x" * 49))) == ["teaser"]
        assert fields(brief_publish_gaps(complete(teaser="x" * 501))) == ["teaser"]
        assert brief_publish_gaps(complete(problem="x" * 3000)) == []

    def test_requires_type_specific_compensation_details(self) -> None:
        credit = complete(
            compensation={
                "type": "credit_reference",
                "amountMinor": None,
                "paymentDueDays": None,
                "methodNote": "",
                "benefitDescription": "too short",
            }
        )
        assert fields(brief_publish_gaps(credit)) == ["compensation.benefitDescription"]
        unpaid = complete(
            compensation={
                "type": "unpaid",
                "amountMinor": None,
                "paymentDueDays": None,
                "methodNote": "",
                "benefitDescription": "",
            }
        )
        assert brief_publish_gaps(unpaid) == []
        assert to_compensation_terms(unpaid["compensation"]) == {"type": "unpaid"}
        assert to_compensation_terms(complete()["compensation"]) == {
            "type": "paid",
            "amountMinor": 200_000,
            "currency": "INR",
            "payer": "founder",
            "paymentDueDays": 7,
            "methodNote": "UPI",
        }
        assert to_compensation_terms(empty_brief_draft()["compensation"]) is None
        assert compensation_draft_from_terms(
            {"type": "credit_reference", "benefitDescription": "b"}
        ) == {
            "type": "credit_reference",
            "amountMinor": None,
            "paymentDueDays": None,
            "methodNote": "",
            "benefitDescription": "b",
        }

    def test_needs_a_required_skill_above_team_coverage_missing_team_skill_is_0(self) -> None:
        assert has_skill_gap(complete()) is True
        assert has_skill_gap(complete(teamSkills=[{"skillId": "nodejs", "level": 4}])) is False
        assert (
            has_skill_gap(
                complete(
                    teamSkills=[{"skillId": "nodejs", "level": 5}],
                    requiredSkills=[
                        {"skillId": "nodejs", "level": 4, "importance": 2, "mandatory": False},
                        {"skillId": "rest-api", "level": 1, "importance": 1, "mandatory": True},
                    ],
                )
            )
            is True
        )

    def test_formats_inr_minor_units(self) -> None:
        assert format_inr(200_000) == "₹2,000"
        assert format_inr(12_345_678) == "₹1,23,456.78"
        assert "No monetary payment promised" in compensation_summary({"type": "unpaid"})


class TestResumeHelpers:
    def test_redacts_emails_phone_numbers_and_links_but_keeps_ordinary_numbers(self) -> None:
        r = redact_contact_details(
            "Mail a.b+c@mail.example.co.in, call +91-98765-43210, see https://x.dev/me?a=1 and "
            "www.site.io. Led 12 people in 2021; ID 12345."
        )
        assert r["text"] == (
            "Mail [email removed], call [phone removed], see [link removed] and [link removed]. "
            "Led 12 people in 2021; ID 12345."
        )
        assert r["redactions"] == {"emails": 1, "phones": 1, "urls": 2}

    def test_redacts_links_written_without_a_scheme_but_keeps_technology_names(self) -> None:
        r = redact_contact_details(
            "See linkedin.com/in/jane-doe, github.com/janedoe and portfolio.dev/work. Built with "
            "Node.js/Express and Vue.js. Profile: github.com"
        )
        assert r["text"] == (
            "See [link removed], [link removed] and [link removed]. Built with Node.js/Express "
            "and Vue.js. Profile: [link removed]"
        )
        assert r["redactions"]["urls"] == 4

    def test_redacts_several_phone_numbers_in_a_row_and_keeps_adjacent_years(self) -> None:
        assert (
            redact_contact_details("Mobile 9876543210 9123456789")["text"]
            == "Mobile [phone removed] [phone removed]"
        )
        assert (
            redact_contact_details("Phone: +91 98765 43210 2019 - 2023")["text"]
            == "Phone: [phone removed] 2019 - 2023"
        )

    def test_sanitises_filenames_to_a_bounded_display_name_ending_in_pdf(self) -> None:
        assert sanitize_resume_filename("C:\\Users\\me\\CV final.PDF") == "CV final.pdf"
        assert sanitize_resume_filename("../../.hidden.pdf") == "hidden.pdf"
        assert sanitize_resume_filename("") == "resume.pdf"
        assert sanitize_resume_filename(None) == "resume.pdf"
        assert sanitize_resume_filename("report.docx") == "report.docx.pdf"
        assert len(sanitize_resume_filename("a" * 500)) == 120  # code points
        # Bounded by UTF-16 length (what MongoDB validates), without splitting surrogate pairs.
        emoji = sanitize_resume_filename("😀" * 100)
        assert len(emoji.encode("utf-16-le")) // 2 <= 120
        assert emoji == f"{'😀' * 58}.pdf"

    def test_reports_interview_readiness_from_metadata_and_consent(self) -> None:
        base = {
            "resume": None,
            "currentVersion": 0,
            "consent": False,
            "policyVersion": "resume-processing-v1",
        }
        assert resume_interview_readiness(base) == {"ready": False, "reason": "no_resume"}
        resume = {
            "version": 3,
            "filename": "cv.pdf",
            "sizeBytes": 10,
            "fileSha256": "f",
            "uploadedAt": "",
            "extraction": {
                "status": "succeeded",
                "extractorVersion": "x",
                "pageCount": 1,
                "pagesProcessed": 1,
                "textChars": 5,
                "truncated": False,
                "textSha256": "abc",
                "extractedAt": "",
            },
        }
        assert resume_interview_readiness({**base, "resume": resume}) == {
            "ready": False,
            "reason": "consent_missing",
        }
        assert resume_interview_readiness({**base, "resume": resume, "consent": True}) == {
            "ready": True,
            "version": 3,
            "textSha256": "abc",
        }
        no_text = copy.deepcopy(resume)
        no_text["extraction"]["status"] = "no_text"
        assert resume_interview_readiness({**base, "consent": True, "resume": no_text}) == {
            "ready": False,
            "reason": "no_text",
        }
