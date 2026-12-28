#!/usr/bin/env python3
"""Prints a Markdown summary of what changed between two resources.json files.

Usage: diff_bundles.py OLD NEW   (OLD may be missing: first publish)

Used by the workflow to put the change into the run summary, so every
change of code that runs in pages is visible for review.
"""

import hashlib
import json
import sys
from pathlib import Path


def index(path: Path) -> dict:
    if not path.is_file():
        return {}
    return {r["name"]: hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()
            for r in json.loads(path.read_bytes())}


def main() -> int:
    old, new = index(Path(sys.argv[1])), index(Path(sys.argv[2]))
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(n for n in set(old) & set(new) if old[n] != new[n])
    print("### Resource changes\n")
    if not old:
        print(f"First publish: {len(new)} resources.")
        return 0
    if not (added or removed or changed):
        print("No changes.")
        return 0
    for title, names in (("Added", added), ("Removed", removed), ("Changed", changed)):
        if names:
            print(f"**{title} ({len(names)}):** " + ", ".join(f"`{n}`" for n in names) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
