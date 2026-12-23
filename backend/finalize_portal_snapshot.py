#!/usr/bin/env python3
from __future__ import annotations
import csv, json, re, urllib.request, os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))
RSP_URL = "https://raw.githubusercontent.com/rsparvat/RSPTender/main/data/tenders.json"
TENDER_FIELDS = ["S.No.","Organisation Name","Portal Tender Count","Copied Tender Count","Count Status","Tender ID","Title","Reference Number","Published Date","Closing Date","Opening Date","Tender URL","Raw Row"]
TID_RE = re.compile(r"\b20\d{2}_[A-Z0-9_./-]+?_\d+\b", re.I)

def clean(v): return re.sub(r"\s+"," ",str(v or "")).strip()
def key(v): return re.sub(r"[^a-z0-9]+"," ",clean(v).casefold()).strip()
def read_csv(p):
    if not p.exists(): return []
    with p.open(encoding="utf-8-sig",newline="") as f: return list(csv.DictReader(f))
def write_csv(p,rows):
    with p.open("w",encoding="utf-8-sig",newline="") as f:
        fields=list(dict.fromkeys(TENDER_FIELDS + [k for row in rows for k in row]))
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore",lineterminator="\n"); w.writeheader(); w.writerows(rows)
def count(v):
    m=re.search(r"\d[\d,]*",clean(v)); return int(m.group(0).replace(",","")) if m else 0
def tid(v):
    m=TID_RE.findall(clean(v)); return m[-1] if m else ""

def portal_capture_time(orgs, now, started_epoch=None):
    """Use the portal observation, not the time a stale CSV was reconciled."""
    from nightly_cleanup import parse_dt
    stamps = [parse_dt(row.get("Retrieved At") or row.get("Collected At")) for row in orgs]
    if not stamps or any(stamp is None for stamp in stamps):
        raise ValueError("Missing portal capture timestamps")
    observed = min(stamps)
    if any(stamp > now for stamp in stamps) or now - observed > timedelta(hours=24):
        raise ValueError("Portal observation is stale or in the future")
    if started_epoch is not None and observed.timestamp() < float(started_epoch):
        raise ValueError("Portal observation predates this scraper run")
    return observed.astimezone(IST)


def main():
    now=datetime.now(IST)
    orgs=read_csv(ROOT/"organisations.csv")
    current=read_csv(ROOT/"organisation_tenders.csv")
    closing=read_csv(ROOT/"data/closing_date_recovery.csv")
    if not orgs: raise RuntimeError("organisations.csv missing/empty")
    observed_at = portal_capture_time(orgs, now, os.getenv("MP_COPY_STARTED_EPOCH"))
    from collections import Counter
    raw_counts = Counter(clean(r.get('Tender ID')) for r in current if clean(r.get('Tender ID')))
    duplicate_ids = {tid: n for tid, n in raw_counts.items() if n > 1}
    by_tid={clean(r.get("Tender ID")):dict(r) for r in current if clean(r.get("Tender ID"))}

    def org_ids(name):
        k=key(name); return {t for t,r in by_tid.items() if key(r.get("Organisation Name"))==k}

    recovery_log=[]
    # Source 1: MPTenders Closing within 14 days.
    for org in orgs:
        name=clean(org.get("Organisation Name")); expected=count(org.get("Tender Count"))
        if len(org_ids(name))==expected: continue
        for src in closing:
            if len(org_ids(name))>=expected: break
            stid=tid(src.get("Tender ID"))
            if not stid or stid in by_tid: continue
            if key(src.get("Organisation Name"))!=key(name): continue
            by_tid[stid]={"Organisation Name":name,"Tender ID":stid,"Title":clean(src.get("Title")),"Reference Number":clean(src.get("Reference Number")),"Published Date":clean(src.get("E-Published Date")),"Closing Date":clean(src.get("Closing Date")),"Opening Date":clean(src.get("Opening Date")),"Raw Row":clean(src.get("Organisation Chain")),"Count Status":"MPTENDERS 14-DAY RECOVERY"}
            recovery_log.append({"Tender ID":stid,"Organisation Name":name,"Source":"MPTenders Closing within 14 days"})

    unresolved=[]
    for org in orgs:
        name=clean(org.get("Organisation Name")); expected=count(org.get("Tender Count")); have=len(org_ids(name))
        if have!=expected: unresolved.append((name,expected,have))

    # Source 2: RSP is last-resort recovery only, explicitly enabled by the caller.
    if unresolved and os.getenv("ALLOW_RSP_RECOVERY", "0").strip() == "1" and int(os.getenv("MPTENDERS_RECONCILIATION_ATTEMPTS", "0") or 0) >= 3:
        req=urllib.request.Request(RSP_URL,headers={"User-Agent":"mp-tenders-recovery/1.0"})
        with urllib.request.urlopen(req,timeout=180) as f: payload=json.load(f)
        rsp_by_org={}
        for r in payload.get("tenders",[]):
            if clean(r.get("source")).upper()!="MP": continue
            stid=clean(r.get("tender_id")); ro=clean(r.get("organisation"))
            if stid and ro: rsp_by_org.setdefault(key(ro),set()).add(stid)
        for name,expected,_ in unresolved:
            for stid in sorted(rsp_by_org.get(key(name),set())):
                if len(org_ids(name))>=expected: break
                if stid in by_tid: continue
                by_tid[stid]={"Organisation Name":name,"Tender ID":stid,"Count Status":"RSP RECOVERY - DETAIL VERIFICATION","Raw Row":"RSP Tender ID recovery only"}
                recovery_log.append({"Tender ID":stid,"Organisation Name":name,"Source":"RSP Tender ID recovery only"})

    mismatches=[]
    output=[]
    for org in orgs:
        name=clean(org.get("Organisation Name")); expected=count(org.get("Tender Count"))
        ids=[t for t,r in by_tid.items() if key(r.get("Organisation Name"))==key(name)]
        copied=len(ids)
        if copied!=expected: mismatches.append({"Organisation Name":name,"Portal Count":expected,"Copied Count":copied,"Difference":expected-copied})
        for stid in ids:
            r=dict(by_tid[stid]); r.update({"S.No.":len(output)+1,"Organisation Name":name,"Portal Tender Count":expected,"Copied Tender Count":copied,"Count Status":"MATCH" if copied==expected else "MISMATCH","Tender ID":stid})
            output.append(r)
    write_csv(ROOT/"organisation_tenders.csv",output)
    portal_total=sum(count(o.get("Tender Count")) for o in orgs)
    copied_total=len({clean(r.get("Tender ID")) for r in output if clean(r.get("Tender ID"))})
    rsp_ids = sorted(clean(row.get("Tender ID")) for row in output if "RSP Tender ID recovery only" in clean(row.get("Raw Row")) or "RSP RECOVERY" in clean(row.get("Count Status")))
    verified = not mismatches and not rsp_ids
    report={"status":"verified" if verified else "mismatch" if mismatches else "provisional","snapshot_at":observed_at.isoformat(),"reconciled_at":now.isoformat(),"portal_organisation_count":len(orgs),"portal_tender_count":portal_total,"copied_unique_tender_ids":copied_total,"organisation_mismatches":mismatches,"mismatch_count":len(mismatches),"recovered_from_mptenders_closing_14_days":sum(x["Source"].startswith("MPTenders") for x in recovery_log),"recovered_from_rsp_id_only":sum(x["Source"].startswith("RSP") for x in recovery_log),"recovery_log":recovery_log}
    report.update(raw_copied_rows=sum(raw_counts.values()), duplicate_rows=sum(n-1 for n in duplicate_ids.values()),
                  duplicate_tender_ids=duplicate_ids, unverified_rsp_ids=rsp_ids)
    (ROOT/"data").mkdir(exist_ok=True)
    # Do not replace the last official checkpoint with a provisional or mismatched capture.
    live_ids = [clean(r.get("Tender ID")) for r in output if clean(r.get("Tender ID"))]
    if verified:
        (ROOT/"data"/"live_snapshot.json").write_text(
            json.dumps({
                "snapshot_at": observed_at.isoformat(),
                "reconciled_at": now.isoformat(),
                "portal_tender_count": portal_total,
                "copied_unique_tender_ids": copied_total,
                "verified": True,
                "tender_ids": live_ids,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    (ROOT/"data"/"run_snapshot.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (ROOT/"data"/"run_history.jsonl").open("a",encoding="utf-8") as f: f.write(json.dumps(report,ensure_ascii=False)+"\n")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    # The 19:00 job removes expired records; once the evening copy is
    # verified, also retire records absent from that complete inventory.
    from nightly_cleanup import cleanup
    local_now = now.astimezone(IST)
    if verified and (local_now.hour >= 19 or local_now.hour < 9):
        cleanup(ROOT, local_now)
    from inventory_summary import write_summary
    write_summary(ROOT)
    if not verified: raise SystemExit("FINAL SNAPSHOT MISMATCH OR UNVERIFIED RECOVERY")

if __name__=="__main__": main()
