"""Create the Blanket Run tables in real AWS (uses your exported credentials)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from blanket import tables  # noqa: E402

if __name__ == "__main__":
    db = tables.client()
    tables.create_tables(db)
    print("Created:", tables.BUNDLES, tables.NEEDS, tables.CLAIMS)
