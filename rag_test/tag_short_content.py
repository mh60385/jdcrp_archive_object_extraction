#!/usr/bin/env python3
"""Tag JSON files in b323 dirs with include:false when transcriptie is empty or short."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent
DIRS = [ROOT / "B_323_509", ROOT / "B 323_510", ROOT / "B_323_511"]
MIN_SENTENCES = 3  # "a few sentences"


def sentence_count(text: str) -> int:
    return len(re.findall(r"[.!?](?:\s|$)", text))


def main():
    tagged = 0
    total = 0
    for d in DIRS:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            total += 1
            data = json.loads(f.read_text(encoding="utf-8"))
            content = (data.get("transcriptie") or "").strip()
            if not content or sentence_count(content) < MIN_SENTENCES:
                if data.get("include") != False:
                    data["include"] = False
                    f.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    tagged += 1
    print(f"scanned {total} files, tagged {tagged} with include:false")


if __name__ == "__main__":
    main()
