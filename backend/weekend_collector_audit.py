"""Weekly integrity audit for MP tender collector snapshots.

Does not bypass portal CAPTCHA or pretend that a cached count is a fresh portal count.
Saturday: verify latest successfully imported portal snapshot.
Sunday: create recovery queue for missing/incomplete details.
"""
import argparse,csv,json
from collections import Counter
from datetime import datetime,timezone,timedelta
from pathlib import Path

def rows(path):
    if not path.exists():return []
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))

def load(path):
    try:return json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError):return {}

def run(root,mode):
    now=datetime.now(timezone.utc)
    snapshot=load(root/"data/live_snapshot.json")
    audit=load(root/"data/collector_import.json")
    inventory=rows(root/"organisation_tenders.csv")
    details=rows(root/"all_tenders_org_detailed.csv")
    by_id={r.get("Tender ID"):r for r in details if r.get("Tender ID")}
    ids=[r.get("Tender ID") for r in inventory if r.get("Tender ID")]
    missing=sorted(set(ids)-set(by_id))
    incomplete=sorted(tid for tid in set(ids)&set(by_id)
        if (by_id[tid].get("Detail Extracted","").upper()!="YES" or
            any(not by_id[tid].get(f) or by_id[tid].get(f) in ("NA","—")
                for f in ("EMD Fee","Tender Fee","Processing Fee","Pincode"))))
    snap_time=snapshot.get("snapshot_at")
    try:
        timestamp=datetime.fromisoformat(snap_time.replace("Z","+00:00"))
        age_hours=round((now-timestamp).total_seconds()/3600,2)
    except (AttributeError,ValueError):age_hours=None
    duplicate_count=len(ids)-len(set(ids))
    portal_count=snapshot.get("portal_tender_count")
    verified=bool(snapshot.get("verified")) and age_hours is not None and age_hours<=48 and (
        portal_count==len(ids)==len(set(ids)) and duplicate_count==0)
    report={
        "checked_at":now.isoformat(),"mode":mode,"snapshot_at":snap_time,
        "snapshot_age_hours":age_hours,"snapshot_verified_and_fresh":verified,
        "portal_count_from_last_verified_snapshot":portal_count,
        "copied_rows":len(ids),"unique_ids":len(set(ids)),"duplicates":duplicate_count,
        "missing_master_ids":len(missing),"incomplete_details":len(incomplete),
        "last_collector_import_verified":audit.get("verified"),
        "calendar_differences":audit.get("calendar_differences",{}),
        "note":"Cached snapshot audit only. No live portal CAPTCHA or fresh portal count was checked."
    }
    out=root/"data/weekly_collector_audit.json"
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    if mode=="recovery":
        queue={"created_at":now.isoformat(),"based_on_snapshot":snap_time,
            "missing_ids":missing,"incomplete_ids":incomplete,
            "requires_human_captcha_if_portal_prompts":True}
        (root/"data/weekly_recovery_queue.json").write_text(json.dumps(queue,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False))
    return 0 if verified else 2

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--mode",choices=["verify","recovery"],required=True)
    a=p.parse_args()
    raise SystemExit(run(a.root,a.mode))
