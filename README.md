# chaos-injector

Injects controlled faults (latency, errors, resource exhaustion, cascading failures) into the platform for evaluation, logging ground-truth injection times.

Scenarios live in `scenarios/*.yaml`; network faults are applied through Toxiproxy (see `vod-infra`). Run with the rest of the stack via `docker compose up` in `vod-infra`, then:

```
curl -X POST localhost:8007/scenarios/latency-delivery-catalog/run
curl localhost:8007/runs
```
