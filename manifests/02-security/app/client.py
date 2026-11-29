#!/usr/bin/env python3
"""Authenticated CLI client for invoking keyissuer from inside the pod."""

import os
import sys
import urllib.request


def main() -> int:
    token = os.environ.get("KEYISSUER_ADMIN_TOKEN", "").strip()
    if not token:
        print("ERROR: KEYISSUER_ADMIN_TOKEN is not set.", file=sys.stderr)
        return 1
    req = urllib.request.Request(
        "http://localhost:8080/issue",
        headers={"Authorization": f"Bearer {token}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        print(resp.read().decode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
