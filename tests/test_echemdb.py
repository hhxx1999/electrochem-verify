"""echemDB source conversion regression tests."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from diagnose.echemdb import HAS_YAML, main

if HAS_YAML:
    import yaml

FIXTURES = Path(__file__).parent / "fixtures" / "echemdb"
SOURCE_CSV = FIXTURES / "engstfeld_2018_f4b_1.csv"
SOURCE_YAML = FIXTURES / "engstfeld_2018_f4b_1.yaml"


@unittest.skipUnless(HAS_YAML, "pyyaml not installed")
class TestEchemDB(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out = self.root / "converted"

    def _call(self, *args: str | Path) -> int:
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        with redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            return main([*map(str, args), "--out", str(self.out)])

    def _convert(self, yaml_path: Path = SOURCE_YAML) -> int:
        return self._call("convert", "--yaml", yaml_path, "--csv", SOURCE_CSV)

    def _read_json(self, name: str) -> dict:
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def test_convert_real_entry(self) -> None:
        self.assertEqual(self._convert(), 0, self.stderr.getvalue())
        names = ["A.csv", "meta.json", "manifest.json"]
        self.assertEqual({p.name for p in self.out.iterdir()}, set(names))
        self.assertEqual(self.stdout.getvalue().splitlines(), [str(self.out / n) for n in names])
        with SOURCE_CSV.open(encoding="utf-8", newline="") as stream:
            original = list(csv.reader(stream))
        with (self.out / "A.csv").open(encoding="utf-8", newline="") as stream:
            converted = list(csv.reader(stream))
        self.assertEqual(converted[0], ["potential_v", "current_density_ma_cm2"])
        self.assertEqual(len(converted) - 1, len(original) - 2)
        for row, source in zip(converted[1:], original[2:], strict=True):
            self.assertEqual(float(row[0]), float(source[0]))
            self.assertEqual(float(row[1]), float(source[4]))

        meta = self._read_json("meta.json")
        self.assertIsNone(meta["b"])
        self.assertEqual(meta["a"]["scan_rate_mv_s"], 50)
        self.assertEqual(meta["a"]["area_cm2"], 0.2827)
        self.assertEqual(meta["a"]["ph_measured"], 13)
        self.assertEqual(meta["a"]["reference_electrode"], "RHE")
        self.assertIn("KOH", meta["a"]["electrolyte"])
        self.assertIsNone(meta["a"]["reference_fill"])
        manifest = self._read_json("manifest.json")
        self.assertEqual(manifest["citationKey"], "engstfeld_2018_polycrystalline_17743")
        self.assertEqual(manifest["license"], "CC-BY-4.0")
        self.assertEqual(manifest["yaml_sha256"], hashlib.sha256(SOURCE_YAML.read_bytes()).hexdigest())
        self.assertEqual(manifest["csv_sha256"], hashlib.sha256(SOURCE_CSV.read_bytes()).hexdigest())
        for path in self.out.iterdir():
            self.assertFalse(path.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_pair_and_scan_rate_unit_conversion(self) -> None:
        changed = yaml.safe_load(SOURCE_YAML.read_text(encoding="utf-8"))
        changed["figureDescription"]["scanRate"] = {"value": 0.05, "unit": "V / s"}
        changed["source"]["curve"] = "2"
        b_yaml = self.root / "b.yaml"
        b_yaml.write_text(yaml.safe_dump(changed), encoding="utf-8")
        code = self._call("pair", "--a-yaml", SOURCE_YAML, "--a-csv", SOURCE_CSV,
                          "--b-yaml", b_yaml, "--b-csv", SOURCE_CSV)
        self.assertEqual(code, 0, self.stderr.getvalue())
        self.assertEqual((self.out / "A.csv").read_bytes(), (self.out / "B.csv").read_bytes())
        meta = self._read_json("meta.json")
        self.assertEqual(meta["a"]["scan_rate_mv_s"], 50)
        self.assertEqual(meta["b"]["scan_rate_mv_s"], 50)
        manifest = self._read_json("manifest.json")
        self.assertEqual(manifest["a"]["curve"], "1")
        self.assertEqual(manifest["b"]["curve"], "2")

    def test_current_column_is_normalized_by_recorded_area(self) -> None:
        changed = yaml.safe_load(SOURCE_YAML.read_text(encoding="utf-8"))
        changed["dataDescription"]["fieldMapping"] = {"E / V vs. RHE": "E", "<I> / mA": "I"}
        yaml_path = self.root / "current.yaml"
        yaml_path.write_text(yaml.safe_dump(changed), encoding="utf-8")
        self.assertEqual(self._convert(yaml_path), 0, self.stderr.getvalue())
        with (self.out / "A.csv").open(encoding="utf-8", newline="") as stream:
            converted = list(csv.reader(stream))
        with SOURCE_CSV.open(encoding="utf-8", newline="") as stream:
            original = list(csv.reader(stream))
        self.assertLess(abs(float(converted[1][1]) - float(original[2][1]) / 0.2827), 1e-12)

    def test_bad_reference_fails_closed(self) -> None:
        changed = yaml.safe_load(SOURCE_YAML.read_text(encoding="utf-8"))
        changed["dataDescription"]["fieldUnits"][0]["reference"] = "INVALID"
        bad_yaml = self.root / "bad.yaml"
        bad_yaml.write_text(yaml.safe_dump(changed), encoding="utf-8")
        self.assertEqual(self._convert(bad_yaml), 1)
        self.assertIn("fieldUnits.reference", self.stderr.getvalue())
        self.assertFalse(self.out.exists())

    def test_existing_output_is_not_replaced(self) -> None:
        self.assertEqual(self._convert(), 0, self.stderr.getvalue())
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        self.assertEqual(self._convert(), 1)
        self.assertIn("output already exists", self.stderr.getvalue())
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, before)
