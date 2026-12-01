"""Poll due public radar rules. Only explicitly enabled authorized rules run."""
import os
import time
import httpx
from radar import api_base
from worker_heartbeat import WorkerHeartbeat

def main():
    base=api_base(os.environ.get("RADAR_API_URL","http://127.0.0.1:8000"))
    token=os.environ["RADAR_ADMIN_TOKEN"]
    with httpx.Client(base_url=base,headers={"Authorization":"Bearer "+token},
                      timeout=180,follow_redirects=False,trust_env=False) as c, \
            WorkerHeartbeat(base,token,"radar") as heartbeat:
        while True:
            try:
                r=c.get("/admin/radar/due");r.raise_for_status()
                for rule_id in r.json():
                    heartbeat.set_phase("busy")
                    try:
                        result=c.post("/admin/radar/rules/"+str(rule_id)+"/run")
                    finally:
                        heartbeat.set_phase("idle")
                    if result.is_success:
                        x=result.json()
                        print("radar",rule_id,x["status"],"new",x["imported"],flush=True)
                    else:
                        print("radar",rule_id,"HTTP",result.status_code,flush=True)
            except (httpx.HTTPError,ValueError) as exc:
                print("radar poll",type(exc).__name__,flush=True)
            time.sleep(60)

if __name__=="__main__":
    main()
