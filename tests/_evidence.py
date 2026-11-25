import json
import os
from pathlib import Path


def write(name: str, obj: dict) -> None:
    root = os.environ.get("CR_EVIDENCE_DIR")
    if not root:
        return
    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")


def write_text(name: str, text: str) -> None:
    root = os.environ.get("CR_EVIDENCE_DIR")
    if not root:
        return
    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text if text.endswith("\n") else text + "\n")
