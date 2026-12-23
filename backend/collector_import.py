"""Validate a daily collector workbook and merge public portal fields by Tender ID."""
import base64
import csv
import gzip
import io
import json
import re
import zipfile
from collections import Counter
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from inventory_summary import detail_complete
from nightly_cleanup import parse_dt, IST, POLICY, timed

SHEETS = ("Active Tenders", "Corrigendum", "Organisation Counts", "Page Checks")
FIELDS = set(("Run ID|Run Started At|Run From|Run To|Run Phase|Run Baseline|Run Scanned|Run Rows Read|Run Expected Rows|Run Duplicate Rows|Run Published Min|Run Published Max|Portal Active Total|Cancellation Date|Corrigendum Published Date|Corrigendum Type|Corrigendum Title|Detail Checked At|Portal Serial|Tender ID|Title|Reference Number|Organisation Chain|Published Date|"
              "Opening Date|Closing Date|Tender Fee|Processing Fee|EMD Fee|PAC Amount|Pincode|"
              "Location|BOQ File Name|BOQ ZIP Name|BOQ File Name Source|Work Description|Product Category|Contract Type|Bid Validity|Detail Read|Calendar Count|Calendar Month|"
              "Collected At|Corrigendum|Organisation Name|Tender Count|Source|Last Serial|All Detail Fields|Detail Sections|Tender Documents|Cover Information|Online Bankers|Total Fee|Tender Category|Tender Type|Form of Contract|No. of Covers|Payment Mode|Tender Fee Exemption|EMD Exemption|EMD Fee Type|EMD Percentage|Period of Work|Tender Inviting Authority|Tender Inviting Authority Address|Status First Observed|Status Date Verified|Tender Status").split("|"))


def parse_workbook(raw):
    stream = io.BytesIO(raw)
    with zipfile.ZipFile(stream) as archive:
        if sum(item.file_size for item in archive.infolist()) > 80_000_000:
            raise ValueError("Excel file is too large.")
    stream.seek(0)
    book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    try:
        if not set(SHEETS[:3]).issubset(book.sheetnames):
            raise ValueError("Collector की दैनिक Excel चुनें।")
        data = {}
        for name in SHEETS + ("Closing By Date","Closing Calendar","Cancelled","Retender"):
            rows = iter(book[name].values) if name in book.sheetnames else iter(())
            keys = list(next(rows, ()))
            result = []
            for values in rows:
                row = {k: str(v).strip() for k, v in zip(keys, values) if k in FIELDS and v is not None}
                if not row:
                    continue
                if name != SHEETS[3] and not parse_dt(row.get("Collected At")):
                    raise ValueError("Missing collection time.")
                if name in SHEETS[:2] or name in ("Closing By Date","Cancelled","Retender"):
                    if not re.fullmatch(r"20\d{2}_[A-Za-z0-9]+_\d+_\d+", row.get("Tender ID", "")):
                        raise ValueError("Invalid Tender ID.")
                    if name in ("Cancelled","Retender"):
                        if row.get("Cancellation Date") and not parse_dt(row["Cancellation Date"]):
                            raise ValueError("Invalid cancellation date.")
                    elif not parse_dt(row.get("Closing Date")) and row.get("Source") not in {"MP Corrigendum List", "MP Bidder Search"}:
                        raise ValueError("Invalid Closing Date for "+row["Tender ID"])
                elif name == "Closing Calendar":
                    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}",row.get("Closing Date","")) or not row.get("Calendar Count","").isdigit():
                        raise ValueError("Invalid calendar count.")
                elif name == SHEETS[2]:
                    if not row.get("Organisation Name") or not row.get("Tender Count","").isdigit():
                        raise ValueError("Invalid organisation count.")
                result.append(row)
            data[name] = result
        if not any(data[name] for name in SHEETS+("Cancelled","Retender")):
            raise ValueError("Excel में कोई रिकॉर्ड नहीं है।")
        return data
    finally:
        book.close()


def queue_import(data, token, repo, branch):
    import requests
    # Content-addressed uploads make a retry after a dispatch failure safe.
    import hashlib
    raw = gzip.compress(json.dumps(data, ensure_ascii=False).encode(), mtime=0)
    digest = hashlib.sha256(raw).hexdigest()
    url = f"https://api.github.com/repos/{repo}/contents/data/collector-inbox/{digest}.json.gz"
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.put(url, headers=headers, timeout=30, json={"message":"Stage daily portal workbook",
        "branch":branch, "content":base64.b64encode(raw).decode()})
    if r.status_code in (409,422):
        r = requests.get(url, headers=headers, params={"ref":branch}, timeout=20)
    if r.status_code == 403:
        raise PermissionError("GitHub upload 403: GITHUB_ACTIONS_TOKEN requires Contents read/write permission for tender-data.")
    r.raise_for_status()
    return digest


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def active_run_status(checks, master, prior):
    latest = prior.get("latest_active_run") or {}
    verified = prior.get("verified_active_run") or {}
    for entry in sorted(checks, key=lambda row: row.get("Collected At", "")):
        if entry.get("Source") != "active-run":
            continue
        started = parse_dt(entry.get("Run Started At"))
        finished = parse_dt(entry.get("Collected At"))
        phase = entry.get("Run Phase")
        run_id = entry.get("Run ID", "")
        if not started or not finished or started > finished or phase not in {"started", "complete", "incomplete"}:
            continue
        if not re.fullmatch(r"[a-f0-9-]{36}", run_id):
            continue
        from_day = parse_dt(entry.get("Run From"))
        to_day = parse_dt(entry.get("Run To"))
        day = started.astimezone(IST).date()
        previous = parse_dt(verified.get("day"))
        extends_coverage = (
            not entry.get("Run From") and
            (not entry.get("Run To") or to_day and to_day.date() >= day)
        ) or (
            previous and entry.get("Run Baseline") == verified.get("id") and from_day and to_day and
            from_day.date() <= previous.date() + timedelta(days=1) and to_day.date() >= day
        )
        live = []
        for row in master.values():
            deadline = timed(row.get("Closing Date"))
            if deadline and deadline > finished and not re.search(r"cancel|retender|withdraw", row.get("Status", ""), re.I):
                live.append(row)
        portal = entry.get("Portal Active Total", "")
        scanned = entry.get("Run Scanned", "")
        portal = int(portal) if portal.isdigit() else None
        scanned = int(scanned) if scanned.isdigit() else None
        raw_rows = entry.get("Run Rows Read", "")
        raw_rows = int(raw_rows) if raw_rows.isdigit() else None
        scoped_expected = entry.get("Run Expected Rows", "")
        scoped_expected = int(scoped_expected) if scoped_expected.isdigit() else None
        reported_duplicates = entry.get("Run Duplicate Rows", "")
        reported_duplicates = int(reported_duplicates) if reported_duplicates.isdigit() else None
        duplicates = raw_rows - scanned if raw_rows is not None and scanned is not None else None
        covered = sum(
            1 for row in live if (published := parse_dt(row.get("Published Date")))
            and (not from_day or published >= from_day)
            and (not to_day or published.astimezone(IST).date() <= to_day.date())
        )
        # A complete page traversal is not proof of a complete tender inventory.
        # Never promote the shared checkpoint unless every expected portal row
        # has been reconciled and the reported publication window is credible.
        published_min = parse_dt(entry.get("Run Published Min"))
        published_max = parse_dt(entry.get("Run Published Max"))
        valid_window = (
            published_min is not None and published_max is not None
            and published_min <= published_max
            and (not from_day or published_min.astimezone(IST).date() >= from_day.astimezone(IST).date())
            and (not to_day or published_max.astimezone(IST).date() <= to_day.astimezone(IST).date())
        )
        # The portal counts rows and the dashboard stores one record per ID.
        count_matches = (
            portal is not None and portal > 0 and duplicates is not None and duplicates >= 0
            and (reported_duplicates is None or reported_duplicates == duplicates)
            and (raw_rows == portal and scanned == len(live) if not from_day
                 else scoped_expected is not None and raw_rows == scoped_expected
                      and portal - len(live) in {0, duplicates})
        )
        matches = count_matches and scanned == covered and valid_window
        state = phase
        if phase == "complete":
            state = "verified" if matches and extends_coverage else "mismatch"
        record = {
            "id": run_id, "day": day.isoformat(), "started_at": started.isoformat(),
            "recorded_at": finished.isoformat(), "from": entry.get("Run From", ""),
            "to": entry.get("Run To", ""), "publish_min": entry.get("Run Published Min", ""),
            "publish_max": entry.get("Run Published Max", ""), "portal": portal,
            "scanned": scanned, "rows_read": raw_rows, "expected_window_rows": scoped_expected if from_day else portal,
            "duplicate_rows": duplicates, "dashboard": len(live), "dashboard_in_range": covered, "state": state,
            "count_gap": None if portal is None else portal-len(live),
            "unexplained_gap": None if portal is None or duplicates is None else portal-len(live)-duplicates,
            "window_verified": valid_window,
            "resume_from": (published_max-timedelta(minutes=20)).isoformat() if state == "verified" else
                           verified.get("resume_from", ""),
            "needs_recovery": state == "mismatch",
        }
        if not latest or (started, finished) >= (parse_dt(latest["started_at"]), parse_dt(latest["recorded_at"])):
            latest = record
        if state == "verified" and (not verified or started >= parse_dt(verified["started_at"])):
            verified = record
    return latest, verified


def merge(data, root):
    path=root/"all_tenders_org_detailed.csv"
    master={r["Tender ID"]:r for r in csv_rows(path)}
    now=datetime.now(timezone.utc).isoformat()
    active, corri, orgs, checks=(data[n] for n in SHEETS)
    closing=data.get("Closing By Date",[])
    calendar=data.get("Closing Calendar",[])
    cancelled=data.get("Cancelled",[])
    retender=data.get("Retender",[])
    listing={}
    audit_file=root/"data/collector_import.json"
    prior=json.loads(audit_file.read_text(encoding="utf-8")) if audit_file.exists() else {}
    archive={r["id"]:r for r in prior.get("cancelled",[])}
    dates=dict(prior.get("checked",{}))
    portal_active = prior.get("active_portal_observation") or {}
    for entry in checks:
        if entry.get("Source") != "active-portal-count":
            continue
        stamp = parse_dt(entry.get("Collected At"))
        total = entry.get("Portal Active Total", "")
        if stamp and total.isdigit() and stamp >= (parse_dt(portal_active.get("observed_at")) or parse_dt("1970-01-01")):
            portal_active = {"total": int(total), "observed_at": stamp.isoformat()}
    org_observations = dict(prior.get("organisation_observations", {}))
    for entry in orgs:
        name = entry["Organisation Name"]
        stamp = parse_dt(entry["Collected At"])
        if stamp and stamp >= (parse_dt(org_observations.get(name, {}).get("observed_at")) or parse_dt("1970-01-01")):
            org_observations[name] = {"total": int(entry["Tender Count"]), "observed_at": stamp.isoformat()}

    revisions=dict(prior.get("revisions",{}))
    today=datetime.now(IST).date()
    status_file = root/'data/cleanup_status.json'
    cleanup_report = json.loads(status_file.read_bytes()) if status_file.exists() else {}
    retired = set(cleanup_report.get('retired_tender_ids', [])) if cleanup_report.get('policy') == POLICY else set()
    active_objects={id(r) for r in active}
    for incoming in sorted(active+corri+closing,key=lambda r:r.get("Collected At","")):
        tid=incoming["Tender ID"]
        if tid in retired and tid not in master:
            end = timed(incoming.get('Closing Date'))
            if (not end or end <= datetime.now(IST)) and not incoming.get('Corrigendum Published Date'):
                continue
        row=master.setdefault(tid,{"Tender ID":tid})
        when=incoming.get("Collected At","")
        if tid in archive or row.get("Status","").lower() in ("cancelled","retender"):
            continue
        event=parse_dt(incoming.get("Corrigendum Published Date"))
        if event and event>parse_dt(revisions.get(tid,"1970-01-01")):
            revisions[tid]=event.isoformat()
        checked=[parse_dt(row.get(f)) for f in ("Collector Updated At","Tested At")]
        if any(t and t>parse_dt(when) for t in checked):
            continue
        if incoming.get("Source") == "MP Bidder Search" and incoming.get("Detail Read") != "Yes":
            for field in ("Title", "Reference Number"):
                if incoming.get(field) and not row.get(field):
                    row[field] = incoming[field]
            continue
        # Merge field-by-field. A lightweight list scan must never downgrade a
        # previously detailed record, even if it contains a non-empty placeholder.
        detail_source = incoming.get("Detail Read") == "Yes"
        protected_detail_fields = {
            "EMD Fee", "Tender Fee", "Processing Fee", "PAC Amount",
            "Pincode", "Location", "BOQ File Name", "BOQ ZIP Name",
            "BOQ File Name Source", "All Detail Fields", "Detail Sections",
            "Tender Documents", "Cover Information", "Online Bankers",
            "Work Description", "Payment Mode", "Tender Fee Exemption",
            "EMD Exemption", "Tender Inviting Authority Address",
        }
        placeholders = {"", "-", "--", "na", "n/a", "not available",
                        "not found", "null", "undefined", "pending", "checking...", "not yet available", "—", "–"}
        for field in FIELDS-{"Portal Serial","Organisation Chain","Collected At","Detail Read","Source","Last Serial","Tender Count","Organisation Name"}:
            value = str(incoming.get(field, "")).strip()
            if value.casefold() in placeholders:
                continue
            previous = str(row.get(field, "")).strip()
            if field in protected_detail_fields and previous.casefold() not in placeholders and not detail_source:
                continue
            row[field] = value
        if id(incoming) in active_objects and row.get("Status","").lower() != "cancelled" and parse_dt(row.get("Closing Date")):
            row["Status"]="Open"
            if incoming.get("Source") == "MP Active Tender List":
                row["Active List Observed At"] = when
        chain=incoming.get("Organisation Chain","").split("||")
        for field,value in zip(("Organisation","Department","Division","Sub Division"),chain):
            if value.strip():row[field]=value.strip()
        amounts=[re.sub(r"[₹,\s]","",row.get(f,"")) for f in ("EMD Fee","Tender Fee","Processing Fee")]
        if all(re.fullmatch(r"\d+(?:\.\d+)?",v) for v in amounts):
            row["Total Fee"]=str(sum(map(Decimal,amounts)))
        row["Collector Updated At"]=when
        detail_at=incoming.get("Detail Checked At") or when
        if incoming.get("Detail Read")=="Yes" and parse_dt(detail_at) and (not event or event<=parse_dt(detail_at)):
            row.update({"Tested At":detail_at,"Search Route":incoming.get("Source") or "Active Tenders -> View","Detail Extracted":"YES"})
            if detail_complete(row):dates[tid]=detail_at
            else:row["Detail Extracted"]="PENDING"
        if incoming.get("Corrigendum") or incoming.get("Corrigendum Published Date"):
            row["Corrigendum Last Checked"]=when
    # Status first-seen is not the cancellation event date; preserve that distinction.
    for status_name, rows in (("Cancelled",cancelled),("Retender",retender)):
        for incoming in rows:
            tid=incoming["Tender ID"]
            row=master.setdefault(tid,{"Tender ID":tid})
            first=row.get("Status First Observed") or incoming.get("Status First Observed") or incoming.get("Collected At")
            row["Status First Observed"]=first
            row["Status Date Verified"]="No"
            tid=incoming["Tender ID"]
            if status_name=="Retender" and tid in archive:continue
            row["Status"]=status_name
            row["Status Updated At"]=incoming.get("Collected At",now)
            for key in ("Title","Reference Number","Closing Date","Published Date"):
                if not row.get(key) and incoming.get(key):row[key]=incoming[key]
            org=incoming.get("Organisation Chain","").split("||")[0].strip()
            if org and not row.get("Organisation"):row["Organisation"]=org
            if status_name!="Cancelled":continue
            saved=archive.get(tid,{})
            stamp=parse_dt(incoming.get("Cancellation Date")) or parse_dt(saved.get("date")) or parse_dt(row.get("Cancellation Date"))
            if stamp and stamp.astimezone(IST).date()>today:raise ValueError("Future cancellation date")
            day=stamp.astimezone(IST).date().isoformat() if stamp else ""
            row["Cancellation Date"]=day
            row["Status Date Verified"]="Yes" if day else "No"
            archive[tid]={"id":tid,"date":day,"title":row.get("Title") or saved.get("title",""),
                "org":row.get("Organisation") or saved.get("org",""),"ref":row.get("Reference Number") or saved.get("ref",""),
                "observed":saved.get("observed") or row["Status First Observed"]}
    def retained(item):
        stamp=parse_dt(item.get("date") or item.get("observed"))
        return stamp and 0<=(today-stamp.astimezone(IST).date()).days<30
    archive={k:v for k,v in archive.items() if retained(v)}
    for tid in archive:
        if tid in master:master[tid]["Status"]="Cancelled"
    dates={k:v for k,v in dates.items() if k in master and k not in archive}
    revisions={k:v for k,v in revisions.items() if k in master and k not in archive}
    write_csv(path,list(master.values()))
    for row in active:
        if row["Tender ID"] not in master:continue
        listing[row["Tender ID"]]={**row,"Organisation Name":row.get("Organisation Chain","").split("||")[0].strip()}
    totals={r["Organisation Name"].casefold():int(r["Tender Count"]) for r in orgs}
    copied=Counter(r["Organisation Name"].casefold() for r in listing.values())
    ends={r.get("Source"):r.get("Last Serial") for r in checks}
    def complete(rows,source):
        return bool(rows) and ends.get(source)==str(len(rows)) and {r.get("Portal Serial") for r in rows}=={str(i+1) for i in range(len(rows))}
    verified=(complete(orgs,"org") and complete(active,"active") and len(listing)==len(active)
              and len(totals)==len(orgs) and copied==Counter(totals))
    snapshot_path=root/"data/live_snapshot.json"
    previous_snapshot=json.loads(snapshot_path.read_bytes()) if snapshot_path.exists() else {}
    prior_time=parse_dt(previous_snapshot.get("snapshot_at"))
    if verified and prior_time and min(parse_dt(r["Collected At"]) for r in active+orgs)<prior_time:
        verified=False
    # Calendar counts are independent hints, not proof of identical portal filters.
    from collections import defaultdict
    calendar_counts=defaultdict(int)
    for row in active:
        parsed=parse_dt(row.get("Closing Date"))
        if parsed:calendar_counts[parsed.date().isoformat()]+=1
    calendar_differences={}
    for row in calendar:
        date=row["Closing Date"]
        actual=calendar_counts.get(date,0)
        expected=int(row["Calendar Count"])
        if actual!=expected:
            calendar_differences[date]={"calendar":expected,"active_extracted":actual,"difference":expected-actual}
    audit={"cancelled":list(archive.values()),"checked":dates,"revisions":revisions,"updated_at":now,"calendar_dates_checked":len(calendar),"calendar_differences":calendar_differences,"active_ids":len(listing),"corrigendum_rows":len(corri),"closing_by_date_rows":len(closing),"cancelled_rows":len(cancelled),"retender_rows":len(retender),
           "organisation_portal_total":sum(totals.values()),"verified":verified,
           "differences":{org:{"portal":totals.get(org),"copied":copied[org]} for org in totals.keys()|copied.keys() if totals.get(org)!=copied[org]}}
    latest_active, verified_active = active_run_status(checks, master, prior)
    audit.update(latest_active_run=latest_active, verified_active_run=verified_active,
                 active_portal_observation=portal_active, organisation_observations=org_observations,
                 applied_uploads=prior.get("applied_uploads", {}))
    audit_file.write_text(json.dumps(audit,ensure_ascii=False))
    paths=[path.name,"data/collector_import.json"]
    if verified:
        write_csv(root/"organisations.csv",[{**r,"Retrieved At":r.get("Collected At",now)} for r in orgs])
        write_csv(root/"organisation_tenders.csv",list(listing.values()))
        snapshot={"snapshot_at":max(r["Collected At"] for r in active),"verified":True,"portal_tender_count":sum(totals.values()),
                  "copied_unique_tender_ids":len(listing),"tender_ids":list(listing)}
        (root/"data/live_snapshot.json").write_text(json.dumps(snapshot))
        paths+=["organisations.csv","organisation_tenders.csv","data/live_snapshot.json"]
    return paths


def apply_upload(digest, root):
    import hashlib
    from inventory_summary import write_summary
    from tender_history import changes
    if not re.fullmatch("[0-9a-f]{64}",digest):raise ValueError("Invalid upload identifier")
    packed=(root/f"data/collector-inbox/{digest}.json.gz").read_bytes()
    if hashlib.sha256(packed).hexdigest()!=digest:raise ValueError("Upload checksum mismatch")
    data=json.loads(gzip.decompress(packed))
    previous=(root/"all_tenders_org_detailed.csv").read_bytes()
    paths=merge(data,root)
    audit_file=root/"data/collector_import.json"
    audit=json.loads(audit_file.read_text(encoding="utf-8"))
    receipts=audit["applied_uploads"]
    receipts[digest]=datetime.now(timezone.utc).isoformat()
    audit["applied_uploads"]=dict(sorted(receipts.items(), key=lambda item:item[1])[-2000:])
    audit_file.write_text(json.dumps(audit,ensure_ascii=False), encoding="utf-8")
    history=root/"data/tender_changes.json"
    history.write_bytes(changes(previous,(root/paths[0]).read_bytes(),history.read_bytes() if history.exists() else b""))
    write_summary(root)


if __name__=="__main__":
    import sys
    apply_upload(sys.argv[1],Path(sys.argv[2]))
