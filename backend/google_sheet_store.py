"""Private Google Sheet storage through an authenticated Apps Script web app.

The Sheet ID is public configuration; credentials stay exclusively on servers.
Never silently fall back to local storage after a configured remote save fails.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import queue
import time
import uuid

import requests

SHEET_ID = '1VHILTCBB-CR0srqOTmaxf0b17wWJCpaOuMpVp_KphKw'
logger = logging.getLogger(__name__)


# Lease one client per in-flight call. Reuse TLS connections across the
# lookup and session save, without sharing cookies or concurrent Session state.
_clients = queue.LifoQueue(maxsize=6)


def _post(url, **kwargs):
    try:
        client = _clients.get_nowait()
    except queue.Empty:
        client = requests.Session()
    try:
        return client.post(url, **kwargs)
    finally:
        client.cookies.clear()
        try:
            _clients.put_nowait(client)
        except queue.Full:
            client.close()


class SheetStoreError(RuntimeError):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


def enabled():
    # Partial configuration is an error, not permission to lose data in SQLite.
    return bool(os.getenv('GOOGLE_SHEETS_WEBAPP_URL') or os.getenv('GOOGLE_SHEETS_SHARED_SECRET'))


def call(action, **fields):
    url = os.getenv('GOOGLE_SHEETS_WEBAPP_URL', '').strip()
    secret = os.getenv('GOOGLE_SHEETS_SHARED_SECRET', '').strip()
    if not re.fullmatch(r'https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec', url) or len(secret) < 32:
        raise SheetStoreError('Google Sheet connection is not configured correctly.')
    payload = json.dumps({'action': action, 'spreadsheet_id': SHEET_ID,
                          'request_id': str(uuid.uuid4()), **fields}, separators=(',', ':'), ensure_ascii=False)
    timestamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), (timestamp+'\n'+payload).encode(), hashlib.sha256).hexdigest()
    envelope = {'timestamp': timestamp, 'payload': payload, 'signature': signature}
    for attempt in range(2):
        started = time.monotonic()
        try:
            # Apps Script cold starts can exceed 20 seconds before replying.
            response = _post(url, json=envelope, timeout=(10, 60))
            if not response.ok:
                raise SheetStoreError('Google Sheet service is unavailable. Please retry.')
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError('Invalid response')
            if not result.get('ok'):
                status = result.get('status', 503)
                raise SheetStoreError(result.get('message', 'Google Sheet save failed.'), status if status in (400, 401, 404, 409, 503) else 503)
            return result
        except (requests.Timeout, requests.ConnectionError) as error:
            logger.warning('Sheet transport action=%s attempt=%s elapsed=%.1fs error=%s',
                           action, attempt + 1, time.monotonic() - started, type(error).__name__)
            if action == 'account_create':
                # A lost reply is not proof that the write failed. Recover only
                # this exact signup, including its original hashed session.
                record = fields.get('record', {})
                try:
                    saved = call('account_get', user_id=record.get('user_id')).get('record')
                except SheetStoreError:
                    saved = None
                if saved and all(saved.get(key) == value for key, value in record.items() if key != 'revision'):
                    return {'ok': True, 'record': saved}
            if attempt == 0:
                continue  # same request_id: remote visit/save is idempotent
            raise SheetStoreError('Google Sheet did not confirm the save. Please retry.') from None
        except (ValueError, requests.RequestException):
            raise SheetStoreError('Google Sheet returned an invalid response. Please retry.') from None
