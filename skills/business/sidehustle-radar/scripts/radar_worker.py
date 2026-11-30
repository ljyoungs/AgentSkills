"""Run authorized RSS collection jobs in a separate operator process."""
import argparse
import ipaddress
import os
import socket
import time
from urllib.parse import urlsplit
import httpx
from radar import api_base
from radar_ops import parse_feed, enrich

def allowed_feed(url):
    p = urlsplit(url)
    allowed = {x.strip().lower() for x in os.environ.get("RADAR_FEED_HOSTS", "").split(",") if x.strip()}
    if p.scheme != "https" or p.hostname not in allowed or p.username or p.password or p.port not in (None, 443):
        raise ValueError("Feed host is not explicitly authorized")
    # Reject obvious private/local destinations. Deploy the worker with network
    # egress controls as well: DNS can change between this check and connection.
    ips = {ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)}
    if not ips or any(not ip.is_global for ip in ips):
        raise ValueError("Non-public feed destination")
    return url

def fetch_feed(url):
    payload = bytearray()
    started = time.monotonic()
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as c:
        with c.stream("GET", allowed_feed(url)) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                if time.monotonic()-started > 60:
                    raise TimeoutError("Feed time limit")
                payload.extend(chunk)
                if len(payload) > 5*1024*1024:
                    raise ValueError("Feed size limit")
    return bytes(payload)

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
                    result = run_one(c, ai_client=model)
                    if result:
                        print("run", result["id"], result["status"], "imported", result["imported"], "unchanged", result["unchanged"], "failed", result["failed"], flush=True)
                        had_failure |= result["status"] != "success"
                        continue
                    if a.once:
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
