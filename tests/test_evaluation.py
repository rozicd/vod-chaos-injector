import json

import httpx
import pytest
import respx
from httpx import Response

from chaos_injector.evaluation import kg, report
from chaos_injector.evaluation.clients import EvaluationError
from chaos_injector.evaluation.config import EvalConfig
from chaos_injector.evaluation.scoring import score_variant
from chaos_injector.evaluation.trial import run_trial, wait_quiescent

SCENARIOS = [
    {"id": "a", "fault_type": "Latency", "ground_truth_service": "catalog-service", "expected_symptoms": ["slow"]},
    {"id": "b", "fault_type": "ErrorRate", "ground_truth_service": "catalog-service", "expected_symptoms": ["errors"]},
    {"id": "c", "fault_type": "Latency", "ground_truth_service": "localstack", "expected_symptoms": ["all slow"]},
]
INJECTED = "2026-10-05T10:00:00+00:00"


def investigation(kg_enabled, root_cause="catalog-service", **kw):
    return {
        "investigation_id": f"i-{kg_enabled}",
        "kg_enabled": kg_enabled,
        "alert_started_at": "2026-10-05T10:00:40+00:00",
        "started_at": "2026-10-05T10:01:10+00:00",
        "finished_at": "2026-10-05T10:02:00+00:00",
        "status": "concluded",
        "root_cause": root_cause,
        "answer": f"...\nROOT_CAUSE: {root_cause}",
        "tool_calls": [{"name": "query_metrics", "arguments": {}}, {"name": "search_logs", "arguments": {}}],
        "usage": {"input_tokens": 12000, "output_tokens": 900, "cache_read_tokens": 8000, "cache_creation_tokens": 3000},
        **kw,
    }


# ---- scoring

def test_score_hit_and_timings():
    row = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on", investigation=investigation(True))
    assert row["hit"] and row["detected"]
    assert row["time_to_detect_s"] == 40.0 and row["time_to_conclusion_s"] == 120.0
    assert row["investigation_duration_s"] is not None and row["investigation_duration_s"] <= 120.0
    assert row["tool_calls"] == 2 and row["tool_names"] == ["query_metrics", "search_logs"]
    assert row["stale_alert"] is False and row["rubric_score"] is None
    assert (row["input_tokens"], row["output_tokens"], row["cache_read_tokens"]) == (12000, 900, 8000)


def test_score_miss_and_missing_root_cause():
    miss = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_off", investigation=investigation(False, "sqs"))
    none = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_off", investigation=investigation(False, None))
    assert not miss["hit"] and not none["hit"]


def test_score_undetected_variant_is_a_miss():
    row = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on", investigation=None)
    assert row["detected"] is False and row["hit"] is False and row["time_to_detect_s"] is None


def test_alert_that_predates_injection_is_flagged_stale():
    inv = investigation(True, alert_started_at="2026-10-05T09:59:00+00:00")
    row = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on", investigation=inv)
    assert row["stale_alert"] is True and row["time_to_detect_s"] == -60.0


# ---- KG history modes

def test_history_modes_never_include_the_scenario_under_test():
    under = SCENARIOS[0]
    assert kg.history_scenarios(SCENARIOS, under, "none") == []
    assert [s["id"] for s in kg.history_scenarios(SCENARIOS, under, "leave-one-out")] == ["b", "c"]
    # sibling "b" shares the root cause, so the stricter mode drops it too
    assert [s["id"] for s in kg.history_scenarios(SCENARIOS, under, "leave-cause-out")] == ["c"]
    with pytest.raises(ValueError):
        kg.history_scenarios(SCENARIOS, under, "bogus")


# ---- report

def rows_for_report():
    def r(variant, hit, detected=True, ttd=40.0, ttc=120.0, tools=2, scenario="a", stale=False):
        return {"scenario_id": scenario, "variant": variant, "hit": hit, "detected": detected,
                "time_to_detect_s": ttd, "time_to_conclusion_s": ttc, "tool_calls": tools, "stale_alert": stale}
    return [
        r("kg_on", True), r("kg_on", True, ttd=60.0), r("kg_on", False, detected=False, ttd=None, ttc=None, tools=None),
        r("kg_off", True), r("kg_off", False),
    ]


def test_summary_counts_undetected_as_miss_and_ignores_stale_detection_times():
    rows = rows_for_report()
    rows.append({**rows[0], "variant": "kg_off", "stale_alert": True, "time_to_detect_s": -50.0, "hit": True})
    s = {x["variant"]: x for x in report.summarize(rows)}
    assert s["kg_on"]["trials"] == 3 and s["kg_on"]["detected"] == 2
    assert s["kg_on"]["localization_accuracy"] == 0.67  # 2 hits / 3 trials, undetected = miss
    assert s["kg_on"]["hit_rate_when_detected"] == 1.0
    assert s["kg_on"]["median_time_to_detect_s"] == 50.0
    assert s["kg_off"]["median_time_to_detect_s"] == 40.0  # the stale -50 is excluded
    assert "kg_on" in report.format_table(report.summarize(rows))


def test_load_rows_skips_trial_error_markers(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text(json.dumps({"trial_error": "boom", "scenario_id": "a"}) + "\n" + json.dumps(rows_for_report()[0]) + "\n")
    assert len(report.load_rows(str(p))) == 1


# ---- trial orchestration (all services mocked)

@pytest.fixture
def cfg():
    return EvalConfig(baseline_seconds=0, settle_seconds=0, poll_interval_seconds=0,
                      detect_timeout_seconds=2, quiesce_timeout_seconds=2, workload_enabled=False)


def mock_quiet_stack(cfg, mock):
    mock.get(f"{cfg.alertmanager_url}/api/v2/alerts").mock(return_value=Response(200, json=[]))
    mock.get(f"{cfg.injector_url}/runs").mock(return_value=Response(200, json=[]))
    mock.get(f"{cfg.agent_url}/alerts/state").mock(return_value=Response(200, json={"incident_open": False}))
    mock.delete(f"{cfg.kg_url}/incidents").mock(return_value=Response(200, json={"deleted": 0}))
    return mock.post(f"{cfg.kg_url}/incidents").mock(return_value=Response(201, json={}))


@respx.mock
def test_trial_scores_both_variants_and_always_aborts(cfg):
    seed_route = mock_quiet_stack(cfg, respx)
    respx.post(f"{cfg.injector_url}/scenarios/a/run").mock(return_value=Response(202, json={"run_id": "r1"}))
    respx.get(f"{cfg.injector_url}/runs/r1").mock(
        return_value=Response(200, json={"run_id": "r1", "status": "running", "injected_at": INJECTED})
    )
    respx.get(f"{cfg.agent_url}/investigations").mock(
        return_value=Response(200, json=[investigation(False, "sqs"), investigation(True)])
    )
    abort = respx.post(f"{cfg.injector_url}/runs/r1/abort").mock(return_value=Response(202, json={}))

    rows = run_trial(cfg, SCENARIOS, SCENARIOS[0], repeat=1, sleep=lambda s: None)

    by_variant = {r["variant"]: r for r in rows}
    assert by_variant["kg_on"]["hit"] is True and by_variant["kg_off"]["hit"] is False
    assert {r["trial_id"] for r in rows} == {rows[0]["trial_id"]}
    assert all(r["injection_run_id"] == "r1" and r["injected_at"] == INJECTED for r in rows)
    assert abort.called
    # leave-one-out: scenario "a" is excluded, "b" and "c" seeded
    seeded = [json.loads(c.request.content)["incident_id"] for c in seed_route.calls]
    assert sorted(seeded) == ["hist-b", "hist-c"] and rows[0]["kg_incidents_seeded"] == 2


@respx.mock
def test_trial_marks_missing_variant_undetected_after_timeout(cfg):
    cfg.detect_timeout_seconds = 0
    mock_quiet_stack(cfg, respx)
    respx.post(f"{cfg.injector_url}/scenarios/a/run").mock(return_value=Response(202, json={"run_id": "r1"}))
    respx.get(f"{cfg.injector_url}/runs/r1").mock(
        return_value=Response(200, json={"status": "running", "injected_at": INJECTED})
    )
    respx.get(f"{cfg.agent_url}/investigations").mock(return_value=Response(200, json=[investigation(True)]))
    respx.post(f"{cfg.injector_url}/runs/r1/abort").mock(return_value=Response(202, json={}))

    rows = {r["variant"]: r for r in run_trial(cfg, SCENARIOS, SCENARIOS[0], 1, sleep=lambda s: None)}
    assert rows["kg_on"]["detected"] and not rows["kg_off"]["detected"]


@respx.mock
def test_failed_injection_aborts_and_raises(cfg):
    mock_quiet_stack(cfg, respx)
    respx.post(f"{cfg.injector_url}/scenarios/a/run").mock(return_value=Response(202, json={"run_id": "r1"}))
    respx.get(f"{cfg.injector_url}/runs/r1").mock(
        return_value=Response(200, json={"status": "failed", "injected_at": None, "error": "no such container"})
    )
    abort = respx.post(f"{cfg.injector_url}/runs/r1/abort").mock(return_value=Response(404, json={}))
    with pytest.raises(EvaluationError, match="no such container"):
        run_trial(cfg, SCENARIOS, SCENARIOS[0], 1, sleep=lambda s: None)
    assert abort.called


@respx.mock
def test_wait_quiescent_times_out_while_an_incident_stays_open(cfg):
    cfg.quiesce_timeout_seconds = 0
    respx.get(f"{cfg.alertmanager_url}/api/v2/alerts").mock(return_value=Response(200, json=[]))
    respx.get(f"{cfg.injector_url}/runs").mock(return_value=Response(200, json=[]))
    respx.get(f"{cfg.agent_url}/alerts/state").mock(return_value=Response(200, json={"incident_open": True}))
    with pytest.raises(EvaluationError, match="quiet"):
        wait_quiescent(cfg, sleep=lambda s: None)


def test_errored_investigations_are_excluded_not_counted_as_misses():
    rows = rows_for_report()
    rows.append({**rows[0], "variant": "kg_on", "status": "error", "hit": False, "root_cause": None})
    s = {x["variant"]: x for x in report.summarize(rows)}
    assert s["kg_on"]["errors"] == 1 and s["kg_on"]["trials"] == 3  # error row not in trials
    assert s["kg_on"]["localization_accuracy"] == 0.67
    only_errors = [{**rows[0], "status": "error"}]
    assert report.summarize(only_errors)[0]["localization_accuracy"] is None


def test_summary_reports_mean_tokens_per_investigation():
    rows = rows_for_report()
    for r, (i, o) in zip(rows, [(10000, 500), (20000, 700), (0, 0), (5000, 300), (7000, 300)]):
        r.update(input_tokens=i, output_tokens=o, cache_read_tokens=0)
    s = {x["variant"]: x for x in report.summarize(rows)}
    assert s["kg_on"]["mean_input_tokens"] == 15000  # undetected row (no investigation) excluded
    assert s["kg_off"]["mean_output_tokens"] == 300


def test_forced_conclusions_are_flagged_in_rows_and_counted_in_the_summary():
    forced = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on",
                           investigation=investigation(True, forced_conclusion=True))
    normal = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on", investigation=investigation(True))
    assert forced["forced_conclusion"] is True and normal["forced_conclusion"] is False
    rows = [{**forced, "scenario_id": "a"}, {**normal, "scenario_id": "a"}]
    assert report.summarize(rows)[0]["forced"] == 1


def test_worker_answer_is_credited_to_the_owning_service():
    scenario = {**SCENARIOS[0], "ground_truth_service": "catalog-service"}
    for answer, expected in (("catalog-service-transcoding-worker", True), ("catalog-service-worker", True),
                             ("Catalog-Service", True), ("transcoding-service-worker", False), ("none", False)):
        inv = {**investigation(True), "root_cause": answer}
        row = score_variant(scenario=scenario, injected_at=INJECTED, variant="kg_on", investigation=inv)
        assert row["hit"] is expected, answer
        assert row["root_cause"] == answer  # the raw answer is kept


# ---- detector dimension

def test_rows_record_the_detector_and_what_triggered_the_investigation():
    inv = {**investigation(True), "trigger": "polling"}
    row = score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on", investigation=inv)
    assert row["trigger"] == "polling"
    assert score_variant(scenario=SCENARIOS[0], injected_at=INJECTED, variant="kg_on", investigation=None)["trigger"] is None


def test_summary_separates_detectors_and_treats_old_rows_as_rule_based():
    base = rows_for_report()[0]
    old = {k: v for k, v in base.items() if k != "detector"}  # a row from before detectors existed
    polling = {**base, "detector": "polling", "time_to_detect_s": 20.0}
    summary = report.summarize([old, polling])
    by_detector = {s["detector"]: s for s in summary if s["variant"] == base["variant"]}
    assert set(by_detector) == {"rules", "polling"}
    assert by_detector["polling"]["median_time_to_detect_s"] == 20.0


@respx.mock
def test_trial_rows_carry_the_configured_detector(cfg):
    cfg.detector = "polling"
    with respx.mock(assert_all_called=False) as mock:
        mock_quiet_stack(cfg, mock)
        mock.post(f"{cfg.injector_url}/scenarios/{SCENARIOS[0]['id']}/run").mock(
            return_value=Response(202, json={"run_id": "r1"}))
        mock.get(f"{cfg.injector_url}/runs/r1").mock(
            return_value=Response(200, json={"status": "running", "injected_at": INJECTED}))
        mock.post(f"{cfg.injector_url}/runs/r1/abort").mock(return_value=Response(200, json={}))
        mock.get(f"{cfg.agent_url}/investigations").mock(return_value=Response(200, json=[]))
        rows = run_trial(cfg, SCENARIOS, SCENARIOS[0], 1, sleep=lambda s: None)
    assert {r["detector"] for r in rows} == {"polling"}


def test_set_detector_explains_an_agent_without_the_endpoint(cfg):
    from chaos_injector.evaluation import clients
    from chaos_injector.evaluation.clients import EvaluationError

    with respx.mock() as mock:
        mock.get(f"{cfg.agent_url}/detector").mock(return_value=Response(404))
        with pytest.raises(EvaluationError, match="rebuild"):
            clients.get_detector(cfg)
