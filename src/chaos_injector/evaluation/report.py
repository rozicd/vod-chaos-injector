import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path


def load_rows(path: str) -> list[dict]:
    rows = []
    for line in Path(path).read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            if "variant" in row:  # skip trial-error markers
                rows.append(row)
    return rows


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def _mean_tokens(rows: list[dict], key: str) -> int | None:
    values = [r[key] for r in rows if r.get(key) is not None]
    return round(statistics.mean(values)) if values else None


def summarize(rows: list[dict], by_scenario: bool = False) -> list[dict]:
    """Aggregate per variant (and per scenario if asked).

    `localization_accuracy` counts an undetected trial as a miss (the agent
    never answered); `hit_rate_when_detected` excludes them. Investigations
    that ended in `error` (e.g. the LLM was unreachable) are an invalid
    measurement, not an agent failure: they're counted in `errors` and left out
    of every other column. Detection time ignores stale alerts (already firing
    before injection)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        # Rows from before detectors could be chosen were all rule-based.
        groups[(r["scenario_id"] if by_scenario else "ALL", r.get("detector", "rules"), r["variant"])].append(r)
    out = []
    for (scenario, detector, variant), all_rs in sorted(groups.items()):
        rs = [r for r in all_rs if r.get("status") != "error"]
        errors = len(all_rs) - len(rs)
        detected = [r for r in rs if r["detected"]]
        out.append(
            {
                "scenario": scenario,
                "detector": detector,
                "variant": variant,
                "trials": len(rs),
                "errors": errors,
                "detected": len(detected),
                # Answers produced by the agent's extra no-tools call after it hit
                # the round limit — still scored, but worth knowing how many.
                "forced": sum(1 for r in detected if r.get("forced_conclusion")),
                "localization_accuracy": round(sum(r["hit"] for r in rs) / len(rs), 2) if rs else None,
                "hit_rate_when_detected": round(sum(r["hit"] for r in detected) / len(detected), 2) if detected else None,
                "median_time_to_detect_s": _median(
                    [r["time_to_detect_s"] for r in detected if r["time_to_detect_s"] is not None and not r["stale_alert"]]
                ),
                "median_time_to_conclusion_s": _median(
                    [r["time_to_conclusion_s"] for r in detected if r["time_to_conclusion_s"] is not None]
                ),
                "median_investigation_s": _median(
                    [r["investigation_duration_s"] for r in detected if r.get("investigation_duration_s") is not None]
                ),
                "mean_tool_calls": round(statistics.mean(r["tool_calls"] for r in detected), 1) if detected else None,
                # Per investigation; with cache_read this shows what a run actually costs.
                "mean_input_tokens": _mean_tokens(detected, "input_tokens"),
                "mean_cache_read_tokens": _mean_tokens(detected, "cache_read_tokens"),
                "mean_output_tokens": _mean_tokens(detected, "output_tokens"),
            }
        )
    return out


def format_table(summary: list[dict]) -> str:
    if not summary:
        return "no results"
    cols = list(summary[0])
    widths = {c: max(len(c), *(len(str(r[c])) for r in summary)) for c in cols}
    lines = ["  ".join(c.ljust(widths[c]) for c in cols)]
    lines += ["  ".join(str(r[c]).ljust(widths[c]) for c in cols) for r in summary]
    return "\n".join(lines)


def export_csv(rows: list[dict], path: str) -> None:
    if not rows:
        return
    cols = [c for c in rows[0]]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({**r, "tool_names": ",".join(r["tool_names"])})
