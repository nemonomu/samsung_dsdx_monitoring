"""Recreate the deadline verdict on the server for metric review."""
from .calculations import exact_bsr


def _compare(metric, current, rule):
    if not isinstance(current, int) or isinstance(current, bool) or current < 0:
        return None
    if rule:
        baseline = rule.get('baseline')
        fixed = metric == 'bsr' and rule.get('rule') == 'fixed_100' and baseline == 100
        median = rule.get('rule') in (('median_28d', 'median_first_5d') if metric == 'bsr' else ('median_28d',))
        valid = isinstance(baseline, (int, float)) and baseline > 0 and (fixed or (
            median and isinstance(rule.get('days'), (int, float)) and rule['days'] >= 5
            and isinstance(rule.get('low_percent'), (int, float))))
        if valid:
            change = (current - baseline) * 100
            bad = (current != baseline if rule.get('exact') else current < baseline) if fixed else (
                change <= -baseline * rule['low_percent']
                or (rule.get('review_percent') is not None and change <= -baseline * rule['review_percent'])
                or (rule.get('high_percent') is not None and change >= baseline * rule['high_percent']))
            if not bad:
                return False
            if fixed:
                reason = f'BSR 기준 100개 / 수집 {current}개 / 기준 불일치'
            else:
                direction = ('이상 감소' if change <= -baseline * rule['low_percent'] else
                             '이상 감소 / 확인 필요' if rule.get('review_percent') is not None and change <= -baseline * rule['review_percent'] else
                             '이상 증가' if metric == 'bsr' and rule.get('high_status') == 'VOLUME_LOW' else '이상 증가 / 확인 필요')
                percent = (rule['low_percent'] if direction == '이상 감소' else
                           rule['review_percent'] if direction.startswith('이상 감소') else rule['high_percent'])
                period = '최초 5일' if rule.get('rule') == 'median_first_5d' else '과거'
                reason = f'{metric.upper()} {period} 중앙값 {baseline:g}개 / 수집 {current}개 / {percent}% {direction}'
            return {'metric': metric, 'baseline': baseline, 'actual': current,
                    'rule': rule.get('rule'), 'exact': bool(rule.get('exact')), 'status': 'VOLUME_LOW', 'reason': reason}
    fallback = 300 if metric == 'main' else 100
    return False if current == fallback else {'metric': metric, 'actual': current, 'status': 'VOLUME_LOW',
                                              'reason': f'{metric.upper()} 기준 {fallback}건 / 수집 {current}건'}


def apply_instance_verdict(row, country):
    expired = row.get('instance_deadline_passed')
    if country == 'TSE' or not isinstance(expired, bool) or row.get('preview_mode') or row.get('state') == 'error':
        return row
    rules = row.get('rules') if row.get('observation_state') == 'ready' else {}
    main, bsr = row.get('main'), row.get('bsr')
    main_alert = _compare('main', main, (rules or {}).get('main'))
    bsr_rule = {'rule': 'fixed_100', 'baseline': 100, 'exact': True} if exact_bsr(row, country) else (rules or {}).get('bsr')
    bsr_alert = False if row.get('bsr_applicable') is False else _compare('bsr', bsr, bsr_rule)
    if main_alert is None or bsr_alert is None:
        return row
    mismatch = row.get('bsr_applicable') is not False and main < bsr
    received = any((row.get(key) or 0) > 0 for key in ('main', 'bsr', 'total', 'collected_count'))
    normal = received and not mismatch and main_alert is False and bsr_alert is False
    if not normal and not expired:
        return row
    alerts = [alert for alert in (main_alert, bsr_alert) if isinstance(alert, dict)]
    if mismatch:
        alerts.append({'metric': 'main', 'status': 'VOLUME_LOW', 'rule': 'main_lt_bsr',
                       'reason': f'MAIN {main}건 / BSR {bsr}건 / MAIN이 BSR보다 적음'})
    return {**row, 'complete': True, 'state': 'complete', 'verification_state': 'ready', 'alerts': alerts}
