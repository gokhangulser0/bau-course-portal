"""Letter grade estimate shown to students (off by default; turned on per course in Courses & Criteria).

BAU letter scale with its quality-point coefficients (A 4.00 ... F 0.00). Two ways to estimate, the same ideas the
BAU Grading Tool offers the instructor at the end of the term:
  * "fixed"  (criterion-referenced): the weighted average over the graded part (0-100) against fixed lower limits;
  * "tscore" (standard scores): T = 50 + 10 x (x - class mean) / class standard deviation, against lower limits
    for T. Used only when at least `min_class` students have a weighted average; otherwise the fixed limits apply.
The limits are editable per course; the defaults are a starting point, not BAU's official ranges, so they should
match what the course instructor uses. It is always presented as an estimate.
"""
from __future__ import annotations

import math

LETTERS = ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F"]
GPA = {"A": 4.00, "A-": 3.67, "B+": 3.33, "B": 3.00, "B-": 2.67, "C+": 2.33, "C": 2.00, "C-": 1.67,
       "D+": 1.33, "D": 1.00, "F": 0.00}
METHODS = {"fixed": "Fixed score ranges (criterion-referenced)", "tscore": "Class curve (T-score)"}
# lower limit of each letter (F = below the D limit)
DEFAULT_FIXED = {"A": 90, "A-": 85, "B+": 80, "B": 75, "B-": 70, "C+": 65, "C": 60, "C-": 55, "D+": 50, "D": 45}
DEFAULT_TSCORE = {"A": 70, "A-": 66, "B+": 62, "B": 58, "B-": 54, "C+": 50, "C": 46, "C-": 42, "D+": 38, "D": 34}
DEFAULT_MIN_CLASS = 10


def _limits(raw, default) -> dict:
    out = {}
    for k in LETTERS[:-1]:
        try:
            out[k] = float((raw or {}).get(k, default[k]))
        except (TypeError, ValueError):
            out[k] = float(default[k])
    return out


def normalise(p) -> dict:
    p = dict(p or {})
    method = p.get("method") if p.get("method") in METHODS else "fixed"
    try:
        min_class = max(2, int(p.get("min_class", DEFAULT_MIN_CLASS)))
    except (TypeError, ValueError):
        min_class = DEFAULT_MIN_CLASS
    return {"enabled": bool(p.get("enabled", False)), "method": method,
            "fixed": _limits(p.get("fixed"), DEFAULT_FIXED), "tscore": _limits(p.get("tscore"), DEFAULT_TSCORE),
            "min_class": min_class}


def validate(p: dict) -> list[str]:
    """Problems with the limits: each letter must need more than the next one."""
    msgs = []
    for key, name, lo, hi in (("fixed", "Fixed score ranges", 0, 100), ("tscore", "T-score limits", 0, 100)):
        lim = p[key]
        vals = [lim[k] for k in LETTERS[:-1]]
        if any(not lo <= v <= hi for v in vals):
            msgs.append(f"{name}: every limit must be between {lo} and {hi}.")
        if any(a <= b for a, b in zip(vals, vals[1:])):
            msgs.append(f"{name}: each letter must need a higher value than the letter below it "
                        f"(A > A- > ... > D).")
    return msgs


def letter_for(value: float, limits: dict) -> str:
    for k in LETTERS[:-1]:
        if value >= limits[k] - 1e-9:
            return k
    return "F"


def class_stats(values: list[float]) -> tuple[float, float, int] | None:
    """(mean, standard deviation, n) of the class's weighted averages; None when it cannot be used."""
    vals = [float(v) for v in values if v is not None and not math.isnan(float(v))]
    n = len(vals)
    if n < 2:
        return None
    mean = sum(vals) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1))
    return (mean, sd, n) if sd > 1e-9 else None


def estimate(score: float | None, policy: dict, stats: tuple[float, float, int] | None = None) -> dict | None:
    """{"letter", "gpa", "method", "value" (score or T), "next": (letter, value needed) or None,
        "gap": points of the weighted average still missing for the next letter, "fallback": bool}."""
    if score is None:
        return None
    p = normalise(policy)
    use_t = p["method"] == "tscore" and stats is not None and stats[2] >= p["min_class"]
    if use_t:
        mean, sd, _n = stats
        value = 50.0 + 10.0 * (score - mean) / sd
        limits = p["tscore"]
    else:
        value = float(score)
        limits = p["fixed"]
    letter = letter_for(value, limits)
    i = LETTERS.index(letter)
    nxt = None
    gap = None
    if i > 0:
        up = LETTERS[i - 1]
        need = limits[up]
        nxt = (up, need)
        # the weighted average that reaches the next limit (for T: need = 50 + 10 (x - mean) / sd)
        target = mean + (need - 50.0) * sd / 10.0 if use_t else need
        gap = max(0.0, target - float(score))
    return {"letter": letter, "gpa": GPA[letter], "method": "tscore" if use_t else "fixed", "value": value,
            "next": nxt, "gap": gap, "fallback": p["method"] == "tscore" and not use_t}
