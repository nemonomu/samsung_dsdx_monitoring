"""Read final, producer-published D-DAY receipts from a private directory."""
import json
from datetime import datetime
from pathlib import Path

from django.conf import settings


def read_receipt(country, product, retailer, day, now=None):
    directory = getattr(settings, 'DX_DDAY_RECEIPTS_DIR', None)
    if not directory:
        return None
    name = f'{country}-{product}-{retailer.casefold().replace(" ", "")}'
    folder = Path(directory) / str(day)
    expected = [country, product, retailer.casefold().replace(' ', ''), str(day)]

    def load(path):
        try:
            receipt = json.loads(path.read_text(encoding='utf-8'))
            actual = [receipt['country'], receipt['product'],
                      receipt['retailer'].casefold().replace(' ', ''), receipt['source_date']]
            return receipt if actual == expected else None
        except (OSError, AttributeError, KeyError, TypeError, ValueError):
            return None

    attempts = []
    for path in (folder / f'{name}.attempts').glob('*.json'):
        entry = load(path)
        if not entry:
            continue
        try:
            started = datetime.fromisoformat(entry['started_at'])
            if not started.tzinfo or (now and started > now):
                continue
            if entry.get('state') == 'running' and now:
                expires = datetime.fromisoformat(entry['expires_at'])
                if expires.tzinfo and now < expires:
                    return entry
            attempts.append((started, entry))
        except (KeyError, TypeError, ValueError):
            continue
    if attempts:
        return max(attempts, key=lambda attempt: attempt[0])[1]
    return load(folder / f'{name}.json')


def receipt_state(country, product, retailer, day, now, counts, *, record=None):
    receipt = record if record is not None else read_receipt(country, product, retailer, day, now)
    if receipt is None:
        return None
    try:
        batch = receipt['batch_id']
        if not isinstance(batch, str) or not batch.strip():
            return None
        if receipt.get('state') == 'running':
            started_at = datetime.fromisoformat(receipt['started_at'])
            expires_at = datetime.fromisoformat(receipt['expires_at'])
            if started_at.tzinfo is not None and expires_at.tzinfo is not None and started_at <= now < expires_at:
                return 'running'
            return None
        if receipt.get('state') != 'committed':
            return None
        completed_at = datetime.fromisoformat(receipt['completed_at'])
        count, _, active_batch, main, bsr = counts
        reported = [receipt.get(field) for field in ('count', 'main_count', 'bsr_count')]
        outcome = receipt.get('outcome')
        if (completed_at.tzinfo is not None and completed_at <= now
                and all(type(value) is int and value >= 0 for value in reported)
                and reported == [count, main, bsr]
                and ((outcome == 'loaded' and batch == active_batch) if count
                     else (outcome == 'empty' and not active_batch))):
            return 'committed'
    except (OSError, KeyError, TypeError, ValueError):
        return None
