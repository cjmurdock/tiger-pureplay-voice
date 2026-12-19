"""Make a local copy of the Pureplay help center in docs/manuals/ (not committed: the text
is Pureplay's). Tiger downloads the latest manuals by itself at start-up and daily, so this
is only for answering on a PC that has never been online, or for testing the search.
    python tools/build_manual_snapshot.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from tiger import manual  # noqa: E402


def main():
    out_dir = os.path.join(HERE, manual.SHIPPED_DIR)
    os.makedirs(out_dir, exist_ok=True)
    m = manual.fetch_pureplay()
    m["checked_at"] = m["changed_at"] = manual.now_iso()
    path = os.path.join(out_dir, "pureplay.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=0)
    n = sum(len(d["sections"]) for d in m["docs"])
    print(f"{path}: {len(m['docs'])} articles, {n} sections, {os.path.getsize(path) // 1024} KB")


if __name__ == "__main__":
    main()
