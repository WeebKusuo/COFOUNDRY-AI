"""Port of packages/shared/test/shared.test.ts."""

from __future__ import annotations

import pytest

from cofoundry_api.shared import (
    ERROR_CODES,
    ERROR_STATUS,
    INDUSTRY_LABELS,
    INDUSTRY_TAGS,
    MISSION_LABELS,
    MISSION_TAGS,
    SKILL_IDS,
    SKILL_LABELS,
    check_https_url,
    discovery_gaps,
    is_api_error_body,
    normalize_email,
    normalize_text,
    resolve_skill_id,
)


class TestConstants:
    def test_has_exactly_the_twelve_canonical_skill_ids_from_section_03(self) -> None:
        assert len(SKILL_IDS) == 12
        assert len(set(SKILL_IDS)) == 12

    def test_maps_every_stable_error_code_to_an_http_status_from_section_17(self) -> None:
        for code in ERROR_CODES:
            assert ERROR_STATUS[code] >= 400
        assert ERROR_STATUS["VALIDATION_FAILED"] == 422
        assert ERROR_STATUS["CSRF_INVALID"] == 403
        assert ERROR_STATUS["BODY_TOO_LARGE"] == 413


class TestNormalizeText:
    def test_trims_and_applies_nfkc(self) -> None:
        assert normalize_text("  ＡＢＣ ") == "ABC"
        assert normalize_text("ﬁle") == "file"


class TestResolveSkillId:
    def test_accepts_canonical_ids_and_the_fixed_aliases_case_insensitively(self) -> None:
        assert resolve_skill_id("MongoDB") == "mongodb"
        assert resolve_skill_id("Node.js") == "nodejs"
        assert resolve_skill_id(" REST API ") == "rest-api"
        assert resolve_skill_id("auth") == "authentication"

    def test_rejects_free_text_instead_of_guessing(self) -> None:
        assert resolve_skill_id("nodejs developer") is None
        assert resolve_skill_id("python") is None
        assert resolve_skill_id("postgres") is None


class TestCheckHttpsUrl:
    def test_accepts_a_plain_https_url(self) -> None:
        assert check_https_url("https://github.com/example/repo") == {
            "ok": True,
            "url": "https://github.com/example/repo",
        }

    @pytest.mark.parametrize(
        ("value", "reason"),
        [
            ("http://example.com", "not_https"),
            ("https://user:pw@example.com", "credentials"),
            ("https://example.com/a#frag", "fragment"),
            ("https://example.com:8443/", "port"),
            ("https://localhost/", "local_host"),
            ("https://printer.local/", "local_host"),
            ("https://intranet/", "local_host"),
            ("https://127.0.0.1/", "ip_literal"),
            ("https://[::1]/", "ip_literal"),
            ("https://2130706433/", "ip_literal"),
            ("https://0x7f.1/", "ip_literal"),
            ("javascript:alert(1)", "not_https"),
            ("not a url", "invalid"),
        ],
    )
    def test_rejects(self, value: str, reason: str) -> None:
        assert check_https_url(value) == {"ok": False, "reason": reason}

    def test_rejects_urls_longer_than_2048_characters(self) -> None:
        assert check_https_url(f"https://example.com/{'a' * 2048}") == {
            "ok": False,
            "reason": "too_long",
        }


class TestIsApiErrorBody:
    def test_recognises_the_standard_error_envelope_only(self) -> None:
        assert is_api_error_body({"error": {"code": "NOT_FOUND", "message": "x"}, "requestId": "r"})
        assert not is_api_error_body({"error": {"code": "MADE_UP", "message": "x"}})
        assert not is_api_error_body(None)


class TestNormalizeEmail:
    def test_trims_lowercases_and_applies_nfkc_so_one_account_has_one_key(self) -> None:
        assert normalize_email("  Founder@Demo.CoFoundry.TEST ") == "founder@demo.cofoundry.test"
        assert normalize_email("ｆounder@x.test") == "founder@x.test"


class TestProfileContract:
    complete = {
        "skills": [{"skillId": "nodejs", "level": 3}],
        "industryTags": ["fintech"],
        "missionTags": ["reliability"],
        "availableHoursPerWeek": 8,
        "commitmentMonths": 3,
        "opportunityTypes": ["contributor"],
        "discoveryConsent": True,
    }

    def test_is_discovery_ready_only_with_every_non_project_field_and_consent(self) -> None:
        assert discovery_gaps(self.complete) == []
        assert discovery_gaps({**self.complete, "skills": [], "discoveryConsent": False}) == [
            "skills",
            "discoveryConsent",
        ]
        assert discovery_gaps(
            {**self.complete, "availableHoursPerWeek": None, "opportunityTypes": []}
        ) == ["availableHoursPerWeek", "opportunityTypes"]

    def test_labels_every_canonical_tag(self) -> None:
        assert sorted(SKILL_LABELS) == sorted(SKILL_IDS)
        assert sorted(INDUSTRY_LABELS) == sorted(INDUSTRY_TAGS)
        assert sorted(MISSION_LABELS) == sorted(MISSION_TAGS)
