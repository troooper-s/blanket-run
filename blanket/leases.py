"""Claim lifecycle helpers: confirm a pickup and expire stale leases."""
import time

from botocore.exceptions import ClientError

from . import claims, tables


def confirm_claim(db, *, claim_id, now=None):
    """Mark an active claim as confirmed so its lease can no longer expire.

    Returns True on success. Returns False if the claim does not exist,
    is not active, or its lease has already run out.
    """
    now = int(now or time.time())
    try:
        db.update_item(
            TableName=tables.CLAIMS,
            Key={"claim_id": {"S": claim_id}},
            UpdateExpression="SET #s = :confirmed",
            ConditionExpression="#s = :active AND lease_expires >= :now",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":confirmed": {"S": "CONFIRMED"},
                ":active": {"S": "ACTIVE"},
                ":now": {"N": str(now)},
            },
        )
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def expire_leases(db, now=None):
    """Release every ACTIVE claim whose lease has run out. Returns how many were released.

    Uses a table scan, which is fine at hackathon scale. At larger scale this
    would use an index on (status, lease_expires).
    """
    now = int(now or time.time())
    released = 0
    kwargs = {
        "TableName": tables.CLAIMS,
        "FilterExpression": "#s = :active AND lease_expires < :now",
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": {":active": {"S": "ACTIVE"}, ":now": {"N": str(now)}},
    }
    while True:
        page = db.scan(**kwargs)
        for item in page["Items"]:
            if claims.release_claim(db, claim_id=item["claim_id"]["S"]):
                released += 1
        if "LastEvaluatedKey" not in page:
            return released
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]