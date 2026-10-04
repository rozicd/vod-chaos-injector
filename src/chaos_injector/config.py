from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="", extra="ignore")

    service_name: str = "chaos-injector"
    environment: str = "local"

    # Toxiproxy admin API. The proxies themselves (listen/upstream) are
    # declared in vod-infra's toxiproxy.json, not created by this service —
    # this service only adds/removes toxics on them.
    toxiproxy_url: str = "http://toxiproxy:8474"
    toxiproxy_timeout_seconds: float = 5.0

    scenarios_dir: str = "scenarios"

    # Append-only JSONL log of injected/reverted events — the ground truth
    # the evaluation compares agent output and detection time against.
    ground_truth_path: str = "/app/state/ground-truth.jsonl"

    # OpenTelemetry
    otel_exporter_otlp_endpoint: str = "http://jaeger:4317"
    otel_metrics_port: int = 9464


settings = Settings()
