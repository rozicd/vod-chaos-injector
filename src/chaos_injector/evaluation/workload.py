"""Background traffic during a trial.

Several faults only show up under load (CPU caps, the transcoding-worker
faults), and rate-based alerts need requests to measure. The same workload runs
for every scenario — deliberately not tuned per scenario, so it can't make one
scenario easier to detect than another. Failures here are expected (that is the
fault working) and are ignored.
"""

import threading
from importlib import resources

import httpx

from chaos_injector.evaluation.config import EvalConfig


class Workload:
    def __init__(self, cfg: EvalConfig):
        self._cfg = cfg
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if not self._cfg.workload_enabled:
            return
        self._stop.clear()
        for target in (self._reads, self._uploads):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=15)
        self._threads.clear()

    def _reads(self) -> None:
        interval = 1.0 / self._cfg.playback_rps
        urls = [
            f"{self._cfg.delivery_url}/content/workload-probe/playback",  # delivery -> catalog -> dynamodb
            f"{self._cfg.catalog_url}/catalog",
        ]
        i = 0
        with httpx.Client(timeout=8.0) as c:
            while not self._stop.is_set():
                try:
                    c.get(urls[i % len(urls)])
                except httpx.HTTPError:
                    pass
                i += 1
                self._stop.wait(interval)

    def _uploads(self) -> None:
        video = resources.files("chaos_injector.evaluation").joinpath("assets/test.mp4").read_bytes()
        with httpx.Client(timeout=20.0) as c:
            while not self._stop.is_set():
                try:
                    c.post(
                        f"{self._cfg.upload_url}/uploads",
                        data={"title": "eval-workload", "tags": "eval"},
                        files={"content_file": ("eval.mp4", video, "video/mp4")},
                    )
                except httpx.HTTPError:
                    pass
                self._stop.wait(self._cfg.upload_every_seconds)
