"""Require a verified post-opening check before nightly deletion."""
import csv
import io
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))
DATA_FILES = ('all_tenders_org_detailed.csv', 'tender_details.csv', 'organisation_tenders.csv')


def parse_dt(value):
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    for fmt in ('%d/%b/%Y %I:%M %p', '%d-%b-%Y %I:%M %p', '%d/%m/%Y %I:%M %p',
                '%d-%m-%Y %I:%M %p', '%d/%b/%Y %H:%M', '%d-%b-%Y %H:%M',
                '%d/%m/%Y %H:%M', '%d-%m-%Y %H:%M'):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)
    except ValueError:
        return None


POLICY = 'after-technical-opening'


def timed(value):
    return parse_dt(value) if re.search(r'\d:\d\d', str(value)) else None


def eligible(rows, now, revision=None, retired=False):
    closes, opens, checks, events = set(), set(), [], []
    if revision:
        events.append(timed(revision))
    for r in rows:
        if re.search('cancel|re.?tender|withdraw', str(r.get('Status') or r.get('Tender Status')), re.I):
            return False
        for key in ('Closing Date', 'Bid Submission End Date'):
            if r.get(key):
                closes.add(timed(r[key]))
        for key in ('Technical Opening Date', 'Technical Bid Opening Date', 'Opening Date', 'Bid Opening Date'):
            if r.get(key):
                opens.add(timed(r[key]))
        published = timed(r.get('Corrigendum Published Date'))
        if r.get('Corrigendum Published Date'):
            events.append(published)
        corr = (r.get('Corrigendum') or '').strip().lower()
        positive = corr not in ('', 'no', 'none', 'false', '0') or r.get('Corrigendum Type')
        if positive and not published and not revision:
            return False
        checked = timed(r.get('Corrigendum Last Checked'))
        if checked and checked <= now and (positive or corr in ('no', 'none', 'false', '0')):
            checks.append(checked)
    if len(closes) != 1 or None in closes:
        return False
    close = next(iter(closes))
    if close >= now or any(not stamp or stamp >= close for stamp in events):
        return False
    if None in opens or any(t < close or t >= now for t in opens):
        return False
    if retired:
        return True
    return bool(opens and checks and max(checks) >= max(opens))


def filter_csv(data, remove):
    reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
    kept, removed = [], []
    for row in reader:
        tid = row.get('Tender ID', '').strip()
        if tid in remove:
            removed.append(tid)
        else:
            kept.append(row)
    if not removed:
        return data, []
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=reader.fieldnames)
    writer.writeheader()
    writer.writerows(kept)
    return stream.getvalue().encode('utf-8-sig'), removed


def plan(files, now, audit, previous, only_retired=False):
    groups = {}
    for name in DATA_FILES:
        for r in csv.DictReader(io.StringIO(files.get(name, b'').decode('utf-8-sig'))):
            tid = r.get('Tender ID', '').strip()
            if tid:
                groups.setdefault(tid, []).append(r)
    retired = set(previous.get('retired_tender_ids', [])) if previous.get('policy') == POLICY else set()
    protected = {r['id'] for r in audit.get('cancelled', [])}
    remove = {tid for tid, rows in groups.items() if tid not in protected
              and (not only_retired or tid in retired)
              and eligible(rows, now, audit.get('revisions', {}).get(tid), tid in retired)}
    # Cancellation/retender retention is independent of technical opening.
    if not only_retired:
        for tid, rows in groups.items():
            if tid in protected:
                continue
            terminal = [r for r in rows if re.search('cancel|re.?tender|withdraw', str(r.get('Status') or r.get('Tender Status')), re.I)]
            if not terminal or len(terminal) != len(rows):
                continue
            stamps = [parse_dt(r.get('Cancellation Date') or r.get('Retender Date') or r.get('Status First Observed')) for r in terminal]
            if all(stamps) and all((now.astimezone(IST).date()-t.astimezone(IST).date()).days >= 30 for t in stamps):
                remove.add(tid)
    retired.difference_update(groups.keys() - remove)
    report = dict(status='completed', policy=POLICY, cleaned_at=now.isoformat(), files={},
                  removed=len(remove), retired_tender_ids=sorted(retired | remove))
    updates = {}
    for name in DATA_FILES:
        if name in files:
            data, removed = filter_csv(files[name], remove)
            report['files'][name] = {'removed': len(removed)}
            if removed:
                updates[name] = data
    name = 'data/live_snapshot.json'
    if remove and files.get(name):
        snap = json.loads(files[name])
        snap['tender_ids'] = [t for t in snap.get('tender_ids', []) if t not in remove]
        updates[name] = json.dumps(snap, ensure_ascii=False, indent=2).encode()
    if not only_retired:
        updates['data/cleanup_status.json'] = json.dumps(report, ensure_ascii=False, indent=2).encode()
    return updates, report


def cleanup(root=ROOT, now=None):
    files = {n: (root/n).read_bytes() for n in (*DATA_FILES, 'data/live_snapshot.json',
             'data/cleanup_status.json', 'data/collector_import.json') if (root/n).exists()}
    updates, report = plan(files, now or datetime.now(IST), json.loads(files.get('data/collector_import.json', '{}')),
                           json.loads(files.get('data/cleanup_status.json', '{}')))
    (root/'data').mkdir(exist_ok=True)
    for name, data in updates.items():
        path = root/name
        temp = path.with_suffix('.tmp')
        temp.write_bytes(data)
        temp.replace(path)
    return report


if __name__ == '__main__':
    print(json.dumps(cleanup(), ensure_ascii=False, indent=2))
