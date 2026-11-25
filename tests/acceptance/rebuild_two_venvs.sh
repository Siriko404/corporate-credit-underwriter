#!/usr/bin/env bash
set -euo pipefail

PANEL_PATH="${1:?usage: rebuild_two_venvs.sh PANEL_PATH OUT_DIR}"
OUT_DIR="${2:?usage: rebuild_two_venvs.sh PANEL_PATH OUT_DIR}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

mkdir -p "$OUT_DIR"

PYTHON="$(command -v python3.12 || true)"
if [ -z "$PYTHON" ]; then
    echo "python3.12 not found; the model venv requires Python 3.12+" >&2
    exit 1
fi

VENV_A="$OUT_DIR/venv_a"
VENV_B="$OUT_DIR/venv_b"
"$PYTHON" -m venv "$VENV_A"
"$PYTHON" -m venv "$VENV_B"
"$VENV_A/bin/pip" install --quiet -r "$ROOT/src/crmodel/requirements.txt"
"$VENV_B/bin/pip" install --quiet -r "$ROOT/src/crmodel/requirements.txt"

SHUFFLED="$OUT_DIR/panel_shuffled.json"

"$PYTHON" - "$PANEL_PATH" "$SHUFFLED" <<'PY'
import json
import random
import sys
from pathlib import Path


def load(path):
    path = Path(path)
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq
        return pq.read_table(path).to_pylist()
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc["rows"] if isinstance(doc, dict) else doc


rows = load(sys.argv[1])
order = list(range(len(rows)))
random.Random(73).shuffle(order)
shuffled = {"rows": [rows[index] for index in order]}
Path(sys.argv[2]).write_text(
    json.dumps(shuffled, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
)
PY

fit() {
    "$1" - "$ROOT/src" "$2" "$3" <<'PY'
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, sys.argv[1])
from crmodel import models


def load(path):
    path = Path(path)
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq
        return pq.read_table(path).to_pylist()
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc["rows"] if isinstance(doc, dict) else doc


def features(row):
    if isinstance(row.get("features"), list):
        return row["features"]
    combined = {}
    for key in ("set1", "set2"):
        block = row.get(key) or {}
        if isinstance(block, dict):
            for name, value in block.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    combined[name] = float(value)
    return [combined[key] for key in sorted(combined)]


rows = load(sys.argv[2])
X = np.asarray([features(row) for row in rows], dtype=float)
y = np.asarray([row.get("label", row.get("notch")) for row in rows], dtype=int)
model = models.REGISTRY["ordered_probit"].fit(X, y, seed=0, params={})
proba = model.predict_proba(X)
Path(sys.argv[3]).write_text(
    json.dumps(proba.tolist(), indent=2, sort_keys=True) + "\n",
    encoding="utf-8", newline="\n",
)
PY
}

fit "$VENV_A/bin/python" "$PANEL_PATH" "$OUT_DIR/pred_a.json"
fit "$VENV_B/bin/python" "$SHUFFLED" "$OUT_DIR/pred_b.json"

PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" python3 - \
    "$OUT_DIR/pred_a.json" "$OUT_DIR/pred_b.json" "$OUT_DIR" <<'PY'
import json
import sys
from pathlib import Path

from tests.acceptance import compare_and_write

first = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
second = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
sys.exit(compare_and_write(first, second, sys.argv[3]))
PY
