"""Constants parity: ``packages/shared`` (TypeScript) == ``cofoundry_api.shared`` == the limits and
enumerations the backend enforces at runtime.

The frontend validates forms with the TS constants and the backend with its own request models;
before this test the two could drift without any test failing.

``data/ts_constants.json`` is a dump of every exported UPPER_CASE constant of
``packages/shared/src/index.ts`` (made with tsx, see ``DUMP_SCRIPT``). After changing
packages/shared, regenerate it and update the Python port::

    cd apps/api && .venv/Scripts/python -m tests.shared.test_constants_parity

``test_snapshot_is_current`` re-runs the dump whenever Node and tsx are installed (the repo's
``npm ci``), so a stale snapshot fails as well. JS Sets are dumped as ``{"$set": [...]}`` and
non-finite numbers as ``{"$number": "Infinity"}``; object keys are strings, as in JSON.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import typing
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

import cofoundry_api.shared as shared

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "data" / "ts_constants.json"
REPO = HERE.parents[3]
ENTRY = REPO / "packages" / "shared" / "src" / "index.ts"

DUMP_SCRIPT = r"""
import { pathToFileURL } from 'node:url';
const shared = await import(pathToFileURL(process.argv[2]).href);
const tagged = (_key, value) => {
  if (value instanceof Set) return { $set: Array.from(value) };
  if (value instanceof Map) return { $map: Array.from(value.entries()) };
  if (value instanceof RegExp) return { $regexp: [value.source, value.flags] };
  if (typeof value === 'number' && !Number.isFinite(value)) return { $number: String(value) };
  if (typeof value === 'function') return { $function: value.name };
  if (typeof value === 'bigint') return { $bigint: String(value) };
  if (value === undefined) return { $undefined: true };
  return value;
};
const out = {};
for (const name of Object.keys(shared).sort()) {
  if (/^[A-Z][A-Z0-9_]*$/.test(name)) out[name] = shared[name];
}
process.stdout.write(JSON.stringify(out, tagged));
"""

#: Constants whose Python value was changed on purpose ahead of packages/shared, which follows
#: in the frontend wave. Each entry is a strict xfail: once the TS side matches, the test passes
#: unexpectedly and fails until the entry is removed.
#: (Empty again: EVIDENCE_LEVEL_LABELS caught up when packages/shared/src/rubric.ts adopted the
#: renamed evidence bands of shared/rubric.py.)
PENDING_TS_UPDATE: dict[str, str] = {}


# ------------------------------------------------------------------ dump and normalisation
def _tsx() -> list[str] | None:
    node = shutil.which("node")
    bin_dir = REPO / "node_modules" / "tsx" / "dist" / "cli.mjs"
    if node is None or not bin_dir.exists() or not ENTRY.exists():
        return None
    return [node, str(bin_dir)]


def dump_ts_constants(workdir: Path) -> dict[str, Any]:
    cmd = _tsx()
    assert cmd is not None, "Node and tsx are needed (npm ci at the repository root)"
    script = workdir / "dump-constants.mts"
    script.write_text(DUMP_SCRIPT, encoding="utf-8")
    out = subprocess.run([*cmd, str(script), str(ENTRY)], cwd=REPO, capture_output=True,
                         timeout=120, check=True)
    return json.loads(out.stdout.decode("utf-8"))


def _number(value: float) -> Any:
    if math.isnan(value):
        return {"$number": "NaN"}
    if math.isinf(value):
        return {"$number": "Infinity" if value > 0 else "-Infinity"}
    return value


def wire(value: Any) -> Any:
    """A Python constant as the TS dump would show it."""
    if isinstance(value, Mapping):
        return {str(k): wire(v) for k, v in value.items()}
    if isinstance(value, (frozenset, set)):
        return {"$set": sorted((wire(v) for v in value), key=json.dumps)}
    if isinstance(value, (list, tuple)):
        return [wire(v) for v in value]
    if isinstance(value, float):
        return _number(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    raise TypeError(f"unexpected constant type {type(value).__name__}")


def ts_norm(value: Any) -> Any:
    """Sets compare without order."""
    if isinstance(value, dict):
        if set(value) == {"$set"}:
            return {"$set": sorted((ts_norm(v) for v in value["$set"]), key=json.dumps)}
        return {k: ts_norm(v) for k, v in value.items()}
    if isinstance(value, list):
        return [ts_norm(v) for v in value]
    return value


def same(a: Any, b: Any) -> bool:
    """Deep equality where ``True`` is not ``1`` (JSON keeps booleans and numbers apart)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b  # JSON has one number type: 1 == 1.0
    return type(a) is type(b) and a == b


def _snapshot() -> dict[str, Any]:
    if not SNAPSHOT.exists():
        return {}
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))["constants"]


TS = _snapshot()


# ------------------------------------------------------------------ TS <-> Python
def test_every_typescript_constant_is_ported() -> None:
    assert TS, f"missing {SNAPSHOT.name}: run `python -m tests.shared.test_constants_parity`"
    missing = sorted(n for n in TS if not hasattr(shared, n))
    assert not missing, f"not ported to cofoundry_api.shared: {missing}"


@pytest.mark.parametrize("name", [
    pytest.param(n, marks=pytest.mark.xfail(strict=True, reason=PENDING_TS_UPDATE[n]))
    if n in PENDING_TS_UPDATE else n
    for n in sorted(TS)
])
def test_constant_matches_typescript(name: str) -> None:
    if not hasattr(shared, name):
        pytest.fail(f"{name} is not ported")
    actual, expected = wire(getattr(shared, name)), ts_norm(TS[name])
    assert same(actual, expected), (
        f"{name} differs from packages/shared:\n  python: {json.dumps(actual)[:600]}\n"
        f"  ts:     {json.dumps(expected)[:600]}")


def test_snapshot_is_current(tmp_path) -> None:
    if _tsx() is None:
        pytest.skip("Node/tsx not installed: run npm ci at the repository root")
    fresh = dump_ts_constants(tmp_path)
    changed = sorted(n for n in set(fresh) | set(TS) if fresh.get(n) != TS.get(n))
    assert not changed, (
        f"packages/shared changed ({changed}): run `python -m tests.shared.test_constants_parity` "
        "in apps/api and update cofoundry_api.shared")


# ------------------------------------------------------------------ Literal aliases and labels
LITERAL_PAIRS = [
    ("USER_ROLES", "UserRole"),
    ("SELF_SERVICE_ROLES", "SelfServiceRole"),
    ("ERROR_CODES", "ErrorCode"),
    ("PAYMENT_ORDER_STATUSES", "PaymentOrderStatus"),
    ("OFFER_STATUSES", "OfferStatus"),
    ("CLIENT_ERROR_KINDS", "ClientErrorKind"),
    ("REVIEW_VERDICTS", "ReviewVerdict"),
    ("ANSWER_CONCERNS", "AnswerConcern"),
    ("REVIEW_DECISIONS", "ReviewDecision"),
]


@pytest.mark.parametrize(("constant", "alias"), LITERAL_PAIRS)
def test_literal_alias_matches_tuple(constant: str, alias: str) -> None:
    assert typing.get_args(getattr(shared, alias)) == getattr(shared, constant)


def test_label_maps_cover_their_enumerations() -> None:
    pairs = [
        (shared.PAYMENT_ORDER_STATUS_LABELS, shared.PAYMENT_ORDER_STATUSES),
        (shared.PAYMENT_PURPOSE_LABELS, typing.get_args(shared.PaymentPurpose)),
        (shared.OFFER_STATUS_LABELS, shared.OFFER_STATUSES),
        (shared.OFFER_ROUND_ACTION_LABELS, typing.get_args(shared.OfferRoundAction)),
        (shared.OFFER_CLOSED_REASON_LABELS, typing.get_args(shared.OfferClosedReason)),
        (shared.SPRINT_PAYMENT_STATUS_LABELS, typing.get_args(shared.SprintPaymentStatus)),
        (shared.SKILL_ASSESSMENT_STATUS_LABELS, typing.get_args(shared.SkillAssessmentStatus)),
        (shared.EVIDENCE_STRENGTH_LABELS, typing.get_args(shared.EvidenceStrength)),
        (shared.REVIEW_VERDICT_LABELS, shared.REVIEW_VERDICTS),
        (shared.ANSWER_CONCERN_LABELS, shared.ANSWER_CONCERNS),
        (shared.REVIEW_DECISION_LABELS, shared.REVIEW_DECISIONS),
        (shared.ERROR_STATUS, shared.ERROR_CODES),
    ]
    for labels, values in pairs:
        assert tuple(labels) == values
    assert set(shared.OFFER_NEGOTIATING) <= set(shared.OFFER_STATUSES)


# ------------------------------------------------------------------ runtime copies
def test_runtime_error_codes_are_the_shared_ones() -> None:
    """Every code the API can answer is recognised by ``is_api_error_body`` (and the web
    client's ``isApiErrorBody``), with the same HTTP status."""
    from cofoundry_api.core import errors

    assert typing.get_args(errors.ErrorCode) == shared.ERROR_CODES
    assert dict(errors.ERROR_STATUS) == dict(shared.ERROR_STATUS)
    for code in shared.ERROR_CODES:
        assert shared.is_api_error_body({"error": {"code": code, "message": "x"}})


def test_runtime_roles_are_the_shared_ones() -> None:
    from cofoundry_api.auth import models

    assert models.USER_ROLES == shared.USER_ROLES
    assert typing.get_args(models.UserRole) == shared.USER_ROLES
    assert models.SELF_SERVICE_ROLES == shared.SELF_SERVICE_ROLES


def test_runtime_offer_and_sprint_payment_statuses_are_the_shared_ones() -> None:
    from cofoundry_api.collaboration import views as sprint_views
    from cofoundry_api.offers import views as offer_views

    assert typing.get_args(offer_views.OfferStatus) == shared.OFFER_STATUSES
    assert set(typing.get_args(sprint_views.SprintPaymentStatus)) == set(
        typing.get_args(shared.SprintPaymentStatus))


def test_client_error_route_enforces_client_error_limits() -> None:
    from cofoundry_api.core import client_errors
    from cofoundry_api.core.http import JSON_BODY_LIMITS

    lim = shared.CLIENT_ERROR_LIMITS
    assert client_errors.CLIENT_ERROR_KINDS == shared.CLIENT_ERROR_KINDS
    assert typing.get_args(client_errors.ClientErrorKind) == shared.CLIENT_ERROR_KINDS
    route = f"POST {shared.CLIENT_ERRORS_PATH}"
    assert JSON_BODY_LIMITS[route] == lim["bodyMaxBytes"]
    # The route is mounted by main.py (not a MODULES router), so its body model is read directly.
    body = object.__new__(Body)
    body.root = body.node = client_errors.ClientErrorReport.model_json_schema(by_alias=True)
    assert body.field("message").bounds()[1] == lim["messageMax"]
    assert body.field("route").bounds()[1] == lim["routeMax"]
    assert body.field("stack").bounds()[1] == lim["stackMax"]
    assert body.field("buildId").bounds()[1] == lim["buildIdMax"]


class Body:
    """The JSON schema of the request body a route validates (looked up by method and path, so
    renaming a body class does not hide a drift)."""

    def __init__(self, method: str, path: str):
        import importlib

        from fastapi.routing import APIRoute

        from cofoundry_api.modules import MODULES

        for module_path in MODULES:
            router = getattr(importlib.import_module(module_path), "router", None)
            for route in getattr(router, "routes", []):
                if isinstance(route, APIRoute) and route.path == path and method in route.methods:
                    [param] = route.dependant.body_params
                    self.root = param.field_info.annotation.model_json_schema(by_alias=True)
                    self.node = self.root
                    return
        raise AssertionError(f"no route {method} {path}")

    def _resolve(self, node: dict[str, Any]) -> dict[str, Any]:
        if "anyOf" in node:  # an optional field: its non-null branch
            node = next(b for b in node["anyOf"] if b.get("type") != "null")
        if "$ref" in node:
            node = self.root["$defs"][node["$ref"].split("/")[-1]]
        return node

    def field(self, name: str) -> Body:
        out = object.__new__(Body)
        out.root, out.node = self.root, self._resolve(self.node["properties"][name])
        return out

    def items(self) -> Body:
        out = object.__new__(Body)
        out.root, out.node = self.root, self._resolve(self.node["items"])
        return out

    def bounds(self) -> tuple[Any, Any]:
        n = self.node
        if n.get("type") == "integer":
            return n.get("minimum"), n.get("maximum")
        if n.get("type") == "array":
            return n.get("minItems"), n.get("maxItems")
        return n.get("minLength"), n.get("maxLength")

    def enum(self) -> tuple[str, ...]:
        return tuple(self.node["enum"]) if "enum" in self.node else (self.node["const"],)


def test_offer_bodies_enforce_offer_limits() -> None:
    lim = shared.OFFER_LIMITS
    create = Body("POST", "/offers")
    assert create.field("title").bounds() == (lim["titleMin"], lim["titleMax"])
    assert create.field("description").bounds() == (lim["descriptionMin"], lim["descriptionMax"])
    assert create.field("deliverables").bounds()[1] == lim["deliverablesMax"]
    assert create.field("deliverables").items().bounds() == (lim["deliverableMin"],
                                                             lim["deliverableMax"])
    assert create.field("amountBerry").bounds() == (lim["amountMin"], lim["amountMax"])
    assert create.field("message").bounds()[1] == lim["messageMax"]
    respond = Body("POST", "/offers/{offer_id}/respond")
    assert respond.field("amountBerry").bounds() == (lim["amountMin"], lim["amountMax"])
    assert respond.field("message").bounds()[1] == lim["messageMax"]
    assert Body("POST", "/offers/{offer_id}/submit").field("note").bounds()[1] == lim["noteMax"]
    dispute = Body("POST", "/offers/{offer_id}/dispute")
    assert dispute.field("reason").bounds()[1] == lim["reasonMax"]


def test_report_review_bodies_enforce_review_limits() -> None:
    lim = shared.REVIEW_LIMITS
    review = Body("PUT", "/interviews/{iid}/review")
    assert review.field("areaReviews").bounds()[1] == lim["areasMax"]
    assert review.field("answerFlags").bounds()[1] == lim["flagsMax"]
    assert review.field("overallNote").bounds()[1] == lim["overallNoteMax"]
    assert review.field("decision").enum() == shared.REVIEW_DECISIONS
    area = review.field("areaReviews").items()
    assert area.field("note").bounds()[1] == lim["noteMax"]
    assert area.field("humanScore").bounds() == (lim["scoreMin"], lim["scoreMax"])
    assert area.field("verdict").enum() == shared.REVIEW_VERDICTS
    flag = review.field("answerFlags").items()
    assert flag.field("note").bounds()[1] == lim["noteMax"]
    assert flag.field("concern").enum() == shared.ANSWER_CONCERNS


def test_admin_bodies_enforce_admin_limits() -> None:
    lim = shared.ADMIN_LIMITS
    reason = Body("POST", "/admin/users/{user_id}/suspend").field("reason")
    assert reason.bounds() == (lim["reasonMin"], lim["reasonMax"])
    adjust = Body("POST", "/admin/wallet/adjustments")
    assert adjust.field("reason").bounds() == (lim["adjustmentReasonMin"],
                                               lim["adjustmentReasonMax"])
    assert adjust.field("amountBerry").bounds() == (-lim["adjustmentMax"], lim["adjustmentMax"])
    resolve = Body("POST", "/admin/offers/{offer_id}/resolve").field("resolution")
    assert resolve.bounds() == (lim["resolutionMin"], lim["resolutionMax"])
    roles = Body("PUT", "/admin/users/{user_id}/roles").field("roles")
    assert roles.bounds() == (1, len(shared.USER_ROLES))
    assert roles.items().enum() == shared.USER_ROLES


def test_payout_and_refund_bodies_enforce_payout_limits() -> None:
    lim = shared.PAYOUT_LIMITS
    account = Body("PUT", "/payouts/account")
    assert account.field("holderName").bounds() == (lim["holderNameMin"], lim["holderNameMax"])
    assert account.field("accountNumber").bounds()[1] == lim["accountNumberMax"]
    assert account.field("ifsc").bounds()[1] == lim["ifscLength"]
    assert account.field("vpa").bounds()[1] == lim["vpaMax"]
    refund = Body("POST", "/payments/orders/{order_id}/refund").field("reason")
    assert refund.bounds()[1] == lim["refundReasonMax"]


def test_mfa_bodies_enforce_mfa_limits() -> None:
    lim = shared.MFA_LIMITS
    mfa = Body("POST", "/auth/login/mfa")
    assert mfa.field("code").bounds()[0] == lim["codeLength"]
    assert mfa.field("recoveryCode").bounds() == (lim["recoveryMin"], lim["recoveryMax"])


# ------------------------------------------------------------------ regenerate
def _regenerate() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        constants = dump_ts_constants(Path(tmp))
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps({
        "_comment": "Every exported UPPER_CASE constant of packages/shared/src/index.ts, dumped "
                    "with tsx by tests/shared/test_constants_parity.py. Regenerate: cd apps/api && "
                    ".venv/Scripts/python -m tests.shared.test_constants_parity",
        "constants": constants,
    }, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.stdout.write(f"wrote {SNAPSHOT} ({len(constants)} constants)" + "\n")


if __name__ == "__main__":
    if _tsx() is None:
        sys.exit("Node and tsx are needed: run npm ci at the repository root")
    _regenerate()
