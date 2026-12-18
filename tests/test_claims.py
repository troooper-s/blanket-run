"""Deterministic tests for the claim logic (run against moto, a local fake AWS).

Concurrency is NOT tested here: moto does not guarantee atomicity across
threads. That is verified against real DynamoDB by scripts/load_test.py.
"""
import uuid

import pytest
from moto import mock_aws

from blanket import claims, tables


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    with mock_aws():
        client = tables.client()
        tables.create_tables(client)
        yield client


def seed(db, bundles=1, need=100):
    for i in range(bundles):
        db.put_item(TableName=tables.BUNDLES,
                    Item={"bundle_id": {"S": f"b{i}"}, "status": {"S": "AVAILABLE"}})
    db.put_item(TableName=tables.NEEDS,
                Item={"need_id": {"S": "n1"}, "remaining": {"N": str(need)}})


def remaining(db):
    item = db.get_item(TableName=tables.NEEDS, Key={"need_id": {"S": "n1"}})["Item"]
    return int(item["remaining"]["N"])


def attempt(db, bundle="b0", qty=10, claim_id=None):
    try:
        return claims.claim_bundle(db, claim_id=claim_id or str(uuid.uuid4()),
                                   bundle_id=bundle, need_id="n1",
                                   volunteer_id="v1", qty=qty)
    except (claims.AlreadyClaimed, claims.NeedExceeded) as err:
        return err


def test_claim_reduces_remaining_need(db):
    seed(db)
    assert attempt(db)["status"] == "ACTIVE"
    assert remaining(db) == 90


def test_second_claim_on_same_bundle_is_rejected(db):
    seed(db)
    attempt(db)
    assert isinstance(attempt(db), claims.AlreadyClaimed)
    assert remaining(db) == 90  # a failed claim must not touch stock


def test_need_cannot_go_negative(db):
    seed(db, bundles=2, need=15)
    attempt(db, "b0", 10)
    assert isinstance(attempt(db, "b1", 10), claims.NeedExceeded)
    assert remaining(db) == 5


def test_retry_with_same_claim_id_does_not_double_reserve(db):
    seed(db)
    attempt(db, claim_id="same-id")
    replay = attempt(db, claim_id="same-id")
    assert replay["idempotent_replay"] is True
    assert remaining(db) == 90


def test_release_restores_stock_and_bundle(db):
    seed(db)
    first = attempt(db)
    assert claims.release_claim(db, claim_id=first["claim_id"]) is True
    assert remaining(db) == 100
    assert claims.release_claim(db, claim_id=first["claim_id"]) is False  # no double release
    assert isinstance(attempt(db), dict)  # bundle can be claimed again
