"""Fill missing detail fields for existing MP tenders from RSP's public export."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from urllib.request import urlopen

RSP_URL = "https://raw.githubusercontent.com/rsparvat/RSPTender/main/data/tenders.json"
IST = timezone(timedelta(hours=5, minutes=30))
FIELDS = {
    "PAC Amount": "pac", "Tender Fee": "tender_fee", "Processing Fee": "processing_fee",
    "EMD Fee": "emd", "Location": "location", "Pincode": "pincode",
    "District": "district", "Work Description": "work_en",
}
MONEY = {"PAC Amount", "Tender Fee", "Processing Fee", "EMD Fee"}


def stamp(value):
    value = str(value or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%d-%b-%Y %I:%M %p", "%d-%m-%Y %I:%M %p", "%d/%m/%Y %H:%M"):
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def absent(value):
    return str(value or "").strip().lower().rstrip(".…").strip() in {
        "", "-", "—", "na", "n/a", "pending", "checking", "not yet available", "not available",
    }


def fill(csv_file, payload, now):
    generated = stamp(payload.get("generated_at"))
    if not generated or not now - timedelta(hours=24) <= generated <= now:
        raise ValueError("RSP export is missing a current generation timestamp")
    items = payload.get("tenders")
    if items is None:
        items = payload.get("rows")
    if not isinstance(items, list):
        raise ValueError("RSP export has no tender records")
    records = {}
    for item in items:
        if not isinstance(item, dict) or item.get("source") != "MP" or re.search(r"cancel|retender|withdraw", str(item.get("status") or ""), re.I):
            continue
        tid = str(item.get("tender_id") or "").strip().upper()
        checked = stamp(item.get("detail_fetched"))
        if re.fullmatch(r"20\d{2}_[A-Z0-9]+_\d+_\d+", tid) and checked and now - timedelta(days=7) <= checked <= now:
            if tid not in records or checked > records[tid][0]:
                records[tid] = (checked, item)
    with csv_file.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        rows = list(reader)
        headers = list(reader.fieldnames or ())
    if "Tender ID" not in headers:
        raise ValueError("Dashboard CSV has no Tender ID column")
    changed = 0
    for row in rows:
        match = records.get(str(row.get("Tender ID") or "").strip().upper())
        close = stamp(row.get("Closing Date"))
        status = " ".join(str(row.get(key) or "") for key in ("Status", "Tender Status"))
        if not match or not close or close <= now or re.search(r"cancel|withdraw|retender|archiv|closed|expired", status, re.I):
            continue
        checked, item = match
        revision = stamp(row.get("Corrigendum Published Date"))
        if revision and checked < revision:
            continue
        official_ref = str(row.get("Reference Number") or "").strip().casefold()
        rsp_ref = str(item.get("nit_ref") or "").strip().casefold()
        if official_ref and rsp_ref and official_ref != rsp_ref:
            continue
        filled = []
        for field, rsp_key in FIELDS.items():
            raw = item.get(rsp_key)
            if not absent(row.get(field)) or raw is None or isinstance(raw, (bool, list, dict)):
                continue
            value = str(raw).strip()
            if absent(value) or (field in MONEY and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)):
                continue
            if field == "Pincode" and not re.fullmatch(r"[1-9][0-9]{5}", value):
                continue
            if field not in headers:
                headers.append(field)
            row[field] = value
            filled.append(field)
        if filled:
            existing = str(row.get("RSP Fallback Fields") or "").split(" | ")
            row["RSP Fallback Fields"] = " | ".join(dict.fromkeys(filter(None, existing + filled)))
            row["RSP Fallback Detail At"] = checked.isoformat()
            changed += 1
    if changed:
        for column in ("RSP Fallback Fields", "RSP Fallback Detail At"):
            if column not in headers:
                headers.append(column)
        target = csv_file.with_suffix(".tmp")
        with target.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, headers)
            writer.writeheader()
            writer.writerows(rows)
        target.replace(csv_file)
    return changed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("csv", type=Path)
    parser.add_argument("--snapshot", type=Path)
    args = parser.parse_args()
    if args.snapshot:
        payload = json.loads(args.snapshot.read_text(encoding="utf-8"))
    else:
        with urlopen(RSP_URL, timeout=90) as response:
            payload = json.load(response)
    print(f"RSP fallback updated {fill(args.csv, payload, datetime.now(timezone.utc))} tenders")


if __name__ == "__main__":
    main()
