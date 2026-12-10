"""Operator-assisted extractor for the new MP Tenders Angular portal.

Run locally (headed browser): python backend/new_portal_assisted.py
The operator solves the official search CAPTCHA. No CAPTCHA automation or
document downloads are attempted. Output is a *staging* CSV, never the live CSV.
Review the extracted count and fields before publishing to the dashboard.
"""
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "https://mptenders.gov.in/#/TendersByClosingDate"
OUT = Path("data/new_portal_staging.csv")
CHECKPOINT = Path("data/new_portal_checkpoint.json")
FIELDS = ["Tender ID", "Title", "Reference Number", "Organisation Chain",
          "Published Date", "Closing Date", "Opening Date", "Tender Fee",
          "Processing Fee", "Total Fee", "EMD Fee", "PAC Amount", "Pincode",
          "Location", "Work Description", "Corrigendum", "Retrieved At"]
ID_RE = re.compile(r"20\\d{2}_[A-Z0-9]+_\\d+_\\d+", re.I)


def clean(value):
    return re.sub(r"\\s+", " ", str(value or "")).strip()


def pairs(page):
    """Read label/value cells in the expanded details; ignore document links."""
    return page.evaluate("""() => {
      const result = {};
      for (const tr of document.querySelectorAll('tr')) {
        const cells = Array.from(tr.querySelectorAll(':scope > td, :scope > th'))
          .map(x => (x.innerText || '').trim().replace(/\\s+/g,' '));
        for (let i=0; i+1<cells.length; i+=2) {
          if (cells[i] && cells[i].length < 90 && cells[i+1])
            result[cells[i].toLowerCase().replace(/[:*]/g,'').trim()] ??= cells[i+1];
        }
      }
      return result;
    }""")


def get(p, *keys):
    for key in keys:
        for k, value in p.items():
            if k == key.lower() or k.startswith(key.lower()):
                return clean(value)
    return ""


def list_rows(page):
    """Read only the visible result table, not navigation/footer tables."""
    return page.evaluate("""() => {
      const tables = Array.from(document.querySelectorAll('table'));
      const table = tables.find(t => /Title and Ref\\. No\\. \\/ Tender ID/i.test(t.innerText)
                                  && /Organisation Chain/i.test(t.innerText));
      if (!table) return [];
      return Array.from(table.querySelectorAll('tbody tr')).map(tr => ({
        cells: Array.from(tr.querySelectorAll('td')).map(td => (td.innerText || '').trim()),
        html: tr.innerHTML
      })).filter(x => x.cells.length >= 6);
    }""")


def parse_list_row(item):
    c = item["cells"]
    match = ID_RE.search(c[4])
    if not match:
        return None
    title = clean(c[4].split("[")[1] if "[" in c[4] else c[4])
    title = title.split("]")[0] if "]" in title else title
    return {"Tender ID": match.group(), "Published Date": clean(c[1]),
            "Closing Date": clean(c[2]), "Opening Date": clean(c[3]),
            "Title": title, "Organisation Chain": clean(c[5])}


def detail(page, record):
    try:
        page.get_by_text("Expand All", exact=False).first.click(timeout=7000)
    except Exception:
        pass
    page.wait_for_timeout(450)
    p = pairs(page)
    record["Reference Number"] = get(p, "tender reference number")
    record["Title"] = get(p, "tender title") or record["Title"]
    record["Tender Fee"] = get(p, "tender fee in")
    record["Processing Fee"] = get(p, "processing fee in")
    record["EMD Fee"] = get(p, "emd amount in")
    record["PAC Amount"] = get(p, "tender value in") or "NA"
    record["Pincode"] = get(p, "pincode")
    record["Location"] = get(p, "location")
    record["Work Description"] = get(p, "work description")
    record["Closing Date"] = get(p, "bid submission end date") or record["Closing Date"]
    record["Published Date"] = get(p, "published date") or record["Published Date"]
    record["Opening Date"] = get(p, "bid opening date") or record["Opening Date"]
    try:
        record["Corrigendum"] = clean(page.locator("text=Latest Corrigendum List").locator("xpath=../..").inner_text(timeout=2000))[:300]
    except Exception:
        record["Corrigendum"] = ""
    try:
        a = float(re.sub(r"[^0-9.]", "", record["Tender Fee"]) or 0)
        b = float(re.sub(r"[^0-9.]", "", record["Processing Fee"]) or 0)
        record["Total Fee"] = str(int(a+b)) if record["Tender Fee"] and record["Processing Fee"] else ""
    except ValueError:
        record["Total Fee"] = ""
    record["Retrieved At"] = datetime.now(timezone.utc).isoformat()


def save(records):
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUT.with_suffix(".tmp")
    with temp.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records.values())
    temp.replace(OUT)
    CHECKPOINT.write_text(json.dumps({"unique_tenders": len(records),
                                      "updated_at": datetime.now(timezone.utc).isoformat()},
                                     indent=2), encoding="utf-8")


def main():
    records = {}
    if OUT.exists():
        with OUT.open(encoding="utf-8-sig", newline="") as f:
            records = {r["Tender ID"]: r for r in csv.DictReader(f) if r.get("Tender ID")}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False, slow_mo=80)
        page = browser.new_page(viewport={"width": 1500, "height": 950})
        page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        input("Complete CAPTCHA and Search on the portal, select 70 items/page, then press Enter here: ")
        page_num = 0
        while True:
            page_num += 1
            page.wait_for_timeout(800)
            rows = list_rows(page)
            if not rows:
                print("No tender rows found; stopping without overwriting live data.")
                break
            for index, item in enumerate(rows):
                row = parse_list_row(item)
                if not row:
                    continue
                tid = row["Tender ID"]
                if tid in records and records[tid].get("Retrieved At"):
                    continue
                # Each View opens an SPA detail route. Return to the list using
                # browser back; do not click document download controls.
                view = page.locator("table").filter(has_text="Organisation Chain").locator("tbody tr").nth(index)
                try:
                    view.locator("td").last.locator("a,button,[role=button]").first.click(timeout=5000)
                    page.wait_for_url("**/TenderInfoDetails", timeout=12000)
                    detail(page, row)
                    records[tid] = row
                except Exception as exc:
                    print("Detail pending:", tid, str(exc)[:120])
                    records[tid] = {**records.get(tid, {}), **row}
                finally:
                    if "TenderInfoDetails" in page.url:
                        page.go_back(wait_until="domcontentloaded", timeout=20000)
                        page.wait_for_timeout(450)
                if index % 10 == 0:
                    save(records)
            save(records)
            print("Completed page", page_num, "unique IDs:", len(records))
            # Pagination should not request CAPTCHA after initial search.
            # Stop safely if the Next control is unavailable or disabled.
            nxt = page.get_by_role("button", name=re.compile("next", re.I))
            if nxt.count() == 0 or nxt.first.is_disabled():
                print("No accessible Next button; review staging CSV and pagination.")
                break
            nxt.first.click()
            page.wait_for_timeout(700)
        browser.close()
    print("Staging file:", OUT, "unique IDs:", len(records))


if __name__ == "__main__":
    main()
