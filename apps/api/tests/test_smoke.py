async def test_health_and_envelope(client):
    r = await client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["data"] == {"status": "ok"}
    assert len(body["requestId"]) == 36
    assert r.headers["x-request-id"] == body["requestId"]
    assert r.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


async def test_unknown_api_route_signed_out_is_401(client):
    r = await client.get("/nope")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"
