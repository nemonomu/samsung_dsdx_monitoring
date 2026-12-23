"""Attach human decisions to the same saved collection, without altering counts."""
import json
from collections import defaultdict
from datetime import date, timedelta
from django.conf import settings

from apps.dx.dx_layer1.models import RetailNormalReview
from .calculations import OFFSETS


def review_index(start, end):
    result = defaultdict(list)
    # SEA/SEDA inspection happens the next day; source dates stay unchanged.
    for record in RetailNormalReview.objects.filter(
        inspection_date__range=(start, end + timedelta(days=max(OFFSETS.values())))
    ).iterator():
        c = record.context
        if c.get('version') == 2 and c.get('environment') != ('test' if settings.DEBUG else 'production'):
            continue
        key = tuple(c.get(k) for k in ('country', 'product', 'retailer', 'slot', 'source_date', 'batch_id'))
        result[key].append(record)
    return result


def alert_basis(alerts):
    """Ignore wording and the observation-only review label, retain numeric rules."""
    result = []
    for alert in alerts:
        metric = alert.get('metric')
        if metric not in ('main', 'bsr'):
            continue
        status = alert.get('status')
        if metric == 'bsr' and alert.get('exact') and status == 'VOLUME_REVIEW':
            status = 'VOLUME_LOW'
        result.append((metric, alert.get('baseline'), alert.get('actual'),
                       alert.get('rule', 'median_28d' if metric == 'main' else None),
                       bool(alert.get('exact')), status))
    return sorted(result, key=lambda item: item[0])


def _sem_metric_basis(basis, counts):
    # Live deadline alerts and historical alerts use different display labels
    # and representations of the MAIN < BSR rule for the same collected counts.
    return [
        (metric, counts[1] if rule == 'main_lt_bsr' and baseline is None else baseline,
         counts[0] if rule == 'main_lt_bsr' and actual is None else actual,
         rule, exact, 'VOLUME_LOW' if status in ('VOLUME_REVIEW', 'VOLUME_HIGH') else status)
        for metric, baseline, actual, rule, exact, status in basis
    ]


def legacy_review_basis(context, basis, current, *, confirmed=False, deadline=False, previous_alerts=(), current_alerts=()):
    def reasons(alerts, metric=None):
        return sorted((str(a.get('metric')), str(a.get('baseline')), str(a.get('actual')),
                       str(a.get('rule')), bool(a.get('exact')), str(a.get('reason') or ''))
                      for a in alerts if a.get('metric') in ('main', 'bsr')
                      and (metric is None or a.get('metric') == metric))

    if basis == current and not (confirmed and deadline):
        return basis
    if confirmed and deadline and basis and len(basis) == len(current):
        converted = [(*entry[:5], 'VOLUME_LOW' if entry[5] in ('VOLUME_REVIEW', 'VOLUME_HIGH') else entry[5])
                     for entry in basis]
        if converted == current and reasons(previous_alerts) == reasons(current_alerts):
            return current
    # Retiring Costco laundry's fixed BSR rule must not revoke an unchanged
    # MAIN decision from a legacy whole-row review. A confirmed BSR count also
    # stays confirmed when only its policy changes from fixed-100 to median.
    if (context.get('version') == 1 and context.get('country') == 'SEA'
            and context.get('retailer') == 'Costco'
            and context.get('product') in ('LDY', 'LDY_DRYER')
            and any(a[0] == 'bsr' and a[1] == 100 and a[3] == 'fixed_100' and a[4] for a in basis)):
        main = [a for a in basis if a[0] == 'main']
        matched = main if main == [a for a in current if a[0] == 'main'] else []
        if deadline and reasons(previous_alerts, 'main') != reasons(current_alerts, 'main'):
            matched = []
        if confirmed:
            old_bsr = [a for a in basis if a[0] == 'bsr' and a[1] == 100 and a[3] == 'fixed_100' and a[4]]
            matched += [a for a in current if a[0] == 'bsr' and a[3] == 'median_28d'
                        and not a[4] and any(a[2] == old[2] for old in old_bsr)]
        return matched
    return []


def matching_reviews(day, country, product, retailer, slot, index):
    """Resolve winning records, including cancellations, for display and audit."""
    if day.get('state') != 'complete' or day.get('base_status') == 'ERROR' or day.get('refresh_error'):
        return {}
    key = (country, product, retailer, slot, day['date'], day.get('batch_id'))
    candidates = index.get(key, [])
    if not candidates or not day.get('batch_id'):
        return {}
    expected_date = str(date.fromisoformat(day['date']) + timedelta(days=OFFSETS[country]))
    # Resolve each metric independently; a later cancellation also wins over
    # legacy whole-row approvals. Never carry a decision to changed evidence.
    latest = {}
    current_basis = alert_basis(day.get('alerts', []))
    for record in sorted(candidates, key=lambda r: (r.history[-1].get('at', '') if r.history else '', r.pk)):
        c = record.context
        # The most recent decision for the metric supersedes older evidence,
        # including when its counts no longer match the current collection.
        for metric in ([c.get('metric')] if c.get('version') == 2 else ('main', 'bsr')):
            latest.pop(metric, None)
        if c.get('date') != expected_date or c.get('counts', [])[:3] != [day.get(k) for k in ('main', 'bsr', 'total')]:
            continue
        if 'batch_count' in day and c['counts'][3] != day['batch_count']:
            continue
        event = record.history[-1] if record.history else {}
        try:
            parsed = json.loads(c['basis']).get('alerts', [])
            if c.get('version') == 2:
                metric = c.get('metric')
                basis = [tuple(entry) for entry in parsed]
                expected = [entry for entry in current_basis if entry[0] == metric]
                if country == 'SEM':
                    basis = _sem_metric_basis(basis, c['counts'])
                    expected = _sem_metric_basis(expected, c['counts'])
            else:
                basis = legacy_review_basis(c, alert_basis(parsed), current_basis,
                                            confirmed=record.active and event.get('action') == 'confirm',
                                            deadline=day.get('instance_deadline_passed') is True,
                                            previous_alerts=parsed, current_alerts=day.get('alerts', []))
                expected = basis
            if not basis or basis != expected:
                continue
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        for metric in {entry[0] for entry in basis}:
            latest[metric] = (record, event)
    return latest


def attach_review(day, country, product, retailer, slot, index):
    result = dict(day)
    result.pop('review', None)
    result['metric_reviews'] = {}
    latest = matching_reviews(day, country, product, retailer, slot, index)
    if not latest:
        return result
    expected_date = str(date.fromisoformat(day['date']) + timedelta(days=OFFSETS[country]))
    for metric, (record, event) in latest.items():
        if ((record.active and event.get('action') == 'confirm')
                or (not record.active and event.get('action') == 'reject')):
            result['metric_reviews'][metric] = {**{k: event.get(k, '') for k in ('action', 'memo', 'username', 'at')},
                                                 'metrics': [metric], 'inspection_date': expected_date}
    # Compatibility for consumers of whole-row decisions. Partial reviews must
    # never mark a sibling metric normal.
    decisions = result['metric_reviews']
    affected = {entry[0] for entry in alert_basis(day.get('alerts', []))}
    if affected and affected == set(decisions) and len({v['action'] for v in decisions.values()}) == 1:
        result['review'] = {**next(iter(decisions.values())), 'metrics': sorted(affected)}
    return result
