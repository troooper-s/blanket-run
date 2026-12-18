"""Demo of a race condition: a naive "check, then write" claim.

Five volunteers try to claim the same bundle at the same moment.
There is NO protection here, so we expect more than one to "win".
"""
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
from moto import mock_aws


def naive_claim(db, bundle_id, volunteer):
    # 1. Read the bundle
    item = db.get_item(TableName="Bundles", Key={"bundle_id": {"S": bundle_id}})["Item"]

    # 2. Check that it is still available
    if item["status"]["S"] != "AVAILABLE":
        return f"{volunteer}: too late, already claimed"

    time.sleep(0.1)  # simulates a slow network call

    # 3. Write our name on it
    db.update_item(
        TableName="Bundles",
        Key={"bundle_id": {"S": bundle_id}},
        UpdateExpression="SET #s = :claimed, claimed_by = :v",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":claimed": {"S": "CLAIMED"}, ":v": {"S": volunteer}},
    )
    return f"{volunteer}: I got it!"


with mock_aws():
    db = boto3.client("dynamodb", region_name="ap-south-1")
    db.create_table(
        TableName="Bundles",
        KeySchema=[{"AttributeName": "bundle_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "bundle_id", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    db.put_item(
        TableName="Bundles",
        Item={"bundle_id": {"S": "b1"}, "status": {"S": "AVAILABLE"}},
    )

    volunteers = ["Asha", "Ravi", "Meena", "Imran", "Sara"]
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda v: naive_claim(db, "b1", v), volunteers))

    for line in results:
        print(line)

    winners = [r for r in results if "I got it" in r]
    print(f"\nPeople who think they own the bundle: {len(winners)}")