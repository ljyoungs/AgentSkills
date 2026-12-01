"""Launch a loopback-only development instance. Explicit --demo uses an isolated DB."""
import argparse
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
import httpx

PACKAGE = Path(__file__).resolve().parents[1]

def load_token(folder):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "admin-token.txt"
    value = os.environ.get("RADAR_ADMIN_TOKEN", "")
    if not value:
        if not path.exists():
            # Exclusive creation; keep local secrets out of git.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(secrets.token_urlsafe(32))
        value = path.read_text(encoding="utf-8").strip()
    if len(value) < 24:
        raise ValueError("RADAR_ADMIN_TOKEN must be at least 24 characters")
    return value, path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--demo", action="store_true", help="Use separate synthetic demo database and resource directory")
    modes.add_argument("--starter", action="store_true", help="Use isolated local research database with real public-link editorial index")
    parser.add_argument("--worker", action="store_true", help="Start explicitly configured authorized RSS worker")
    parser.add_argument("--radar", action="store_true", help="Run explicitly enabled public radar rules")
    parser.add_argument("--collect", action="store_true", help="Start both authorized collection workers")
    args = parser.parse_args()
    if args.collect:
        args.worker=args.radar=True
    if not 1024 <= args.port <= 65535:
        parser.error("Use a port from 1024 to 65535")
    if args.demo and (args.worker or args.radar):
        parser.error("Demo mode never starts an external network worker")
    if args.worker and not os.environ.get("RADAR_FEED_HOSTS", "").strip():
        parser.error("Configure RADAR_FEED_HOSTS before starting worker")
    os.chdir(PACKAGE)
    folder = PACKAGE / ".radar-local" / ("demo" if args.demo else "research" if args.starter else "dev")
    token, path = load_token(folder)
    env = os.environ.copy()
    env["RADAR_ADMIN_TOKEN"] = token
    base = "http://127.0.0.1:" + str(args.port)
    env["RADAR_API_URL"] = base
    if args.starter:
        env["RADAR_LOCAL_RESEARCH"]="1"
        env["RADAR_DATABASE_URL"]="sqlite:///"+(folder/"radar-research.db").as_posix()
        env["RADAR_RESOURCE_DIR"]=str(folder/"resources")
    elif args.demo:
        env["RADAR_DISABLE_NETWORK"]="1"
        env["RADAR_DATABASE_URL"] = "sqlite:///" + (folder / "radar-demo.db").as_posix()
        env["RADAR_RESOURCE_DIR"] = str(folder / "resources")
    else:
        env.setdefault("RADAR_DATABASE_URL", "sqlite:///" + (folder / "radar-dev.db").as_posix())
        env.setdefault("RADAR_RESOURCE_DIR", str(folder / "resources"))
    env["PYTHONUNBUFFERED"] = "1"
    # Fail if a server already occupies the port: do not accidentally seed it.
    import socket
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", args.port))
        except OSError:
            parser.error("Port already in use; select another port")
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app:app",
                               "--host", "127.0.0.1", "--port", str(args.port)], env=env, cwd=PACKAGE)
    worker = None
    radar = None
    try:
        ready = False
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("Server exited during startup")
            try:
                with httpx.Client(timeout=1, trust_env=False) as c:
                    ready = c.get(base+"/health").status_code == 200
            except httpx.HTTPError:
                pass
            if ready:
                break
            time.sleep(.15)
        if not ready:
            raise RuntimeError("Backend did not become ready")
        if args.demo:
            from demo_seed import seed
            seed(base, token, folder)
        if args.starter:
            with httpx.Client(timeout=30,trust_env=False) as client:
                response=client.post(base+"/admin/starter/import",headers={"Authorization":"Bearer "+token},json={"local_publish":True})
                response.raise_for_status()
                print("Real-source editorial index:",response.json(),flush=True)
        if args.worker:
            worker = subprocess.Popen([sys.executable, "scripts/radar_worker.py"], env=env, cwd=PACKAGE)
        if args.radar:
            radar = subprocess.Popen([sys.executable, "scripts/public_radar_worker.py"], env=env, cwd=PACKAGE)
        print("\nUser website: " + base + "/", flush=True)
        print("Operator console: " + base + "/ops", flush=True)
        print("API documentation: " + base + "/docs", flush=True)
        print("Admin token: use RADAR_ADMIN_TOKEN if configured; otherwise read " + str(path), flush=True)
        if args.demo:
            print("DEMO ONLY: synthetic fixtures, separate database. User token file: " + str(folder/"demo-user-token.txt"), flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        while server.poll() is None:
            if worker is not None and worker.poll() is not None:
                raise RuntimeError("Collection worker exited")
            if radar is not None and radar.poll() is not None:
                raise RuntimeError("Public radar worker exited")
            time.sleep(.5)
    except KeyboardInterrupt:
        return 0
    finally:
        for proc in (radar, worker, server):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    return server.returncode or 0

if __name__ == "__main__":
    raise SystemExit(main())
