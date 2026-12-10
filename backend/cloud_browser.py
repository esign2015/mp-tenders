"""Run the portal collector on the owner's private GitHub Codespaces desktop."""
import io
import json
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from playwright.sync_api import Error as BrowserError, sync_playwright
from collector_import import SHEETS, parse_workbook, queue_import

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".local/share/mp-tenders"
IST = ZoneInfo("Asia/Kolkata")
PORTAL = "https://mptenders.gov.in/"
ROUTES = {"org": "TendersByOrganisation", "corri": "ActiveCorrigendums", "active": "ActiveTenders"}
ADAPTER = """
(() => {
 if(window.top !== window || location.origin !== 'https://mptenders.gov.in')return;
 const chrome = {
   storage:{local:{get:keys=>window.sarGet(keys),set:rows=>{for(const [k,v] of Object.entries(rows))if(k.startsWith("status/"))window.sarLastStatus=v;return window.sarSet(rows);}}},
   runtime:{onMessage:{addListener:fn=>{window.sarStart=mode=>fn({action:'start',mode},null,()=>{});}}}
 };
 COLLECTOR
})();
"""


def workbook_bytes(db, date):
    book = Workbook(write_only=True)
    for mode, name in zip(("active", "corri", "org", "end"), SHEETS):
        sheet = book.create_sheet(name)
        rows = [json.loads(v) for v, in db.execute(
            "SELECT value FROM records WHERE key LIKE ? ORDER BY key", (f"{date}/{mode}/%",))]
        headers = list(dict.fromkeys(k for row in rows for k in row))
        if headers:
            sheet.append(headers)
            for record in rows:
                cells = [WriteOnlyCell(sheet, value=record.get(k)) for k in headers]
                for cell in cells:
                    if cell.data_type == "f":
                        cell.data_type = "s"
                sheet.append(cells)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def on_portal(source):
    frame = source["frame"]
    return frame == source["page"].main_frame and urlsplit(frame.url).netloc == "mptenders.gov.in"


def connect_collector(context, db, date):
    prefix = date + "/"
    def allowed(key):
        return isinstance(key, str) and len(key) <= 500 and (
            key == "status/" + date or key.startswith(tuple(prefix+m+"/" for m in (*ROUTES, "end"))))
    def read(source, keys):
        if not on_portal(source) or not isinstance(keys, list) or len(keys)>500:
            return {}
        values = {}
        for key in keys:
            if allowed(key):
                row = db.execute("SELECT value FROM records WHERE key=?", (key,)).fetchone()
                if row:
                    values[key] = json.loads(row[0])
        return values
    def write(source, rows):
        if not on_portal(source) or not isinstance(rows, dict) or len(rows)>500:
            return
        with db:
            for key, value in rows.items():
                if allowed(key) and len(json.dumps(value))<=100000:
                    db.execute("INSERT OR REPLACE INTO records VALUES (?,?)", (key,json.dumps(value)))
    context.expose_binding("sarGet", read)
    context.expose_binding("sarSet", write)
    core = (ROOT/"chrome-extension/collector.js").read_text()
    context.add_init_script(script=ADAPTER.replace("COLLECTOR",core))


def notify(message):
    # A GitHub workflow owns the private Telegram bot credentials.
    name = os.getenv("CODESPACE_NAME","")
    if not re.fullmatch("[a-z0-9-]+", name):
        return
    proc = subprocess.run(["gh","workflow","run","cloud-browser-notice.yml","--ref","main",
                           "-f","desktop="+name,"-f","mode="+message], cwd=ROOT, capture_output=True)
    if proc.returncode:
        print("Telegram notification dispatch unavailable; open private port 6080.")


def collect(page, mode, deadline):
    notify(mode)
    try:
        page.goto(PORTAL+"#/"+ROUTES[mode], wait_until="domcontentloaded",timeout=90000)
    except BrowserError as exc:
        print("Portal page did not load. The private desktop is available for retry:",str(exc).splitlines()[0])
    last_notice = time.monotonic()
    last_status = None
    started = False
    start_day = datetime.now(IST).date()
    while time.monotonic()<deadline and datetime.now(IST).date()==start_day:
        page.wait_for_timeout(1200)
        if urlsplit(page.url).netloc != "mptenders.gov.in":
            continue
        run=page.evaluate("JSON.parse(sessionStorage.getItem('sar.collector.run')||'null')")
        if run and run.get("running"):
            continue
        status=page.evaluate("window.sarLastStatus||''")
        if started and "इस सूची के उपलब्ध पेज सहेजे गए" in status:
            return True
        if status != last_status and "CAPTCHA" in status and time.monotonic()-last_notice>30:
            notify(mode)
            last_notice=time.monotonic()
        started=True
        last_status=status
        # The operator submits the actual portal form on the private desktop.
        # Resume only when its result table is visible and any modal has closed.
        ready=page.evaluate("""mode=>{
          const visible=e=>e.getClientRects().length>0;
          if([...document.querySelectorAll('[role=dialog],.modal.show')].some(visible))return false;
          return [...document.querySelectorAll('table')].some(t=>visible(t)&&t.rows.length>1&&
            (mode==='org'?/tender count/i.test(t.innerText):/organisation chain/i.test(t.innerText)&&/20\\d{2}_[A-Z0-9]+_\\d+_\\d+/i.test(t.innerText)));
        }""",mode)
        if not ready and page.get_by_text(re.compile(r"^(No (?:records|tenders|corrigendums|results) (?:found|available)|No data available)[.!]?$", re.I)).first.is_visible():
            return True
        if ready:
            page.evaluate("mode=>window.sarStart(mode)",mode)
            page.wait_for_timeout(1800)
    return False


def publish(db,date):
    raw=workbook_bytes(db,date)
    dest=STATE/("MP_Tenders_"+date+".xlsx")
    tmp=dest.with_suffix(".tmp")
    tmp.write_bytes(raw)
    tmp.replace(dest)
    data=parse_workbook(raw)
    token=subprocess.check_output(["gh","auth","token"],text=True).strip()
    digest=queue_import(data,token,os.environ["GITHUB_REPOSITORY"],"tender-data")
    subprocess.run(["gh","workflow","run","collector-import.yml","--ref","main","-f","digest="+digest],
                   cwd=ROOT,check=True)
    print("Queued daily workbook",date,digest)


def main():
    STATE.mkdir(parents=True,exist_ok=True)
    date=datetime.now(IST).date().isoformat()
    completed = True
    with sqlite3.connect(STATE/"records.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS records(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=False)
            context=browser.new_context(viewport={"width":1150,"height":840})
            connect_collector(context,db,date)
            page=context.new_page()
            try:
                for mode in ROUTES:
                    # Re-open a fresh page so the previous mode's state cannot run on the new list.
                    page.close()
                    page=context.new_page()
                    if not collect(page,mode,time.monotonic()+3*3600):
                        completed = False
                        print("Session expired",mode)
                        break
            finally:
                browser.close()
                if db.execute("SELECT 1 FROM records WHERE key LIKE ? LIMIT 1",(date+"/%",)).fetchone():
                    publish(db,date)
                    if completed:
                        (STATE/("queued-"+date)).touch()


if __name__=="__main__":
    main()
