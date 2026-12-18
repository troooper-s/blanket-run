"""DynamoDB table definitions for Blanket Run.

Bundles: one item per donated bundle at a collection point.
  PK bundle_id | status AVAILABLE/CLAIMED/DELIVERED | need_id | qty | claim_id | lease_expires
Needs:   one item per shelter request.
  PK need_id | shelter_id | requested | remaining   (remaining = requested - reserved)
Claims:  one item per claim attempt; the claim_id doubles as the idempotency key.
  PK claim_id | bundle_id | need_id | volunteer_id | qty | status | lease_expires
"""
import os
import boto3

PREFIX = os.environ.get("TABLE_PREFIX", "BlanketRun")
BUNDLES, NEEDS, CLAIMS = (f"{PREFIX}Bundles", f"{PREFIX}Needs", f"{PREFIX}Claims")


def client():
    return boto3.client("dynamodb", region_name=os.environ.get("AWS_REGION", "ap-south-1"))


def create_tables(c=None):
    c = c or client()
    for name, key in ((BUNDLES, "bundle_id"), (NEEDS, "need_id"), (CLAIMS, "claim_id")):
        c.create_table(
            TableName=name,
            KeySchema=[{"AttributeName": key, "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
