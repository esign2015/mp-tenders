"""Sequential, fail-closed tender status agent (free GitHub Actions runtime).

Corrigendum and cancellation are verified from official detail pages by scraper.py.
Retender references are only flagged as candidates unless a new official ID is
independently present in the current inventory. No status is inferred from a title.
"""
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CSV = ROOT / "all_tenders_org_detailed.csv"
STATUS = DATA / "master_agent_status.json"


def save(stage, outcome, **extra):
    DATA.mkdir(parents=True, exist_ok=True)
    state = {"checked_at": datetime.now(timezone.utc).isoformat(),
             "stage": stage, "outcome": outcome, **extra}
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(STATUS)
    print(json.dumps(state, ensure_ascii=False), flush=True)


def read_rows():
    if not CSV.is_file() or CSV.stat().st_size == 0:
        raise RuntimeError("Tender CSV missing or empty")
    with CSV.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if "Tender ID" not in (reader.fieldnames or []):
            raise RuntimeError("Tender ID field missing")
        rows = list(reader)
    ids = [r.get("Tender ID", "").strip() for r in rows]
    if not ids or any(not tid for tid in ids) or len(ids) != len(set(ids)):
        raise RuntimeError("Empty/duplicate Tender IDs; refusing publication")
    return rows


def main():
    before = read_rows()
    save("official_status", "running", existing_records=len(before))
    env = dict(os.environ, MONITOR_CORRIGENDUM_ONLY="1",
               SCHEDULED_STATUS_CHECK="1")
    for attempt in range(1, 3):
        result = subprocess.run([sys.executable, str(ROOT / "backend/scraper.py")],
                                cwd=ROOT, env=env, check=False)
        if result.returncode == 0:
            break
        save("official_status", "retry", attempt=attempt,
             exit_code=result.returncode)
        if attempt < 2:
            time.sleep(15)
    else:
        raise RuntimeError("Official status extraction failed twice")
    after = read_rows()
    before_ids = {r["Tender ID"].strip() for r in before}
    after_ids = {r["Tender ID"].strip() for r in after}
    if not before_ids.issubset(after_ids):
        raise RuntimeError("Tender IDs disappeared during status check")
    save("cancellation_validation", "passed",
         cancelled=sum((r.get("Status") or "").strip().lower() in
                       ("cancelled", "canceled") for r in after))
    # Only surface retender candidates; no unverified status or guessed links.
    candidates = []
    for row in after:
        phrase = " ".join(str(row.get(k, "")) for k in
                          ("Title", "Corrigendum", "Corrigendum Type")).lower()
        if any(word in phrase for word in ("re-tender", "retender", "re tender")):
            candidates.append({"tender_id": row["Tender ID"].strip(),
                               "status": "pending_official_verification"})
    candidate_path = DATA / "retender_candidates.json"
    candidate_path.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "candidates": candidates}, ensure_ascii=False, indent=2), encoding="utf-8")
    save("final_validation", "passed", total_records=len(after),
         retender_candidates=len(candidates),
         note="Retender candidates are not confirmed without official ID matching")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        save("agent", "failed", error=str(exc))
        raise
