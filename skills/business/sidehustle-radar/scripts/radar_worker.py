"""Run authorized RSS collection jobs in a separate operator process."""
import argparse
import ipaddress
import os
import socket
import time
from urllib.parse import urlsplit
import httpx
from radar import api_base
from radar_ops import enrich
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.feed_support import parse_feed, fetch_feed, allowed_feed

def request(c, method, path, data=None):
    response = c.request(method, path, json=data)
    response.raise_for_status()
    return response.json()

def run_one(c, fetch=fetch_feed, ai_client=None):
    claim = request(c, "POST", "/admin/collection/claim")
    job = claim.get("job")
    if not job:
        return None
    prefix = "/admin/collection/runs/" + str(claim["run_id"])
    token = claim["token"]
    failed = 0
    successes = 0
    error = ""
    try:
        rows = parse_feed(fetch(job["url"]), job["source_id"], job["limit"])
        if not rows:
            raise ValueError("No parsable RSS/Atom entries")
        if job["allow_ai"] and ai_client is None:
            raise RuntimeError("AI enabled but model not configured")
        for row in rows:
            # Only send source-approved title and summary to the model.
            try:
                body = {"token": token, "raw": row}
                if request(c, "POST", prefix+"/check", body)["unchanged"]:
                    successes += 1
                    continue
                processed = enrich(row, ai_client) if job["allow_ai"] else row
                request(c, "POST", prefix+"/ingest", {**body, "processed": processed})
                successes += 1
            except Exception as exc:
                failed += 1
                error = type(exc).__name__
        status = ("partial" if successes else "failed") if failed else "success"
    except Exception as exc:
        status, error = "failed", type(exc).__name__
    # Do not persist response bodies, credentials or URLs in logs.
    return request(c, "POST", prefix+"/finish", {"token": token, "status": status, "failed": failed, "error": error})

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--once", action="store_true", help="Process due jobs and exit")
    p.add_argument("--poll", type=int, default=30, choices=range(5, 301))
    a = p.parse_args()
    base = api_base(os.environ.get("RADAR_API_URL", "http://127.0.0.1:8000"))
    model = None
    try:
        if all(os.environ.get(k) for k in ("RADAR_LLM_BASE_URL", "RADAR_LLM_API_KEY", "RADAR_LLM_MODEL")):
            model = httpx.Client(base_url=api_base(os.environ["RADAR_LLM_BASE_URL"]), timeout=30,
                                 follow_redirects=False, headers={"Authorization": "Bearer "+os.environ["RADAR_LLM_API_KEY"]})
        with httpx.Client(base_url=base, timeout=15, follow_redirects=False,
                          headers={"Authorization":"Bearer "+os.environ["RADAR_ADMIN_TOKEN"]}) as c:
            had_failure = False
            while True:
                try:
                    request(c,"POST","/admin/workflow/pulse/rss",{"phase":"busy"})
                    result = run_one(c, ai_client=model)
                    request(c,"POST","/admin/workflow/pulse/rss",{"phase":"idle"})
                    if result:
                        print("run", result["id"], result["status"], "imported", result["imported"], "unchanged", result["unchanged"], "failed", result["failed"], flush=True)
                        had_failure |= result["status"] != "success"
                        continue
                    if a.once:
                        request(c,"POST","/admin/workflow/pulse/rss",{"phase":"stopped"})
                        return int(had_failure)
                except Exception as exc:
                    print("worker error:", type(exc).__name__, flush=True)
                    if a.once:
                        return 1
                time.sleep(a.poll)
    finally:
        if model:
            model.close()

if __name__ == "__main__":
    raise SystemExit(main())
