"""Layer 1 column confirmations registered on the report day."""

import logging

from django.utils.dateparse import parse_datetime

from apps.dx.dx_layer1.column_statistics.reviews import (
    KST, Review, context_for, environment, review_comparisons, review_keys,
)

logger = logging.getLogger(__name__)


def column_review_report(target_date):
    records = Review.objects.filter(
        environment=environment(), source_date__lte=target_date,
    ).values('fingerprint', 'source_date', 'context', 'active', 'history')
    entries = []
    comparisons = {}
    for record in records.iterator():
        context = record['context']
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
            state = 'cancelled'
            if record['active'] and index == len(history) - 1:
                if scope not in comparisons:
                    try:
                        data = review_comparisons(*scope)
                        comparisons[scope] = {
                            row['column']: review_keys(context_for(data, row))
                            for row in data['comparisons']
                        }
                    except Exception:
                        logger.exception('Could not verify current column review for %s', scope)
                        comparisons[scope] = None
                current = comparisons[scope]
                if current is None:
                    state = 'unknown'
                else:
                    state = ('applied' if record['fingerprint'] in current.get(context['column'], ())
                             else 'not_applied')

            entries.append({
                'country': scope[0], 'product': scope[1], 'retailer': scope[2],
                'source_date': scope[3].isoformat(), 'column': context['column'],
                'registered_at': registered_at.isoformat(),
                'current': context['current'], 'baseline': context['baseline'],
                'status': context['status'], 'state': state, 'memo': event.get('memo', ''),
            })
    return sorted(entries, key=lambda entry: entry['registered_at'])
