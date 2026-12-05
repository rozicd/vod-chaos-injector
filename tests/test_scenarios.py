from chaos_injector.services.scenarios import load_scenarios


def test_shipped_scenarios_load_and_use_valid_fault_types():
    scenarios = load_scenarios()
    assert "latency-delivery-catalog" in scenarios
    s = scenarios["latency-delivery-catalog"]
    assert s.fault_type.value == "Latency"
    assert s.faults[0].toxic.attributes["latency"] < 2000  # stays under delivery's catalog timeout


def test_shipped_scenarios_blame_a_known_service():
    # Must be vod:Service local names so ground truth can be written to the KG's `caused_by`.
    known = {
        "upload-service", "catalog-service", "transcoding-service",
        "delivery-service", "notification-service",
        "localstack", "s3", "dynamodb", "sqs", "sns",  # vod:InfrastructureComponent
    }
    for s in load_scenarios().values():
        assert s.ground_truth_service in known, s.id


def test_undetectable_scenarios_are_excluded_from_evaluation_with_a_reason():
    scenarios = load_scenarios()
    excluded = {i for i, s in scenarios.items() if s.exclude_from_evaluation}
    assert {"memory-limit-transcoding-worker", "cpu-throttle-transcoding-worker"} <= excluded
    assert all(
        scenarios[i].exclude_from_evaluation.startswith(("Not detectable", "Dropped from the evaluation set"))
        for i in excluded
    )
    assert {"pause-catalog-service", "stop-transcoding-worker"} <= excluded
    assert not {"cpu-throttle-localstack", "timeout-localstack"} & excluded
    assert len(excluded) < len(scenarios)  # the rest stay in the evaluation set
