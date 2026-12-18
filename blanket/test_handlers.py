"""Tests for the HTTP handlers and lease expiry (run against moto)."""
import json
import time

import pytest
from moto import mock_aws

from blanket import handlers, leases, tables


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    handlers._db = None
    with mock_aws():
        client = tables.client()
        tables.create_tables(client)
        yield client
    handlers._db = None


def call(route, body=None, path=None):
    event = {
        "routeKey": route,
        "body": json.dumps(body) if body is not None else None,
        "pathParameters": path or {},
    }
    response = handlers.api_handler(event)
    return response["statusCode"], json.loads(response["body"])


def setup_bundle_and_need(requested=100, qty=10):
    _, need = call("POST /needs", {"shelter_name": "Night Shelter", "requested": requested})
    _, bundle = call("POST /bundles", {"collection_point": "Station Road", "qty": qty})
    return bundle["bundle_id"], need["need_id"]


def claim_body(bundle_id, need_id, claim_id):
    return {"claim_id": claim_id, "bundle_id": bundle_id,
            "need_id": need_id, "volunteer_id": "volunteer-1"}


def remaining_for(need_id):
    _, data = call("GET /needs")
    return next(n for n in data["needs"] if n["need_id"] == need_id)["remaining"]


def test_full_claim_flow(db):
    bundle_id, need_id = setup_bundle_and_need()

    status, _ = call("POST /claims", claim_body(bundle_id, need_id, "c1"))
    assert status == 201
    assert remaining_for(need_id) == 90

    status, body = call("POST /claims", claim_body(bundle_id, need_id, "c2"))
    assert (status, body["error"]) == (409, "ALREADY_CLAIMED")

    status, _ = call("POST /claims/{claim_id}/confirm", path={"claim_id": "c1"})
    assert status == 200

    status, _ = call("POST /claims/{claim_id}/release", path={"claim_id": "c1"})
    assert status == 409  # a confirmed claim cannot be released


def test_missing_fields_return_400(db):
    status, body = call("POST /claims", {"claim_id": "c1"})
    assert status == 400 and "Missing fields" in body["message"]


def test_unknown_bundle_returns_404(db):
    _, need = call("POST /needs", {"shelter_name": "Night Shelter", "requested": 50})
    status, body = call("POST /claims", claim_body("nope", need["need_id"], "c1"))
    assert (status, body["error"]) == (404, "BUNDLE_NOT_FOUND")


def test_expired_lease_is_released(db):
    bundle_id, need_id = setup_bundle_and_need()
    call("POST /claims", claim_body(bundle_id, need_id, "c1"))

    released = leases.expire_leases(db, now=time.time() + 3600)

    assert released == 1
    assert remaining_for(need_id) == 100
    _, data = call("GET /bundles")
    assert data["bundles"][0]["status"] == "AVAILABLE"


def test_confirmed_claim_does_not_expire(db):
    bundle_id, need_id = setup_bundle_and_need()
    call("POST /claims", claim_body(bundle_id, need_id, "c1"))
    call("POST /claims/{claim_id}/confirm", path={"claim_id": "c1"})

    assert leases.expire_leases(db, now=time.time() + 3600) == 0
    assert remaining_for(need_id) == 90