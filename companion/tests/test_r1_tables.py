"""End-to-end checks against supplemental Tables IX and XV in the R1-v1 proof."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import numpy as np
from scipy.linalg import lstsq

COMPANION = Path(__file__).resolve().parents[1]
REPO = COMPANION.parent
sys.path.insert(0, str(COMPANION))
from r1_tables import check_top_two

IX = "table_ix_potts_two_power_fits.csv"
XV = "table_xv_potts_r21.csv"
FORM = "c+a*L^(-4/5)+b*L^(-7/5)"
HISTORICAL = REPO / (
    "baseline/producers/0.5.0.dev0/src/cc_repro/_resources/"
    "historical/cc215/repro/evidence/potts_tail_calibration"
)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


class R1TableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.output = Path(temp.name) / "r1-tables"
        cls.command = [sys.executable, "-B", "companion/run.py", "r1-tables",
                       "--output", str(cls.output)]
        subprocess.run(cls.command, cwd=REPO, check=True, capture_output=True, text=True)

    def test_printed_rows_and_column_order(self):
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), [IX, XV])
        self.assertEqual(read_csv(self.output / IX), [
            ["fit_form", "L_min", "L_max", "n_sizes", "intercept", "rmse"],
            [FORM, "6", "14", "9", "0.838278", "8.12e-05"],
            [FORM, "10", "14", "5", "0.844524", "2.90e-06"],
        ])
        self.assertEqual(read_csv(self.output / XV), [
            ["L", "r21", "r21_lower", "r21_upper", "delta_cft", "delta_odd", "omitted_weight_upper"],
            ["12", "0.052443866008", "0.052443865997", "0.052443866019",
             "+0.000198968", "-0.019155469", "3.026e-7"],
            ["13", "0.052827740317", "0.052827740312", "0.052827740323",
             "+0.000582842", "-0.018771595", "6.244e-7"],
            ["14", "0.053101191089", "0.053101191078", "0.053101191100",
             "+0.000856293", "-0.018498144", "1.051e-6"],
        ])

    def test_fits_against_independent_pivoted_qr(self):
        path = REPO / "baseline/data/figure-inputs/potts_outcome_aware_fss.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            midpoints = {int(r["L"]): float(r["midpoint"]) for r in csv.DictReader(stream)
                         if r["primary_fit"] == "True"}
        for _, first, last, count, intercept, rmse in read_csv(self.output / IX)[1:]:
            with self.subTest(first=first):
                lengths = range(int(first), int(last) + 1)
                self.assertEqual(len(lengths), int(count))
                values = np.array([midpoints[n] for n in lengths])
                design = np.array([[1, n ** (-4/5), n ** (-7/5)] for n in lengths])
                coefficients, _, rank, _ = lstsq(design, values, lapack_driver="gelsy")
                self.assertEqual(rank, 3)
                residuals = values - design @ coefficients
                self.assertEqual(f"{coefficients[0]:.6f}", intercept)
                self.assertEqual(f"{np.sqrt(np.mean(residuals**2)):.2e}", rmse)

    def test_ranks_and_outward_bounds_from_unrounded_masses(self):
        archive = json.loads((REPO / "baseline/data/potts-derived/projector-response-enclosures.json")
                             .read_text(encoding="utf-8"))
        archived_tails = {entry["L"]: Fraction(rung["omitted_probability_interval"][1])
                          for entry in archive["sizes"] for rung in entry["rungs"]
                          if rung["nominal_N_eig"] == 256}
        receipts = {12: "06_L12", 13: "08_L13", 14: "10_L14"}
        for size, mid, low, high, _, _, printed_tail in read_csv(self.output / XV)[1:]:
            with self.subTest(size=size):
                length = int(size)
                path = HISTORICAL / (receipts[length] + "_receipt.json")
                payload = json.loads(path.read_text(encoding="utf-8"))
                p_min, p_max = map(Fraction, payload["ground_and_P2"]["P2_interval"])
                clusters = payload["rungs"]["256"]["clusters"]
                # Sort by the lower mass instead of using the generator's midpoint ranking.
                masses = sorted((tuple(map(Fraction, c["resolvent_r_interval"])) for c in clusters),
                                key=lambda bounds: bounds[0], reverse=True)
                first, second, *rest = masses
                tail = 1 - sum(bounds[0] for bounds in masses) / p_max
                self.assertGreater(first[0] / p_max, second[1] / p_min)
                self.assertGreater(second[0] / p_max, max(bounds[1] / p_min for bounds in rest))
                self.assertGreater(second[0] / p_max, tail)

                exact_low, exact_high = second[0] / first[1], second[1] / first[0]
                unit = Fraction(1, 10**12)
                self.assertLessEqual(Fraction(low), exact_low)
                self.assertLess(exact_low - Fraction(low), unit)
                self.assertGreaterEqual(Fraction(high), exact_high)
                self.assertLess(Fraction(high) - exact_high, unit)
                self.assertEqual(f"{(exact_low + exact_high) / 2:.12f}", mid)

                bound = Decimal(printed_tail)
                tail_unit = Fraction(Decimal(1).scaleb(bound.adjusted() - 3))
                for upper in (tail, archived_tails[length]):
                    self.assertLessEqual(upper, Fraction(bound))
                    self.assertLess(Fraction(bound) - upper, tail_unit)

    def test_ambiguous_ranks_are_rejected(self):
        for weights, tail, message in [
            ([(0.5, 0.7), (0.3, 0.5), (0.0, 0.1)], 0.1, "first two"),
            ([(0.6, 0.7), (0.3, 0.4), (0.0, 0.3)], 0.1, "retained level"),
            ([(0.6, 0.7), (0.3, 0.4), (0.0, 0.1)], 0.3, "omitted weight"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                check_top_two(12, weights, tail)

    def test_repeat_command_preserves_existing_output(self):
        before = {name: (self.output / name).read_bytes() for name in (IX, XV)}
        result = subprocess.run(self.command, cwd=REPO, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(self.output), result.stderr)
        for name, contents in before.items():
            self.assertEqual((self.output / name).read_bytes(), contents)


if __name__ == "__main__":
    unittest.main()
