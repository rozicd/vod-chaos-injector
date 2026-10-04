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
