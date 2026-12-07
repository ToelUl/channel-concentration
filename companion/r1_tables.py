"""Reproduce the two R1 Potts fits and the three conditional rank ratios."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from contextlib import ExitStack
from decimal import Decimal, ROUND_CEILING, localcontext
from fractions import Fraction
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
FSS_INPUT = "baseline/data/figure-inputs/potts_outcome_aware_fss.csv"
HISTORICAL = (
    REPO / "baseline/producers/0.5.0.dev0/src/cc_repro/_resources/historical/cc215"
)
ANALYSIS = REPO / "baseline/software/src/cc_repro/_resources/original/scripts/analysis"

# Use the same public postprocessors as the numerical baseline.
sys.path.insert(0, str(ANALYSIS))
from derive_potts_theory_guided_7over5 import fit_free_intercept
from derive_projector_response_enclosures import load_sources, ranked_rows


def potts_fits():
    """Fit Table V's full-precision midpoints at every integer size in each window."""
    manifest = json.loads((HERE / "INPUTS.json").read_text(encoding="utf-8"))
    record, = (row for row in manifest["files"] if row["public_path"] == FSS_INPUT)
    path = REPO / FSS_INPUT
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"Potts finite-size input hash mismatch: {path.name}")
    rows = sorted(
        (row for row in csv.DictReader(data.decode("utf-8").splitlines())
         if row["primary_fit"] == "True"),
        key=lambda row: int(row["L"]),
    )
    sizes = np.array([int(row["L"]) for row in rows], dtype=float)
    midpoints = np.array([float(row["midpoint"]) for row in rows])
    if not np.array_equal(sizes, np.arange(6, 15)) or not np.all(np.isfinite(midpoints)):
        raise ValueError("Expected the nine finite Potts midpoints for L=6 through 14")

    results = []
    for first_size in (6, 10):
        keep = sizes >= first_size
        fit = fit_free_intercept(sizes[keep], midpoints[keep], (4 / 5, 7 / 5))
        results.append((
            "c+a*L^(-4/5)+b*L^(-7/5)", first_size, 14, int(keep.sum()),
            f"{fit['intercept']:.6f}", f"{fit['rmse']:.2e}",
        ))
    return results


def check_top_two(size, weights, omitted_upper):
    """Certify both ranks under the spectral assumptions of the archived bounds."""
    first, second, *others = weights
    if first[0] <= second[1]:
        raise ValueError(f"L={size}: the first two weight intervals overlap")
    if any(upper >= second[0] for _, upper in others):
        raise ValueError(f"L={size}: another retained level can reach rank two")
    if omitted_upper >= second[0]:
        raise ValueError(f"L={size}: the omitted weight can reach rank two")


def potts_ratio(payload):
    size = payload["L"]
    ranked = ranked_rows(payload, "256")
    rows = ranked["rows"]
    tail = Decimal.from_float(ranked["mass"]["omitted_probability_interval"][1])
    check_top_two(size, [row["projector_weight_interval"] for row in rows], tail)

    first_lo, first_hi = map(Fraction, rows[0]["r_interval"])
    second_lo, second_hi = map(Fraction, rows[1]["r_interval"])
    lower, upper = second_lo / first_hi, second_hi / first_lo
    midpoint = (lower + upper) / 2

    # Integer floor/ceiling keep the printed endpoints outward even at a decimal boundary.
    scale = 10**12
    printed_lower = Decimal(math.floor(lower * scale)).scaleb(-12)
    printed_upper = Decimal(math.ceil(upper * scale)).scaleb(-12)
    with localcontext() as context:
        context.prec = 60
        odd_ratio = Decimal(3) ** (-Decimal(12) / 5)
        odd_difference = Decimal(midpoint.numerator) / Decimal(midpoint.denominator) - odd_ratio
        tail_unit = Decimal(1).scaleb(tail.adjusted() - 3)
        printed_tail = tail.quantize(tail_unit, rounding=ROUND_CEILING)
    return (
        size, f"{midpoint:.12f}", f"{printed_lower:.12f}", f"{printed_upper:.12f}",
        f"{midpoint - Fraction(64, 1225):+.9f}", f"{odd_difference:+.9f}", f"{printed_tail:.3e}",
    )


def calculate_tables():
    fits = potts_fits()
    payloads, _ = load_sources(HISTORICAL)
    ratios = [potts_ratio(payload) for payload in sorted(payloads, key=lambda p: p["L"])]
    return (
        ("table_ix_potts_two_power_fits.csv",
         ("fit_form", "L_min", "L_max", "n_sizes", "intercept", "rmse"), fits),
        ("table_xv_potts_r21.csv",
         ("L", "r21", "r21_lower", "r21_upper", "delta_cft", "delta_odd", "omitted_weight_upper"),
         ratios),
    )


def write_tables(directory, tables):
    """Publish the pair in a newly created directory, rolling back partial writes."""
    with ExitStack() as rollback:
        rollback.callback(directory.rmdir)
        for filename, header, rows in tables:
            path = directory / filename
            with path.open("x", newline="", encoding="utf-8") as stream:
                rollback.callback(path.unlink)
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(header)
                writer.writerows(rows)
        rollback.pop_all()
