"""Publish final Windows binaries as Git blobs for hash-verified transfer.

Used only by the Windows CI workflow to make the exact built installer and
portable ZIP retrievable through api.github.com (the sandbox cannot reach
GitHub Actions blob storage). Dangling blobs contain no credentials and are
never referenced by a commit; SHA-256 notices let the release packaging step
reassemble and verify byte-for-byte identical files.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

API = "https://api.github.com"
REPO = os.environ.get("GITHUB_REPOSITORY", "")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
CHUNK = 1_500_000  # < 2 MB so base64 responses stay compact


def post_blob(chunk: bytes) -> str:
    body = json.dumps({
        "content": base64.b64encode(chunk).decode("ascii"),
        "encoding": "base64",
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{API}/repos/{REPO}/git/blobs", data=body, method="POST",
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())["sha"]


def main() -> int:
    if not REPO or not TOKEN:
        print("ERROR: GITHUB_REPOSITORY / GITHUB_TOKEN missing", file=sys.stderr)
        return 1
    for label, path in (("INSTALLER", Path("dist/GovClaim-Studio-Setup.exe")),
                        ("PORTABLE_ZIP", Path("dist/GovClaim-Studio-Windows-Portable.zip"))):
        if not path.is_file():
            print(f"ERROR: {path} missing", file=sys.stderr)
            return 1
        blob = path.read_bytes()
        shas = [post_blob(blob[i:i + CHUNK])
                for i in range(0, len(blob), CHUNK)]
        print(f"::notice::TRANSFER {label} file={path.name} size={len(blob)} "
              f"sha256={hashlib.sha256(blob).hexdigest()} "
              f"chunks={len(shas)} blobs={','.join(shas)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
