"""G210 (Item 17 PANEL-MEMORY): streaming companyfacts produces identical snapshots with lower peak memory."""
import gc
import json
import sys
import tempfile
import tracemalloc
import unittest
import zipfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import r2_panel  # noqa: E402


def _make_synth_cf_zip(path: Path, n_ciks: int = 20, extra_tags: int = 80) -> list[str]:
    ciks = []
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(n_ciks):
            cik = f"{1000000 + i:010d}"
            ciks.append(cik)
            us_gaap = {
                "Revenues": {"units": {"USD": [
                    {"start": "2024-01-01", "end": "2024-12-31", "val": 1000000 + i,
                     "form": "10-K", "accn": f"0000000001-25-{i:06d}", "filed": "2025-02-20"},
                ]}},
                "OperatingIncomeLoss": {"units": {"USD": [
                    {"start": "2024-01-01", "end": "2024-12-31", "val": 200000 + i,
                     "form": "10-K", "accn": f"0000000001-25-{i:06d}", "filed": "2025-02-20"},
                ]}},
                "Assets": {"units": {"USD": [
                    {"end": "2024-12-31", "val": 5000000 + i,
                     "form": "10-K", "accn": f"0000000001-25-{i:06d}", "filed": "2025-02-20"},
                ]}},
            }
            for t in range(extra_tags):
                us_gaap[f"UnusedTag{t}"] = {"units": {"USD": [
                    {"end": f"{2015 + y}-12-31", "val": y * 1000 + t, "form": "10-K",
                     "accn": f"0000000001-{16+y:02d}-{t:06d}", "filed": f"{2016+y}-02-20"}
                    for y in range(10)
                ]}}
            doc = {"cik": int(cik), "facts": {"us-gaap": us_gaap}}
            zf.writestr(f"CIK{cik}.json", json.dumps(doc))
    return ciks


class PanelMemoryTest(unittest.TestCase):
    def test_streaming_identical_output_and_lower_peak_memory(self):
        rules = r2_panel._tag_rules()
        with tempfile.TemporaryDirectory() as td:
            zpath = Path(td) / "companyfacts.zip"
            ciks = _make_synth_cf_zip(zpath, n_ciks=10, extra_tags=40)

            # Before (batch read_companyfacts keeping all docs in RAM)
            gc.collect()
            tracemalloc.start()
            docs = r2_panel.read_companyfacts(zpath, ciks)
            batch_snaps = {cik: r2_panel.build_snapshots(docs[cik], rules) for cik in ciks}
            _, peak_batch = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            del docs

            # After (streaming build_snapshots_streaming discarding each doc immediately)
            gc.collect()
            tracemalloc.start()
            stream_snaps, seen = r2_panel.build_snapshots_streaming(zpath, ciks, rules)
            _, peak_stream = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            self.assertEqual(seen, set(ciks))
            self.assertEqual(stream_snaps, batch_snaps)
            self.assertLess(peak_stream, peak_batch * 0.5, f"stream={peak_stream} batch={peak_batch}")


if __name__ == "__main__":
    unittest.main()
