import csv, json, re
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))

def clean(v):
    return re.sub(r"\s+", " ", str(v or "")).strip()

def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def parse_dt(v):
    s=clean(v)
    for fmt in ("%d/%b/%Y %I:%M %p","%d-%b-%Y %I:%M %p","%d/%m/%Y %I:%M %p",
                "%d-%m-%Y %I:%M %p","%d/%b/%Y %H:%M","%d-%b-%Y %H:%M",
                "%d/%m/%Y %H:%M","%d-%m-%Y %H:%M","%d/%b/%Y","%d-%b-%Y",
                "%d/%m/%Y","%d-%m-%Y"):
        try:
            return datetime.strptime(s,fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    return None

orgs=read_csv(ROOT/"organisations.csv")
snapshot=read_csv(ROOT/"organisation_tenders.csv")
master=read_csv(ROOT/"all_tenders_org_detailed.csv")
detail_status={}
try:
    detail_status=json.loads((ROOT/"data/existing_id_detail_status.json").read_text(encoding="utf-8"))
except Exception:
    detail_status={}

portal_ids={clean(r.get("Tender ID")) for r in snapshot if clean(r.get("Tender ID"))}
master_by_id={clean(r.get("Tender ID")):r for r in master if clean(r.get("Tender ID"))}
master_ids=set(master_by_id)
present=portal_ids & master_ids
missing=sorted(portal_ids-master_ids)

now=datetime.now(IST)
reopened=[]
expired_candidates=[]
for tid,row in master_by_id.items():
    closing=parse_dt(row.get("Closing Date"))
    if tid in portal_ids and closing and closing <= now:
        reopened.append(tid)
    elif tid not in portal_ids and closing:
        age=(now-closing).total_seconds()/86400
        if 0 <= age <= 10:
            expired_candidates.append(tid)

success={tid for tid in portal_ids if clean(master_by_id.get(tid,{}).get("Detail Extracted")).upper()=="YES"}
failed=set(clean(x) for x in detail_status.get("failed_ids",[]) if clean(x)) & portal_ids
skipped=set(clean(x) for x in detail_status.get("skipped_ids",[]) if clean(x)) & portal_ids
pending=portal_ids-success-failed-skipped

org_mismatch=[]
for org in orgs:
    name=clean(org.get("Organisation Name"))
    count=int(re.sub(r"\D","",clean(org.get("Tender Count"))) or 0)
    copied=sum(1 for r in snapshot if clean(r.get("Organisation Name")).casefold()==name.casefold() and clean(r.get("Tender ID")))
    if count != copied:
        org_mismatch.append({"Organisation Name":name,"Portal Count":count,"Copied Count":copied,"Difference":count-copied})

from inventory_summary import verify_live_counts
live_audit = verify_live_counts(ROOT, orgs, snapshot, master_by_id, now)
report={
    "status":live_audit["status"],
    "portal_freshness":live_audit["portal_freshness"],
    "snapshot_at":live_audit["portal_observed_at"],
    "verification_errors":live_audit["errors"],
    "verified_at":now.isoformat(),
    "portal_organisation_count":len(orgs),
    "portal_tender_count":sum(int(re.sub(r"\D","",clean(o.get("Tender Count"))) or 0) for o in orgs),
    "copied_unique_tender_ids":len(portal_ids),
    "master_total_tenders":len(master_ids),
    "portal_ids_present_in_master":len(present),
    "portal_ids_missing_in_master":len(missing),
    "missing_tender_ids":missing[:500],
    "live_dashboard_equivalent_count":live_audit["copied_inventory_live_count"],
    "master_future_count":live_audit["master_future_count"],
    "portal_listed_with_past_closing":len(reopened),
    "past_closing_tender_ids":sorted(reopened)[:500],
    "expired_candidates_not_in_portal":len(expired_candidates),
    "detail_success":len(success),
    "detail_failed":len(failed),
    "detail_skipped":len(skipped),
    "detail_pending":len(pending),
    "organisation_count_mismatches":len(org_mismatch),
    "organisation_mismatches":org_mismatch,
    "counts_match": live_audit["status"] == "verified" and len(missing)==0,
}
out=ROOT/"data/evening_verification.json"
out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps(report,ensure_ascii=False,indent=2))
from inventory_summary import write_summary
write_summary(ROOT)
