from dataclasses import dataclass, field


@dataclass
class EvalConfig:
    """Everything the runner needs to know. URLs default to the host-mapped
    ports of vod-infra's docker-compose.yml (the runner runs on the host, not
    in the compose network)."""

    injector_url: str = "http://localhost:8007"
    agent_url: str = "http://localhost:8005"
    kg_url: str = "http://localhost:8006"
    alertmanager_url: str = "http://localhost:9093"
    delivery_url: str = "http://localhost:8003"
    catalog_url: str = "http://localhost:8001"
    upload_url: str = "http://localhost:8000"

    # Which ablation variants the agent runs per alert. Must match the agent's
    # ALERT_INVESTIGATION_VARIANTS — the runner waits for exactly these.
    variants: list[str] = field(default_factory=lambda: ["kg_off", "kg_on"])
    # What wakes the agent: "rules" (Prometheus alerts), "polling" (its own
    # statistical detector) or "both". The runner sets it on the agent before
    # the first trial and restores the previous mode afterwards.
    detector: str = "rules"
    # none | leave-one-out | leave-cause-out — see evaluation/kg.py
    kg_history: str = "leave-one-out"

    # Normal traffic before injection, so rate-based alerts have a baseline.
    baseline_seconds: float = 30
    # Max time from injection to every variant having a finished investigation.
    detect_timeout_seconds: float = 600
    # Max wait for the stack to be quiet (no firing alerts, no open incident)
    # before a trial may start.
    quiesce_timeout_seconds: float = 600
    # Extra quiet time after alerts clear, so the next trial's baseline is clean.
    settle_seconds: float = 20

    poll_interval_seconds: float = 5
    workload_enabled: bool = True
    # Concurrent requests per second of read workload, and seconds between uploads.
    playback_rps: float = 2.0
    upload_every_seconds: float = 20.0
