"""Package the blanket/ package and the dashboard into lambda.zip for AWS Lambda."""
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

with zipfile.ZipFile(os.path.join(ROOT, "lambda.zip"), "w", zipfile.ZIP_DEFLATED) as zf:
    for folder, dirs, files in os.walk(os.path.join(ROOT, "blanket")):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            path = os.path.join(folder, name)
            zf.write(path, os.path.relpath(path, ROOT))
    # The dashboard sits at the zip root, next to the blanket/ package
    zf.write(os.path.join(ROOT, "frontend", "index.html"), "index.html")
print("Created lambda.zip")