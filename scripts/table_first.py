"""Minimal demo: create a DynamoDB table, write an item, read it back.

Runs against moto (a local fake AWS), so no AWS account is needed.
"""
import boto3
from moto import mock_aws

with mock_aws():
    db = boto3.client("dynamodb", region_name="ap-south-1")

    # Create the table
    db.create_table(
        TableName="Bundles",
        KeySchema=[{"AttributeName": "bundle_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "bundle_id", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    print("Table created")

    # Write one bundle
    db.put_item(
        TableName="Bundles",
        Item={
            "bundle_id": {"S": "b1"},
            "status": {"S": "AVAILABLE"},
            "blankets": {"N": "10"},
        },
    )
    print("Bundle saved")

    # Read it back
    result = db.get_item(TableName="Bundles", Key={"bundle_id": {"S": "b1"}})
    print("Read back:", result["Item"])