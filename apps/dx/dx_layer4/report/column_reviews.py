"""Layer 1 column confirmations registered on the report day."""

import logging
from datetime import date, datetime, time, timedelta

from django.utils.dateparse import parse_datetime

from apps.dx.dx_document.manual_catalog import retailer_token
from apps.dx.dx_layer1.collection_issues.queries import daily_batch_ids
from apps.dx.dx_layer1.column_statistics.notes import (
    display_memos, memo_changes, scoped_day_memos, source_keys,
)
from apps.dx.dx_layer1.column_statistics.reviews import (
    KST, Review, context_for, environment, review_comparisons, review_keys,
)

logger = logging.getLogger(__name__)


def _current_comparison(scope):
    data = review_comparisons(*scope)
    day = next(row for row in data['daily'] if row['date'] == str(scope[-1]))
    keys = {row['column']: review_keys(context_for(data, row)) for row in data['comparisons']}
    return keys, set(day.get('batch_ids', ()))


def _unique_confirmations(entries):
    def comparison_key(entry):
        return (entry['country'], entry['product'], entry['retailer'], entry['source_date'],
                entry['column'], entry['baseline'], entry['current'], entry['status'])

    applied = {comparison_key(entry) for entry, _ in entries if entry['state'] == 'applied'}
    seen = set()
    unique = []
    for entry, has_batch_ids in sorted(entries, key=lambda pair: pair[0]['registered_at']):
        comparison = comparison_key(entry)
        if not has_batch_ids and entry['state'] == 'not_applied' and comparison in applied:
            continue
        memo = ' '.join((entry['memo'] or '').split())
        day = entry['source_date']
        if memo.startswith((day + ' ', day + '[')):
            memo = memo[len(day):].lstrip()
        key = (*comparison, entry['state'], memo)
        if memo and key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique


def _attach_report_memos(entries, target_date, env):
    visible = {}
    cutoff = datetime.combine(target_date + timedelta(days=1), time.min, KST)
    for entry in entries:
        key = entry.pop('_memo_key')
        scope = (entry['country'], entry['product'], retailer_token(entry['retailer']),
                 entry['column'], entry['source_date'])
        if scope not in visible:
            country, product, retailer, column, source_date = scope
            day = date.fromisoformat(source_date)
            identity = dict(environment=env, country=country, product=product, retailer=retailer, column=column)
            memos = scoped_day_memos(identity, day, created_before=cutoff)
            visible[scope] = display_memos(memos, memo_changes(identity, day), day)
        texts = []
        for memo in visible[scope]:
            keys = source_keys(memo)
            if key in keys or (entry['state'] == 'applied' and any(
                    note_key.startswith(('note:', 'legacy:')) for note_key in keys)):
                if text := memo['text'].strip():
                    texts.append(text)
        entry['memo'] = '\n'.join(dict.fromkeys(texts))
    return entries


def column_review_report(target_date):
    env = environment()
    records = Review.objects.filter(
        environment=env, source_date__lte=target_date,
    ).values('pk', 'fingerprint', 'source_date', 'context', 'active', 'history')
    entries = []
    comparisons = {}
    source_batches = {}
    for record in records.iterator():
        context = record['context']
        registered_batches = set(context.get('batch_ids') or ())
        history = record['history']
        for index, event in enumerate(history):
            if event.get('action') != 'confirm':
                continue
            timestamp = parse_datetime(event.get('at') or '')
            if not timestamp or timestamp.tzinfo is None:
                continue
            registered_at = timestamp.astimezone(KST)
            if registered_at.date() != target_date:
                continue

            scope = (
                context['country'], context['product'], context['retailer'], record['source_date'],
            )
            active = record['active'] and index == len(history) - 1
            if active and scope not in comparisons:
                try:
                    comparisons[scope] = _current_comparison(scope)
                except Exception:
                    logger.exception('Could not verify current column review for %s', scope)
                    comparisons[scope] = None
            keys, compared_batches = comparisons.get(scope) or ({}, ())

            # The comparison may select only the latest batch. Check the raw
            # data day before treating an unselected batch as deleted.
            batches_unknown = False
            if not registered_batches.issubset(compared_batches):
                if scope not in source_batches:
                    try:
                        source_batches[scope] = set(daily_batch_ids(*scope, scope[-1]).get(str(scope[-1]), ()))
                    except Exception:
                        logger.exception('Could not verify remaining batches for %s', scope)
                        source_batches[scope] = None
                remaining = source_batches[scope]
                if remaining is not None and not registered_batches.issubset(remaining):
                    continue
                batches_unknown = remaining is None

            if batches_unknown or (active and comparisons[scope] is None):
                state = 'unknown'
            elif active:
                state = ('applied' if record['fingerprint'] in keys.get(context['column'], ())
                         else 'not_applied')
            else:
                state = 'cancelled'

            entries.append(({
                'country': scope[0], 'product': scope[1], 'retailer': scope[2],
                'source_date': scope[3].isoformat(), 'column': context['column'],
                'registered_at': registered_at.isoformat(),
                'current': context['current'], 'baseline': context['baseline'],
                'status': context['status'], 'state': state, 'memo': event.get('memo', ''),
                '_memo_key': f"review:{record['pk']}:{index}",
            }, bool(registered_batches)))
    return _attach_report_memos(_unique_confirmations(entries), target_date, env)
