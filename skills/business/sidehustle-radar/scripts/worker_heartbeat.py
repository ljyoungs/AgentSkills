"""Report actual worker responses during long tasks and polling waits."""
import sys
import threading

import httpx


class WorkerHeartbeat:
    """A best-effort status channel; a heartbeat never asserts task success."""

    def __init__(self, base_url, token, name, *, interval=30, transport=None):
        if name not in {"rss", "radar"}:
            raise ValueError("Unknown worker")
        self.base_url, self.token, self.name = base_url, token, name
        self.interval = max(0.01, interval)
        self.transport = transport
        self._phase = "idle"
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name + "-heartbeat", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def set_phase(self, phase):
        if phase not in {"idle", "busy"}:
            raise ValueError("Unknown phase")
        with self._lock:
            self._phase = phase
        self._wake.set()

    def _run(self):
        with httpx.Client(base_url=self.base_url, timeout=5, follow_redirects=False,
                          trust_env=False, transport=self.transport,
                          headers={"Authorization": "Bearer " + self.token}) as client:
            while True:
                self._wake.clear()
                with self._lock:
                    phase = "stopped" if self._stop.is_set() else self._phase
                try:
                    client.post("/admin/workflow/pulse/" + self.name,
                                json={"phase": phase}).raise_for_status()
                except httpx.HTTPError as exc:
                    # Do not log credentials, response bodies or private URLs.
                    print(self.name, "heartbeat:", type(exc).__name__, file=sys.stderr, flush=True)
                if phase == "stopped":
                    return
                self._wake.wait(self.interval)

    def __exit__(self, *_):
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=6)
        # If the backend cannot receive the final pulse, its last-seen time expires.
