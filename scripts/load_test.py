"""Concurrency test against REAL DynamoDB.

Many volunteers claim the same bundle at once. Expected: exactly one wins and
the shelter's remaining need drops by exactly one bundle.

Usage:  python scripts/load_test.py [number_of_volunteers]
Uses temporary tables with their own prefix and deletes them afterwards.
"""
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

os.environ["TABLE_PREFIX"] = "BlanketRunLoadTest"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from blanket import claims, tables  # noqa: E402


def try_claim(db, i):
    try:
        claims.claim_bundle(db, claim_id=str(uuid.uuid4()), bundle_id="b0",
                            need_id="n1", volunteer_id=f"v{i}", qty=10)
        return "won"
    except claims.AlreadyClaimed:
        return "rejected"
    except claims.ClaimConflict:
        return "conflict"


def main(volunteers):
    db = tables.client()
    tables.create_tables(db)
    waiter = db.get_waiter("table_exists")
    for name in (tables.BUNDLES, tables.NEEDS, tables.CLAIMS):
        waiter.wait(TableName=name)
    try:
        db.put_item(TableName=tables.BUNDLES,
                    Item={"bundle_id": {"S": "b0"}, "status": {"S": "AVAILABLE"}})
        db.put_item(TableName=tables.NEEDS,
                    Item={"need_id": {"S": "n1"}, "remaining": {"N": "100"}})

        with ThreadPoolExecutor(volunteers) as pool:
            results = list(pool.map(lambda i: try_claim(db, i), range(volunteers)))

        left = int(db.get_item(TableName=tables.NEEDS,
                               Key={"need_id": {"S": "n1"}})["Item"]["remaining"]["N"])
        print(f"Volunteers: {volunteers}")
        print(f"Won: {results.count('won')}  Rejected: {results.count('rejected')}  "
              f"Conflict (gave up): {results.count('conflict')}")
        print(f"Need remaining: {left} (expected 90)")
        ok = results.count("won") == 1 and left == 90
        print("RESULT:", "PASS" if ok else "FAIL")
    finally:
        for name in (tables.BUNDLES, tables.NEEDS, tables.CLAIMS):
            db.delete_table(TableName=name)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 50)
