"""Shared tender detail queue: short leases, heartbeat and crash recovery.

Requires persistent DATABASE_URL for multi-machine use on Render.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

ID = re.compile(r"^20\\d{2}_[A-Za-z0-9]+_\\d+_\\d+$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS collector_tasks (
 tender_id TEXT PRIMARY KEY,
 state TEXT NOT NULL DEFAULT 'pending',
 worker_id TEXT NOT NULL DEFAULT '',
 lease_id TEXT NOT NULL DEFAULT '',
 lease_until TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 detail_json TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS collector_tasks_state_idx ON collector_tasks(state,lease_until);
"""
def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
def now():
    return datetime.now(timezone.utc)
def setup(conn):
    conn.executescript(SCHEMA)
    conn.commit()
def seed(conn, ids):
    timestamp=iso(now())
    valid=list(dict.fromkeys(x.strip() for x in ids if isinstance(x,str) and ID.fullmatch(x.strip())))[:2000]
    for tid in valid:
        conn.execute("INSERT INTO collector_tasks(tender_id,updated_at) VALUES (?,?) ON CONFLICT(tender_id) DO NOTHING",(tid,timestamp))
    conn.commit()
    return len(valid)
def claim(conn, worker, limit=5):
    limit=max(1,min(5,int(limit)))
    t=now()
    cutoff=iso(t)
    # SQLite's BEGIN IMMEDIATE serializes claimers; Postgres locks rows.
    if conn.postgres:
        conn.execute("BEGIN")
        rows=conn.execute("""SELECT tender_id FROM collector_tasks
          WHERE state='pending' OR (state IN ('leased','captcha') AND lease_until < ?)
          ORDER BY CASE WHEN state='pending' THEN 0 ELSE 1 END, attempts, updated_at
          LIMIT ? FOR UPDATE SKIP LOCKED""",(cutoff,limit)).fetchall()
    else:
        conn.execute("BEGIN IMMEDIATE")
        rows=conn.execute("""SELECT tender_id FROM collector_tasks
          WHERE state='pending' OR (state IN ('leased','captcha') AND lease_until < ?)
          ORDER BY CASE WHEN state='pending' THEN 0 ELSE 1 END, attempts, updated_at LIMIT ?""",(cutoff,limit)).fetchall()
    results=[]
    for r in rows:
        tid=r["tender_id"]
        lease=str(uuid.uuid4())
        conn.execute("""UPDATE collector_tasks SET state='leased',worker_id=?,lease_id=?,
           lease_until=?,updated_at=?,attempts=attempts+1 WHERE tender_id=?""",
           (worker,lease,iso(t+timedelta(minutes=4)),cutoff,tid))
        results.append({"tender_id":tid,"lease_id":lease})
    conn.commit()
    return results
def heartbeat(conn,worker,items,captcha=False):
    t=now();count=0
    for item in items[:5]:
        lease=item.get("lease_id","");tid=item.get("tender_id","")
        if not lease or not tid:continue
        cur=conn.execute("""UPDATE collector_tasks SET lease_until=?,updated_at=?,state=?
          WHERE tender_id=? AND lease_id=? AND worker_id=? AND state IN ('leased','captcha')
          AND lease_until >= ?""",
          (iso(t+timedelta(minutes=10 if captcha else 4)),iso(t),
           "captcha" if captcha else "leased",tid,lease,worker,iso(t)))
        count+=cur.rowcount
    conn.commit()
    return count
def complete(conn,worker,tid,lease,detail):
    import json
    t=iso(now())
    cur=conn.execute("""UPDATE collector_tasks SET state='done',detail_json=?,
        lease_until='',updated_at=? WHERE tender_id=? AND worker_id=?
        AND lease_id=? AND state IN ('leased','captcha') AND lease_until >= ?""",
        (json.dumps(detail,ensure_ascii=False)[:50000],t,tid,worker,lease,t))
    conn.commit()
    return cur.rowcount==1
def stats(conn):
    t=iso(now())
    rows=conn.execute("""SELECT state,COUNT(*) AS n FROM collector_tasks GROUP BY state""").fetchall()
    counts={r["state"]:r["n"] for r in rows}
    expired=conn.execute("""SELECT COUNT(*) AS n FROM collector_tasks
       WHERE state IN ('leased','captcha') AND lease_until < ?""",(t,)).fetchone()["n"]
    return {"total":sum(counts.values()),"states":counts,"expired_reassignable":expired}
