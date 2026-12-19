"""AWS Lambda entry points.

api_handler    - serves the HTTP API (API Gateway HTTP API, payload format 2.0)
expire_handler - runs on an EventBridge schedule and releases expired claims
"""
import os
import json
import uuid
from decimal import Decimal

from boto3.dynamodb.types import TypeDeserializer

from . import claims, leases, tables

_db = None
_deserializer = TypeDeserializer()


def get_db():
    """Create the DynamoDB client once per Lambda container and reuse it."""
    global _db
    if _db is None:
        _db = tables.client()
    return _db


class BadRequest(Exception):
    pass


# ---------- helpers ----------

def _json_default(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Cannot serialize {type(value)}")


def respond(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=_json_default),
    }


def plain(item):
    """Convert a DynamoDB item ({'S': 'x'}) into a normal Python dict."""
    return {key: _deserializer.deserialize(value) for key, value in item.items()}


def scan_all(table):
    items = []
    kwargs = {"TableName": table}
    while True:
        page = get_db().scan(**kwargs)
        items.extend(plain(item) for item in page["Items"])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def read_body(event):
    try:
        data = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        raise BadRequest("Body must be valid JSON")
    if not isinstance(data, dict):
        raise BadRequest("Body must be a JSON object")
    return data


def require(data, *fields):
    missing = [f for f in fields if data.get(f) in (None, "")]
    if missing:
        raise BadRequest("Missing fields: " + ", ".join(missing))


def positive_int(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise BadRequest(f"{name} must be a positive integer")
    return value


# ---------- routes ----------
def serve_page(event):
    """Serve the dashboard so the app is available from the same HTTPS origin as the API."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "index.html"), encoding="utf-8") as page:
        html = page.read()
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"},
        "body": html,
    }

def list_bundles(event):
    return respond(200, {"bundles": scan_all(tables.BUNDLES)})


def create_bundle(event):
    data = read_body(event)
    require(data, "collection_point", "qty")
    qty = positive_int(data["qty"], "qty")
    bundle_id = str(uuid.uuid4())
    item = {
        "bundle_id": {"S": bundle_id},
        "collection_point": {"S": str(data["collection_point"])},
        "qty": {"N": str(qty)},
        "status": {"S": "AVAILABLE"},
    }
    if data.get("description"):
        item["description"] = {"S": str(data["description"])}
    get_db().put_item(TableName=tables.BUNDLES, Item=item)
    return respond(201, {"bundle_id": bundle_id})


def list_needs(event):
    return respond(200, {"needs": scan_all(tables.NEEDS)})


def create_need(event):
    data = read_body(event)
    require(data, "shelter_name", "requested")
    requested = positive_int(data["requested"], "requested")
    need_id = str(uuid.uuid4())
    get_db().put_item(TableName=tables.NEEDS, Item={
        "need_id": {"S": need_id},
        "shelter_name": {"S": str(data["shelter_name"])},
        "requested": {"N": str(requested)},
        "remaining": {"N": str(requested)},
    })
    return respond(201, {"need_id": need_id})


def create_claim(event):
    data = read_body(event)
    require(data, "claim_id", "bundle_id", "need_id", "volunteer_id")
    db = get_db()

    bundle = db.get_item(
        TableName=tables.BUNDLES, Key={"bundle_id": {"S": data["bundle_id"]}}
    ).get("Item")
    if not bundle:
        return respond(404, {"error": "BUNDLE_NOT_FOUND"})
    need = db.get_item(
        TableName=tables.NEEDS, Key={"need_id": {"S": data["need_id"]}}
    ).get("Item")
    if not need:
        return respond(404, {"error": "NEED_NOT_FOUND"})

    try:
        result = claims.claim_bundle(
            db,
            claim_id=data["claim_id"],
            bundle_id=data["bundle_id"],
            need_id=data["need_id"],
            volunteer_id=data["volunteer_id"],
            qty=int(bundle["qty"]["N"]),
        )
    except claims.AlreadyClaimed:
        return respond(409, {"error": "ALREADY_CLAIMED"})
    except claims.NeedExceeded:
        return respond(409, {"error": "NEED_EXCEEDED"})
    except claims.ClaimConflict:
        return respond(503, {"error": "TRY_AGAIN"})
    return respond(201, result)


def confirm_claim(event):
    claim_id = event["pathParameters"]["claim_id"]
    if leases.confirm_claim(get_db(), claim_id=claim_id):
        return respond(200, {"claim_id": claim_id, "status": "CONFIRMED"})
    return respond(409, {"error": "CLAIM_NOT_ACTIVE"})


def release_claim(event):
    claim_id = event["pathParameters"]["claim_id"]
    if claims.release_claim(get_db(), claim_id=claim_id):
        return respond(200, {"claim_id": claim_id, "status": "RELEASED"})
    return respond(409, {"error": "CLAIM_NOT_ACTIVE"})


ROUTES = {
    "GET /": serve_page,
    "GET /bundles": list_bundles,
    "GET /bundles": list_bundles,
    "POST /bundles": create_bundle,
    "GET /needs": list_needs,
    "POST /needs": create_need,
    "POST /claims": create_claim,
    "POST /claims/{claim_id}/confirm": confirm_claim,
    "POST /claims/{claim_id}/release": release_claim,
}


# ---------- Lambda entry points ----------

def api_handler(event, context=None):
    route = ROUTES.get(event.get("routeKey"))
    if route is None:
        return respond(404, {"error": "NOT_FOUND"})
    try:
        return route(event)
    except BadRequest as err:
        return respond(400, {"error": "BAD_REQUEST", "message": str(err)})


def expire_handler(event=None, context=None):
    released = leases.expire_leases(get_db())
    print(f"Released {released} expired claims")
    return {"released": released}