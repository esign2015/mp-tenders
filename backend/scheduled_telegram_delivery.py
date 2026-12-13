"""Send daily alerts with Telegram receipts and resumable PDF delivery."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from telegram_scheduler import ROOT, IST, read_json, due_alert


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def deliver(root, mode, key, extraction_result='', alert_module=None):
    if alert_module is None:
        import telegram_alerts as alert_module
    root = Path(root)
    ledger_path = root / 'data/telegram_delivery' / (key.replace(':', '_') + '.json')
    ledger = read_json(ledger_path)
    # Preserve the premature morning receipt, but do not let it suppress the
    # actual evening report or resume against the wrong day's documents.
    if mode == 'evening_new' and ledger.get('operations'):
        try:
            receipt = datetime.fromisoformat(ledger.get('completed_at') or next(iter(ledger['operations'].values()))['sent_at']).astimezone(IST)
            report_date = key.split(':')[0]
            if receipt.date().isoformat() != report_date or receipt.hour < 19:
                ledger_path = ledger_path.with_name(ledger_path.stem + '_evening.json')
                ledger = read_json(ledger_path)
        except (KeyError, TypeError, ValueError, StopIteration):
            pass
    operations = ledger.setdefault('operations', {})
    ledger.update(mode=mode, key=key, extraction_result=extraction_result or 'scheduled-catch-up')
    counters = {'text': 0, 'document': 0}

    def wrapped(kind, sender):
        def send(*args, **kwargs):
            counters[kind] += 1
            operation = f'{kind}:{counters[kind]}'
            if operation in operations:
                return operations[operation]
            result = sender(*args, **kwargs)
            message = result.get('result', {}) if isinstance(result, dict) else {}
            if not message.get('message_id'):
                raise RuntimeError('Telegram delivery receipt missing')
            operations[operation] = {'message_id': message['message_id'], 'sent_at': datetime.now(timezone.utc).isoformat(), 'kind': kind}
            write_json(ledger_path, ledger)
            print(f'Telegram confirmed {mode} {operation}: message_id={message["message_id"]}', flush=True)
            return result
        return send

    attempt = {'attempted_at': datetime.now(timezone.utc).isoformat(), 'mode': mode, 'key': key, 'extraction_result': ledger['extraction_result']}
    try:
        with patch.dict(os.environ, {'NOTIFY_MODE': mode, 'MORNING_EXTRACTION_RESULT': extraction_result}), \
             patch.object(alert_module, 'telegram_message', wrapped('text', alert_module.telegram_message)), \
             patch.object(alert_module, 'telegram_document', wrapped('document', alert_module.telegram_document)):
            if mode == 'admin_collection':
                from signup_alerts import configured_call, private_destination
                destination = private_destination(configured_call, os.getenv('TELEGRAM_ADMIN_CHAT_ID', ''))
                result = alert_module.telegram_message(
                    os.environ['TELEGRAM_BOT_TOKEN'].strip(), destination,
                    '🔔 आज का MP Tender डेटा कलेक्शन करें।\n'
                    'Collector में क्रम से Active Tenders, Corrigendum और Cancelled / Retender चलाएँ। '
                    'फिर Dashboard पर सिंक की स्थिति देखें।\n'
                    'https://tenders.codinglms.xyz/admin/'
                )
            else:
                result = alert_module.main()
                if result not in (None, 0):
                    raise RuntimeError('Telegram alert did not finish')
        kind = 'text' if mode == 'admin_collection' else 'document'
        expected = 2 if mode == 'morning_bundle' else 1
        if sum(value.get('kind') == kind for value in operations.values()) != expected:
            raise RuntimeError('Telegram delivery receipts incomplete')
        ledger['completed_at'] = datetime.now(timezone.utc).isoformat()
        write_json(ledger_path, ledger)
        state_path = root / 'data/telegram_schedule.json'
        state = read_json(state_path)
        state[mode] = key
        state[mode + '_sent_at'] = ledger['completed_at']
        write_json(state_path, state)
        attempt['send_outcome'] = 'success'
        attempt['message_ids'] = [value['message_id'] for value in operations.values()]
    except Exception as exc:
        attempt['send_outcome'] = 'failure'
        attempt['error_type'] = type(exc).__name__
        raise
    finally:
        write_json(root / 'data/telegram_last_attempt.json', attempt)


def main():
    root = ROOT
    extraction_result = os.getenv('MORNING_EXTRACTION_RESULT', '')
    state = read_json(root / 'data/telegram_schedule.json')
    now = datetime.now(IST)
    completion = evening_completion(root, now)
    due = due_alert(read_json(root / 'data/schedule_config.json'), state, now, extraction_result, completion, state.get('evening_new_sent_at'))
    if not due:
        # Keep the monitor consistent with the current copied IDs even on a
        # notification tick with nothing left to send. Rebuild only if counts
        # or the inventory source changed, avoiding timestamp-only commits.
        from inventory_summary import build_summary, write_summary
        current = build_summary(root)['live_verification']
        old = read_json(root/'data/live_count_verification.json')
        fields = ('status','counts_match','portal_tender_count','verified_unique_ids',
                  'dashboard_live_count','closed_or_cancelled_count','inventory_source')
        if any(current.get(field) != old.get(field) for field in fields):
            write_summary(root)
        print('No unsent daily Telegram alert is due.')
        return 0
    _, mode, key = due
    if mode == 'evening_new':
        extraction_result = completion.get('result', 'not-refreshed')
    if mode in {'morning', 'morning_bundle', 'afternoon'} and not extraction_result:
        summary = read_json(root / 'data/inventory_counts.json')
        try:
            stamp = datetime.fromisoformat(summary.get('snapshot_at', '')).astimezone(IST)
            extraction_result = 'success' if stamp.date() == datetime.now(IST).date() else 'not-refreshed'
        except (ValueError, TypeError):
            extraction_result = 'not-refreshed'
    deliver(root, mode, key, extraction_result)
    return 0


def evening_completion(root, now):
    """Wait for a known run; use the fallback if its terminal marker is lost."""
    root = Path(root)
    completion = read_json(root/'data/evening_detail_completion.json')
    start = read_json(root/'data/evening_run_start.json')
    try:
        started = datetime.fromisoformat(start['started_at']).astimezone(IST)
    except (KeyError, TypeError, ValueError):
        return completion
    if (start.get('run_id') and start.get('run_id') != completion.get('run_id')
            and started.date() == now.astimezone(IST).date()
            and 0 <= (now - started).total_seconds() < 6 * 60 * 60
            and (now.astimezone(IST).hour, now.astimezone(IST).minute) < (23, 30)):
        return {**start, 'result': 'in_progress'}
    if start.get('run_id') and start.get('run_id') != completion.get('run_id') and started.date() == now.astimezone(IST).date():
        return {**start, 'result': 'failure'}
    return completion


if __name__ == '__main__':
    raise SystemExit(main())
