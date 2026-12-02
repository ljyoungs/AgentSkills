"""Worker lifecycle evidence; local HTTP server and synthetic data only."""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "scripts"))
import start_local
from worker_heartbeat import WorkerHeartbeat


class HeartbeatTest(unittest.TestCase):
    def test_busy_pulses_continue_without_task_progress_and_stop_on_exit(self):
        phases = []
        busy_twice = threading.Event()

        def receive(request):
            self.assertEqual(request.url.path, "/admin/workflow/pulse/rss")
            phases.append(json.loads(request.content)["phase"])
            if phases.count("busy") >= 2:
                busy_twice.set()
            return httpx.Response(200, json={"recorded": True})

        with WorkerHeartbeat("http://127.0.0.1:8000", "synthetic-heartbeat-token", "rss",
                             interval=.02, transport=httpx.MockTransport(receive)) as heartbeat:
            heartbeat.set_phase("busy")
            self.assertTrue(busy_twice.wait(2), "A long task must still emit actual heartbeats")
        self.assertEqual(phases[-1], "stopped")

    def test_reporting_failure_recovers_without_exposing_credentials(self):
        calls = []
        recovered = threading.Event()

        def receive(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(503, text="private upstream error text")
            recovered.set()
            return httpx.Response(200, json={"recorded": True})

        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            with WorkerHeartbeat("http://127.0.0.1:8000", "synthetic-secret-do-not-log", "radar",
                                 interval=.02, transport=httpx.MockTransport(receive)):
                self.assertTrue(recovered.wait(2))
        self.assertIn("HTTPStatusError", errors.getvalue())
        self.assertNotIn("synthetic-secret-do-not-log", errors.getvalue())
        self.assertNotIn("private upstream error text", errors.getvalue())
        self.assertEqual(json.loads(calls[-1].content)["phase"], "stopped")

    def test_invalid_collect_configuration_has_no_startup_side_effects(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(start_local, "PACKAGE", Path(tmp)), \
                patch.object(sys, "argv", ["start_local.py", "--starter", "--collect"]), \
                patch.dict(os.environ, {"RADAR_FEED_HOSTS": ""}), \
                patch.object(start_local.subprocess, "Popen") as launch, \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                start_local.main()
            self.assertEqual(error.exception.code, 2)
            launch.assert_not_called()
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_real_idle_worker_once_reports_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            token = "synthetic-local-worker-admin-key"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            base = f"http://127.0.0.1:{port}"
            env = {k: v for k, v in os.environ.items() if not k.startswith("RADAR_")}
            env.update(RADAR_ADMIN_TOKEN=token, RADAR_API_URL=base,
                       RADAR_DATABASE_URL="sqlite:///" + (root / "test.db").as_posix(),
                       RADAR_RESOURCE_DIR=str(root / "resources"))
            server = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app:app",
                                       "--host", "127.0.0.1", "--port", str(port)],
                                      cwd=PACKAGE, env=env, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
            try:
                with httpx.Client(base_url=base, trust_env=False, timeout=1,
                                  headers={"Authorization": "Bearer " + token}) as client:
                    for _ in range(100):
                        try:
                            if client.get("/health").status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        self.assertIsNone(server.poll(), "Isolated server exited")
                        time.sleep(.1)
                    else:
                        self.fail("Isolated server did not start")
                    run = subprocess.run([sys.executable, "scripts/radar_worker.py", "--once"],
                                         cwd=PACKAGE, env=env, capture_output=True, text=True, timeout=15)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    services = client.get("/admin/workflow/overview").json()["services"]
                    rss = next(x for x in services if x["name"] == "rss")
                    self.assertEqual(rss["phase"], "stopped")
                    self.assertIsNotNone(rss["last_seen"])
                    self.assertNotEqual(rss["status"], "recent")
                    self.assertEqual(client.get("/admin/collection/runs").json(), [])
            finally:
                if os.name == "nt" and server.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(server.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                else:
                    server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    unittest.main()
