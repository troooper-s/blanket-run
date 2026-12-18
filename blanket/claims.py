"""Atomic claim logic for Blanket Run.

claim_bundle() sends ONE TransactWriteItems request that does three things,
all or nothing:
  1. Bundle: AVAILABLE -> CLAIMED        (condition: status is AVAILABLE)
  2. Need:   remaining -= qty            (condition: remaining >= qty)
  3. Claim:  insert a claim record       (condition: claim_id does not exist)

Condition 3 makes retries safe: sending the same claim_id twice never
reserves stock twice (idempotency).

DynamoDB conditions cannot do arithmetic, so we store `remaining`
(not `reserved`) and compare it directly with the requested quantity.
"""
import random
import time

from botocore.exceptions import ClientError

from . import tables

LEASE_SECONDS = 15 * 60
MAX_ATTEMPTS = 8


class AlreadyClaimed(Exception):
    """The bundle is no longer available."""


class NeedExceeded(Exception):
    """The shelter's remaining need is smaller than the requested quantity."""


class ClaimConflict(Exception):
    """Too much contention on the same items; the caller may retry."""


def _s(value):
    return {"S": value}


def _n(value):
    return {"N": str(value)}


def claim_bundle(db, *, claim_id, bundle_id, need_id, volunteer_id, qty, now=None):
    now = int(now or time.time())
    lease = now + LEASE_SECONDS
    items = [
        {"Update": {
            "TableName": tables.BUNDLES,
            "Key": {"bundle_id": _s(bundle_id)},
            "UpdateExpression": "SET #s = :claimed, claim_id = :cid, lease_expires = :lease",
            "ConditionExpression": "#s = :available",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {
                ":claimed": _s("CLAIMED"), ":available": _s("AVAILABLE"),
                ":cid": _s(claim_id), ":lease": _n(lease),
            },
        }},
        {"Update": {
            "TableName": tables.NEEDS,
            "Key": {"need_id": _s(need_id)},
            "UpdateExpression": "SET remaining = remaining - :q",
            "ConditionExpression": "remaining >= :q",
            "ExpressionAttributeValues": {":q": _n(qty)},
        }},
        {"Put": {
            "TableName": tables.CLAIMS,
            "Item": {
                "claim_id": _s(claim_id), "bundle_id": _s(bundle_id),
                "need_id": _s(need_id), "volunteer_id": _s(volunteer_id),
                "qty": _n(qty), "status": _s("ACTIVE"), "lease_expires": _n(lease),
            },
            "ConditionExpression": "attribute_not_exists(claim_id)",
        }},
    ]

    for attempt in range(MAX_ATTEMPTS):
        try:
            db.transact_write_items(TransactItems=items)
            return {"claim_id": claim_id, "status": "ACTIVE", "lease_expires": lease}
        except ClientError as err:
            if err.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            codes = [r.get("Code") for r in err.response.get("CancellationReasons", [])]
            if codes[2] == "ConditionalCheckFailed":      # same claim_id seen before
                return _existing_claim(db, claim_id)
            if codes[0] == "ConditionalCheckFailed":
                raise AlreadyClaimed(bundle_id)
            if codes[1] == "ConditionalCheckFailed":
                raise NeedExceeded(need_id)
            if "TransactionConflict" in codes or "ThrottlingError" in codes:
                # Another transaction is touching the same item right now. Back off and retry.
                time.sleep(random.uniform(0, 0.05 * 2 ** attempt))
                continue
            raise
    raise ClaimConflict(bundle_id)


def _existing_claim(db, claim_id):
    item = db.get_item(
        TableName=tables.CLAIMS, Key={"claim_id": _s(claim_id)}, ConsistentRead=True
    )["Item"]
    return {
        "claim_id": claim_id,
        "status": item["status"]["S"],
        "lease_expires": int(item["lease_expires"]["N"]),
        "idempotent_replay": True,
    }


def release_claim(db, *, claim_id):
    """Undo an active claim: bundle becomes AVAILABLE and stock goes back to the need.

    Used when a lease expires or a volunteer cancels. Returns True if released.
    """
    item = db.get_item(
        TableName=tables.CLAIMS, Key={"claim_id": _s(claim_id)}, ConsistentRead=True
    ).get("Item")
    if not item or item["status"]["S"] != "ACTIVE":
        return False
    try:
        db.transact_write_items(TransactItems=[
            {"Update": {
                "TableName": tables.CLAIMS, "Key": {"claim_id": _s(claim_id)},
                "UpdateExpression": "SET #s = :released",
                "ConditionExpression": "#s = :active",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": {":released": _s("RELEASED"), ":active": _s("ACTIVE")},
            }},
            {"Update": {
                "TableName": tables.BUNDLES, "Key": {"bundle_id": item["bundle_id"]},
                "UpdateExpression": "SET #s = :available REMOVE claim_id, lease_expires",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": {":available": _s("AVAILABLE")},
            }},
            {"Update": {
                "TableName": tables.NEEDS, "Key": {"need_id": item["need_id"]},
                "UpdateExpression": "SET remaining = remaining + :q",
                "ExpressionAttributeValues": {":q": item["qty"]},
            }},
        ])
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] == "TransactionCanceledException":
            return False  # someone else released it first
        raise
