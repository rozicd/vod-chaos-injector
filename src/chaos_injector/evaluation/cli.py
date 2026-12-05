import argparse
import json
import logging
import random
import sys
from datetime import datetime
from pathlib import Path

from chaos_injector.evaluation import clients, kg, report
from chaos_injector.evaluation.clients import EvaluationError
from chaos_injector.evaluation.config import EvalConfig
from chaos_injector.evaluation.trial import run_trial, wait_quiescent

# One investigation per variant is up to this many LLM calls (agent's
# max_tool_iterations default) — only used for the cost warning.
_MAX_LLM_CALLS_PER_INVESTIGATION = 8


def _run(args: argparse.Namespace) -> int:
    cfg = EvalConfig(
        injector_url=args.injector_url,
        agent_url=args.agent_url,
        kg_url=args.kg_url,
        alertmanager_url=args.alertmanager_url,
        variants=[v.strip() for v in args.variants.split(",")],
        detector=args.detector,
        kg_history=args.kg_history,
        baseline_seconds=args.baseline_seconds,
        detect_timeout_seconds=args.detect_timeout,
        workload_enabled=not args.no_workload,
    )
    if args.settle_seconds is not None:
        cfg.settle_seconds = args.settle_seconds
    clients.check_ready(cfg)
    scenarios = clients.list_scenarios(cfg)
    by_id = {s["id"]: s for s in scenarios}
    if args.scenarios == "all":
        ids = [i for i, s in by_id.items() if not s.get("exclude_from_evaluation")]
        for i, s in by_id.items():
            if s.get("exclude_from_evaluation"):
                print(f"skipping {i}: {s['exclude_from_evaluation']}")
    else:
        ids = [s.strip() for s in args.scenarios.split(",")]
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        print(f"unknown scenarios: {unknown}\navailable: {sorted(by_id)}", file=sys.stderr)
        return 2

    trials = [(by_id[i], r) for i in ids for r in range(1, args.repeats + 1)]
    seed = args.seed if args.seed is not None else random.randrange(1 << 30)
    if not args.no_shuffle:
        random.Random(seed).shuffle(trials)  # avoids order effects between scenarios
    investigations = len(trials) * len(cfg.variants)
    print(
        f"{len(trials)} trials x {len(cfg.variants)} variants = {investigations} investigations "
        f"(up to {investigations * _MAX_LLM_CALLS_PER_INVESTIGATION} LLM calls), kg_history={cfg.kg_history}, "
        f"detector={cfg.detector}, shuffle seed={seed}\n"
        "This resets the knowledge graph's incident store before every trial."
    )
    if not args.yes and input("Proceed? [y/N] ").strip().lower() != "y":
        return 1

    out = Path(args.out or f"results/eval-{datetime.now():%Y%m%d-%H%M%S}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"writing {out}")
    previous_mode = clients.get_detector(cfg)["mode"]
    clients.set_detector(cfg, cfg.detector)
    print(f"agent detector mode: {previous_mode} -> {cfg.detector}")
    try:
        return _run_trials(cfg, scenarios, trials, out)
    finally:
        clients.set_detector(cfg, previous_mode)  # leave the agent as we found it


def _run_trials(cfg: EvalConfig, scenarios: list[dict], trials: list, out: Path) -> int:
    for n, (scenario, repeat) in enumerate(trials, 1):
        print(f"[{n}/{len(trials)}] {scenario['id']} (repeat {repeat}) ...", flush=True)
        try:
            rows = run_trial(cfg, scenarios, scenario, repeat)
        except EvaluationError as exc:
            # The stack can't be trusted after this; record and stop rather
            # than produce rows from a broken environment.
            with out.open("a") as f:
                f.write(json.dumps({"trial_error": str(exc), "scenario_id": scenario["id"], "repeat": repeat}) + "\n")
            print(f"  trial failed: {exc}", file=sys.stderr)
            return 1
        with out.open("a") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        for r in rows:
            if r["status"] == "error":
                print(f"  WARNING: {r['variant']} investigation errored (LLM unavailable?) — row is excluded from accuracy")
            print(
                f"  {r['variant']}: detected={r['detected']} root_cause={r['root_cause']} "
                f"hit={r['hit']} ttd={r['time_to_detect_s']}s tool_calls={r['tool_calls']}"
            )
    wait_quiescent(cfg)
    kg.reset(cfg)  # don't leave the last trial's history behind for manual experiments
    print("done.\n" + report.format_table(report.summarize(report.load_rows(str(out)))))
    return 0


def _report(args: argparse.Namespace) -> int:
    rows = report.load_rows(args.file)
    print(report.format_table(report.summarize(rows, by_scenario=args.by_scenario)))
    if args.csv:
        report.export_csv(rows, args.csv)
        print(f"wrote {args.csv}")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request is just noise here
    parser = argparse.ArgumentParser(prog="chaos-eval", description="Run the RCA evaluation against the local stack.")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="inject scenarios and score the agent variants")
    run.add_argument("--scenarios", default="all", help="'all' or comma-separated scenario ids")
    run.add_argument("--repeats", type=int, default=1)
    run.add_argument("--variants", default="kg_off,kg_on", help="must match the agent's ALERT_INVESTIGATION_VARIANTS")
    run.add_argument(
        "--detector",
        choices=("rules", "polling", "both"),
        default="rules",
        help="what wakes the agent: Prometheus alert rules, its own polling detector, or either (default rules)",
    )
    run.add_argument(
        "--settle-seconds",
        type=float,
        help="extra quiet time between trials (default 20); raise it with --detector polling so the "
        "previous fault leaves the detector's baseline window",
    )
    run.add_argument("--kg-history", choices=kg.MODES, default="leave-one-out")
    run.add_argument("--out", help="results JSONL path (default results/eval-<timestamp>.jsonl)")
    run.add_argument("--baseline-seconds", type=float, default=30)
    run.add_argument("--detect-timeout", type=float, default=600)
    run.add_argument("--no-workload", action="store_true", help="don't generate background traffic")
    run.add_argument("--no-shuffle", action="store_true")
    run.add_argument("--seed", type=int)
    run.add_argument("--yes", action="store_true", help="skip the cost confirmation")
    for name, default in (
        ("injector-url", "http://localhost:8007"),
        ("agent-url", "http://localhost:8005"),
        ("kg-url", "http://localhost:8006"),
        ("alertmanager-url", "http://localhost:9093"),
    ):
        run.add_argument(f"--{name}", default=default)
    run.set_defaults(func=_run)

    rep = sub.add_parser("report", help="summarize a results file")
    rep.add_argument("file")
    rep.add_argument("--by-scenario", action="store_true")
    rep.add_argument("--csv", help="also export all rows to this CSV path")
    rep.set_defaults(func=_report)

    args = parser.parse_args()
    try:
        return args.func(args)
    except EvaluationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
