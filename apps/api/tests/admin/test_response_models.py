"""Response models (M1): every route of the administration, brief, profile, resume and
recommendation modules documents its success response in the OpenAPI document, and live
responses conform to the declared model with no undocumented field."""

from __future__ import annotations

from cofoundry_api.core.http import API_PREFIX
from cofoundry_api.shared import RESUME_CONTENT_TYPE
from tests.briefs.test_briefs import complete_changes
from tests.recommendations.test_recommendations import World, seed_fixture
from tests.resumes.test_resumes import fixture as resume_pdf
from tests.resumes.test_resumes import headers as resume_headers

from ._schema import api_routes, documented

OWNED_MODULES = {
    "cofoundry_api.admin.module",
    "cofoundry_api.briefs.routes",
    "cofoundry_api.profiles.routes",
    "cofoundry_api.resumes.routes",
    "cofoundry_api.recommendations.routes",
}


def test_every_owned_route_documents_its_success_response(app_ctx):
    app, _ = app_ctx
    doc = app.openapi()
    checked: list[str] = []
    for route in api_routes():
        if route.endpoint.__module__ not in OWNED_MODULES:
            continue
        for method in sorted(route.methods):
            op = doc["paths"][API_PREFIX + route.path][method.lower()]
            code = str(route.status_code or 200)
            response = op["responses"][code]
            name = f"{method} {route.path}"
            checked.append(name)
            if code == "204":
                assert not response.get("content"), name
                continue
            content = response.get("content") or {}
            assert content, f"{name}: no {code} content"
            for media, body in content.items():
                assert body.get("schema"), f"{name}: empty {media} schema"
            if route.response_model is None:  # only the binary download
                assert set(content) == {RESUME_CONTENT_TYPE}, name
    assert len(checked) >= 37, checked  # 18 admin, 7 brief, 5 profile, 5 resume, 2 recommendation
    upload = doc["paths"][f"{API_PREFIX}/candidate/resume"]["put"]
    assert set(upload["requestBody"]["content"]) == {RESUME_CONTENT_TYPE}
    assert {"X-Resume-Consent", "X-Expected-Version", "X-Filename"} <= {
        p.get("name") for p in upload["parameters"]}  # shared headers may be $refs


async def test_brief_routes_conform(make_app, create_user, api_client_factory):
    app, c = make_app()
    await create_user("founder@example.test", ["founder"], container_override=c)
    await create_user("cand@example.test", ["candidate"], container_override=c)
    f, k = api_client_factory(app), api_client_factory(app)
    await f.login("founder@example.test")
    await k.login("cand@example.test")

    r = await f.post("/startups", {"title": "Webhook worker"}, idempotent=True)
    assert r.status_code == 201, r.text
    brief = documented(app, r)
    bid = brief["id"]
    r = await f.patch(f"/startups/{bid}", {"expectedVersion": brief["version"],
                                           "changes": complete_changes()})
    assert r.status_code == 200, r.text
    brief = documented(app, r)
    owner = documented(app, await f.get(f"/startups/{bid}"))
    assert owner["access"] == "owner"
    r = await f.post(f"/startups/{bid}/publish", {"expectedVersion": brief["version"]},
                     idempotent=True)
    assert r.status_code == 200, r.text
    assert documented(app, r)["status"] == "open"
    mine = documented(app, await f.get("/startups", params={"scope": "mine"}))
    assert [b["id"] for b in mine] == [bid]
    discover = documented(app, await k.get("/startups", params={"scope": "discover"}))
    assert [b["id"] for b in discover] == [bid]
    preview = documented(app, await k.get(f"/startups/{bid}"))
    assert preview["access"] == "preview"
    r = await f.post(f"/startups/{bid}/clone", {}, idempotent=True)
    assert r.status_code == 201, r.text
    assert documented(app, r)["clonedFromId"] == bid
    r = await f.post(f"/startups/{bid}/close", {"reason": "Filled the role."}, idempotent=True)
    assert r.status_code == 200, r.text
    assert documented(app, r)["status"] == "closed"


async def test_profile_and_resume_routes_conform(make_app, create_user, api_client_factory):
    app, c = make_app()
    cand = await create_user("cand@example.test", ["candidate"], container_override=c)
    await create_user("founder@example.test", ["founder"], container_override=c)
    k, f = api_client_factory(app), api_client_factory(app)
    await k.login("cand@example.test")
    await f.login("founder@example.test")

    profile = documented(app, await k.get("/candidate/profile"))
    body = {key: v for key, v in profile.items() if key not in ("userId", "revision", "updatedAt")}
    r = await k.put("/candidate/profile", {**body, "expectedRevision": profile["revision"],
                                           "headline": "Backend developer"})
    assert r.status_code == 200, r.text
    assert documented(app, r)["headline"] == "Backend developer"
    assert documented(app, await k.get(f"/profiles/{cand.id}"))["userId"] == cand.id
    fp = documented(app, await f.get("/founder/profile"))
    r = await f.put("/founder/profile", {"expectedRevision": fp["revision"], "bio": "Payments.",
                                         "companyUrl": None})
    assert r.status_code == 200, r.text
    documented(app, r)

    assert documented(app, await k.get("/candidate/resume"))["resume"] is None
    r = await k.put("/candidate/resume", raw=(resume_pdf("resume-text"), RESUME_CONTENT_TYPE),
                    headers=resume_headers(0))
    assert r.status_code == 200, r.text
    assert documented(app, r)["currentVersion"] == 1
    assert documented(app, await k.get("/candidate/resume/text"))["version"] == 1
    file = await k.get("/candidate/resume/file")
    assert file.status_code == 200 and file.headers["content-type"] == RESUME_CONTENT_TYPE


async def test_recommendation_routes_conform(make_app, create_user, api_client_factory):
    app, c = make_app()
    users, brief_id = await seed_fixture(c, create_user, c.now)
    world = World(app, c, c.now, users, brief_id, api_client_factory)
    f = await world.as_("founder")
    r = await world.search(f)
    assert r.status_code == 201, r.text
    assert documented(app, r)["recommendations"]
    assert documented(app, await world.latest(f))["recommendations"]
