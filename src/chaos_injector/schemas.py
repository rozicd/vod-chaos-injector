from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator


class FaultType(StrEnum):
    """Matches the five vod:FaultType labels seeded in knowledge-graph-service."""

    LATENCY = "Latency"
    ERROR_RATE = "ErrorRate"
    RESOURCE_EXHAUSTION = "ResourceExhaustion"
    CASCADING_FAILURE = "CascadingFailure"
    DEPENDENCY_TIMEOUT = "DependencyTimeout"


class Toxic(BaseModel):
    """One Toxiproxy toxic, in Toxiproxy's own vocabulary (type/stream/attributes)."""

    name: str
    type: str
    stream: str = "downstream"
    toxicity: float = 1.0
    attributes: dict[str, Any] = Field(default_factory=dict)


class ToxiproxyFault(BaseModel):
    """Network fault: one toxic on a proxy declared in vod-infra's toxiproxy.json."""

    kind: Literal["toxiproxy"] = "toxiproxy"
    proxy: str
    toxic: Toxic


class DockerFault(BaseModel):
    """Container fault, applied through the Docker API.

    `target` is a docker-compose *service* name; only containers carrying the
    `chaos.target=true` label can be touched (see clients/docker.py).
    Reverting `limit` resets the container to unlimited CPU/memory, which is
    the baseline in vod-infra's compose file.
    """

    kind: Literal["docker"] = "docker"
    target: str
    action: Literal["stop", "kill", "pause", "limit"]
    # `limit` only: CPU cores (e.g. 0.25) and/or a memory cap (e.g. "128m").
    cpus: float | None = Field(default=None, gt=0)
    memory: str | None = None

    @model_validator(mode="after")
    def _limit_needs_a_limit(self) -> "DockerFault":
        if self.action == "limit" and self.cpus is None and self.memory is None:
            raise ValueError("action 'limit' needs cpus and/or memory")
        if self.action != "limit" and (self.cpus is not None or self.memory is not None):
            raise ValueError("cpus/memory only apply to action 'limit'")
        return self


Fault = Annotated[ToxiproxyFault | DockerFault, Field(discriminator="kind")]


class Scenario(BaseModel):
    id: str
    name: str
    description: str
    fault_type: FaultType
    # The component that is the true root cause, as a vod:Service local name
    # (so it can be written to the knowledge graph's `caused_by` as-is).
    ground_truth_service: str
    ground_truth_description: str
    # What the agent should be able to observe — used by the evaluation to
    # judge explanations, never shown to the agent.
    expected_symptoms: list[str] = Field(default_factory=list)
    duration_seconds: float
    # Set (with the reason) when the fault produces no symptom the generic alert
    # rules can see, so no investigation would ever start. `chaos-eval --scenarios
    # all` skips these; they still run through the injector API and can be named
    # explicitly.
    exclude_from_evaluation: str | None = None
    # Applied in order, reverted in reverse order.
    faults: list[Fault] = Field(min_length=1)


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    ABORTED = "aborted"
    FAILED = "failed"


class Run(BaseModel):
    """A scenario execution, folded together from the ground-truth log's events."""

    run_id: str
    scenario_id: str
    fault_type: FaultType
    ground_truth_service: str
    ground_truth_description: str
    parameters: dict[str, Any]
    status: RunStatus
    injected_at: datetime | None = None
    reverted_at: datetime | None = None
    error: str | None = None
