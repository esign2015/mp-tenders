"""Daily alerts: extraction completion first, with same-day catch-up retries."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'data/schedule_config.json'
STATE = ROOT / 'data/telegram_schedule.json'


def hm(text):
    h, m = [int(x) for x in text.split(':')]
    return h * 60 + m


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def due_alert(cfg, state, now, extraction_result='', completion=None, new_sent_at=None):
    now = now.astimezone(IST)
    if now.date().isoformat() < cfg.get('telegram_schedule_start_date', ''):
        return None
    current = now.hour * 60 + now.minute
    if cfg.get('morning_two_pdfs'):
        date = now.date().isoformat()
        for mode, field, end in (
            ('morning_bundle', 'morning_telegram_ist', '12:00'),
            ('admin_collection', 'admin_collection_reminder_ist', '24:00'),
        ):
            if cfg.get(field):
                target = hm(cfg[field])
                key = f'{date}:{mode}'
                if target <= current < hm(end) and state.get(mode) != key:
                    return target, mode, key
        return None
    due = []
    # These are the only daily channel reports. Legacy All-Tender settings
    # cannot re-enable a fourth report, including during delayed retries.
    for mode, field in (('morning','morning_telegram_ist'), ('afternoon','afternoon_telegram_ist'), ('evening_new','evening_new_telegram_ist')):
        sent_key = state.get(mode)
        if mode == 'evening_new':
            if current < hm('19:00'):
                continue
            try:
                sent_at = datetime.fromisoformat(state.get(mode + '_sent_at', '')).astimezone(IST)
                if sent_at.date() != now.date() or sent_at.hour < 19:
                    sent_key = None
            except (ValueError, TypeError):
                sent_key = None
        delay=cfg.get(mode+'_after_detail_minutes')
        if mode != 'morning' and delay is not None:
            if (completion or {}).get('result') == 'in_progress':
                continue
            try:
                stamp=datetime.fromisoformat((completion or {})['completed_at']).astimezone(IST)
            except (KeyError,ValueError,TypeError):
                stamp = None
            if stamp is not None and (stamp.date()!=now.date() or not (completion or {}).get('run_id') or (mode == 'evening_new' and stamp.hour < 19)):
                stamp = None
            fallback = cfg.get('evening_fallback_ist')
            if stamp is None and not fallback:
                continue
            deadline = stamp+timedelta(minutes=int(delay)) if stamp else now.replace(hour=hm(fallback)//60, minute=hm(fallback)%60, second=0, microsecond=0)
            # Missing/failed/stuck extraction must not suppress the PDFs.
            if fallback:
                cutoff = now.replace(hour=hm(fallback)//60, minute=hm(fallback)%60, second=0, microsecond=0)
                # A real completion wins over the missing-run fallback clock.
                # Do not send at 20:00 while a known evening run is still busy.
                deadline = deadline if stamp else cutoff
            if now<deadline:continue
            target=deadline.hour*60+deadline.minute
            key=f'{now.date().isoformat()}:{mode}'
            if sent_key!=key:due.append((target,mode,key))
            continue
        if not cfg.get(field):
            continue
        target = hm(cfg[field])
        # The first morning snapshot sends immediately on success OR failure.
        if mode == 'morning' and extraction_result and cfg.get('morning_send_after_extraction',True):
            target = hm(cfg.get('morning_snapshot_ist', '08:55'))
        key = f'{now.date().isoformat()}:{mode}'
        # A delayed Actions run must not lose today's notification.
        if current >= target and sent_key != key:
            due.append((target, mode, key))
    return min(due) if due else None


def main():
    state = read_json(STATE)
    result = due_alert(read_json(CONFIG), state, datetime.now(IST), os.getenv('MORNING_EXTRACTION_RESULT', ''),read_json(ROOT/'data/evening_detail_completion.json'),state.get('evening_new_sent_at'))
    if not result:
        print('TELEGRAM_SCHEDULE: no alert due now.')
        return 0
    target, mode, key = result
    print(f'run=true\nmode={mode}\nkey={key}\ntarget={target // 60:02d}:{target % 60:02d}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
