"""Wipe all Blanket Run data and load a clean demo set.

Usage: python scripts/reset_demo.py
WARNING: deletes every item in the Bundles, Needs and Claims tables.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from blanket import tables  # noqa: E402

db = tables.client()

for table, key in ((tables.BUNDLES, "bundle_id"), (tables.NEEDS, "need_id"), (tables.CLAIMS, "claim_id")):
    count = 0
    for page in db.get_paginator("scan").paginate(TableName=table):
        for item in page["Items"]:
            db.delete_item(TableName=table, Key={key: item[key]})
            count += 1
    print(f"Cleared {count} item(s) from {table}")

db.put_item(TableName=tables.NEEDS, Item={
    "need_id": {"S": str(uuid.uuid4())},
    "shelter_name": {"S": "Night Shelter"},
    "requested": {"N": "100"},
    "remaining": {"N": "100"},
})

for place, qty in (("Station Road", 10), ("Market Chowk", 25), ("College Gate", 15)):
    db.put_item(TableName=tables.BUNDLES, Item={
        "bundle_id": {"S": str(uuid.uuid4())},
        "collection_point": {"S": place},
        "qty": {"N": str(qty)},
        "status": {"S": "AVAILABLE"},
    })

print("Loaded 1 shelter and 3 bundles")