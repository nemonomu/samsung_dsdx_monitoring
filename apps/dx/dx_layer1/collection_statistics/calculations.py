"""Pure calculations shared by saved statistics and live collection reads."""
from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from apps.common.subsidiaries import COUNTRY_CODES, INSPECTION_OFFSETS
from apps.common.dryer_onboarding import (config as dryer_config, OPERATIONAL_FROM,
    is_preview, initial_bsr_policy as dryer_initial_bsr_policy, operating_history)
from apps.dx.dx_layer1.common.retail_verification import verification_state
from apps.dx.dx_layer1.retail import costco, bestbuy_dryer, homedepot_dryer, lowes_dryer
from apps.common.seib_retail import (CARREFOUR_OBSERVATION_START, CARREFOUR_START,
                                    FIRST_SOURCE_DATE as SEIB_START_DATE,
                                    ECI_APPLIANCE_START, carrefour_observation_day,
                                    is_carrefour_tv, is_eci_appliance)
from apps.common.seuk_retail import FIRST_SOURCE_DATE as SEUK_START_DATE
from apps.common.sem_retail import sem_start_date, sem_tv_observation_retailer
from apps.dx.dx_layer1.seg_retail.sources import EXPERT_START_DATE, MEDIAMARKT_DRYER_START_DATE
from apps.dx.dx_layer1.siel_retail import jiomart
from apps.dx.dx_layer1.seuk_retail.sources import TV_START, new_tv_retailer

COUNTRIES = COUNTRY_CODES
OFFSETS = {country: -INSPECTION_OFFSETS[country] for country in COUNTRIES}
SOURCE_START_DATES = {'SEIB': SEIB_START_DATE, 'SEUK': SEUK_START_DATE}
METRICS = ('main', 'bsr', 'total')
PENDING = {'PENDING', 'COLLECTING', 'ANALYZING', 'VERIFYING'}


def row_key(row):
    return (row['product'], row['retailer'], row['slot'])


def normalize_check(check, country, inspection_date):
    """Reuse the exact daily counts already used by Layer1, without adding ranks."""
    source_day = inspection_date - timedelta(days=OFFSETS[country])
    rows = []
    for category in check.get('categories', []):
        product = str(category.get('name') or category.get('category', '')).upper()
        if product not in ('TV', 'REF', 'LDY') and not (country in ('SEA', 'SEG', 'SEM', 'SEIB', 'SEUK') and product == 'LDY_DRYER'):
            continue
        slots = category.get('time_slots') or [{'name': 'daily', 'retailers': category.get('retailers', [])}]
        for slot in slots:
            for retailer in slot.get('retailers', []):
                name = retailer['retailer']
                eci_appliance = country == 'SEIB' and is_eci_appliance(product, name)
                if country in SOURCE_START_DATES and source_day < SOURCE_START_DATES[country]:
                    continue
                if eci_appliance and source_day < ECI_APPLIANCE_START and not retailer.get('preview_mode'):
                    continue
                if country == 'SEM' and product == 'LDY_DRYER' and source_day < sem_start_date('sem_ldy_dryer', name):
                    continue
                if country == 'SEA' and lowes_dryer.matches(product, name) and not lowes_dryer.enabled(source_day):
                    continue
                if country == 'SEA' and homedepot_dryer.matches(product, name) and not homedepot_dryer.enabled(source_day):
                    continue
                if country == 'SEA' and bestbuy_dryer.matches(product, name) and not bestbuy_dryer.enabled(source_day):
                    continue
                if country == 'SEG' and name == 'Expert' and source_day < EXPERT_START_DATE:
                    continue
                seg_mediamarkt_dryer = country == 'SEG' and product == 'LDY_DRYER' and name == 'Mediamarkt'
                if seg_mediamarkt_dryer and source_day < MEDIAMARKT_DRYER_START_DATE:
                    continue
                if country == 'SEA' and name == 'Costco' and not costco.enabled(source_day, product):
                    continue
                if country == 'SEA' and name == 'HomeDepot' and source_day < date(2026, 9, 20):
                    continue
                items = {item['name']: int(item.get('count') or 0) for item in retailer.get('items', [])}
                total = next((retailer[key] for key in ('raw_count', 'actual', 'count', 'total')
                              if retailer.get(key) is not None), 0)
                collected_count = int(total or 0)
                if country in ('SEM', 'TSE', 'SEIB', 'SEUK') and retailer.get('actual') is not None:
                    total = retailer['actual']
                verification = verification_state(check, slot, retailer)
                complete = verification == 'ready'
                status = retailer.get('status', 'UNASSESSED')
                rows.append({
                    'product': product, 'retailer': name, 'slot': slot.get('name') or 'daily',
                    'main': int(retailer.get('main_count', items.get('Main Rank', 0)) or 0),
                    'bsr': int(retailer.get('bsr_count', items.get('BSR Rank', 0)) or 0),
                    'total': int(total or 0), 'batch_id': str(retailer.get('batch_id') or ''),
                    'collected_count': collected_count,
                    'verification_state': verification,
                    'complete': complete, 'base_status': status,
                    'baseline_eligible': complete and int(total or 0) > 0 and status != 'ERROR',
                    'active_from': (str(SOURCE_START_DATES[country]) if country in SOURCE_START_DATES else str(sem_start_date('sem_ldy_dryer', name)) if country == 'SEM' and product == 'LDY_DRYER' else str(EXPERT_START_DATE) if country == 'SEG' and name == 'Expert'
                                    else str(MEDIAMARKT_DRYER_START_DATE) if seg_mediamarkt_dryer
                                    else str(lowes_dryer.FIRST_SOURCE_DATE) if country == 'SEA' and lowes_dryer.matches(product, name)
                                    else str(homedepot_dryer.FIRST_SOURCE_DATE) if country == 'SEA' and homedepot_dryer.matches(product, name)
                                    else str(bestbuy_dryer.FIRST_SOURCE_DATE) if country == 'SEA' and bestbuy_dryer.matches(product, name)
                                    else str(costco.first_source_date(product)) if country == 'SEA' and name == 'Costco'
                                    else '2026-09-20' if country == 'SEA' and name == 'HomeDepot' else None),
                })
                if country in SOURCE_START_DATES:
                    rows[-1]['source_date_basis'] = 'db_original'
                if retailer.get('observation_start'):
                    rows[-1].update(active_from=retailer['observation_start'], source_date_basis='db_original')
                if country == 'SEIB' and is_carrefour_tv(product, name):
                    rows[-1].update(active_from=str(CARREFOUR_START), source_date=str(source_day))
                if new_tv_retailer(country, product, name):
                    rows[-1]['active_from'] = str(TV_START)
                if eci_appliance:
                    rows[-1]['active_from'] = str(ECI_APPLIANCE_START)
                    if retailer.get('preview_mode'):
                        rows[-1].update(preview_mode=True, complete=False, baseline_eligible=False,
                                        verification_state='pending')
                if jiomart.matches(country, product, name):
                    rows[-1].update(active_from=str(jiomart.START), source_date_basis=jiomart.DATE_BASIS)
                    if retailer.get('preview_mode'):
                        rows[-1].update(preview_mode=True, complete=False, baseline_eligible=False,
                                        verification_state='pending')
                if seg_mediamarkt_dryer:
                    rows[-1]['source_date_basis'] = 'db_original'
                if dryer_config(country, product, name):
                    preview = is_preview(country, product, name, source_day)
                    rows[-1].update(active_from=str(OPERATIONAL_FROM), source_date_basis='db_original',
                                    preview_mode=preview, country=country)
                    if preview:
                        rows[-1].update(complete=False, baseline_eligible=False, verification_state='pending')
                if 'batch_count' in retailer:
                    rows[-1]['batch_count'] = retailer['batch_count']
                if 'bsr_applicable' in retailer:
                    rows[-1]['bsr_applicable'] = retailer['bsr_applicable']
                if 'instance_deadline_passed' in retailer:
                    rows[-1]['instance_deadline_passed'] = retailer['instance_deadline_passed']
                if country == 'SEM' and product == 'LDY_DRYER':
                    rows[-1]['source_date_basis'] = 'db_original'
                if country == 'SEA' and (name in ('Costco', 'HomeDepot') or lowes_dryer.matches(product, name)):
                    rows[-1]['source_date_basis'] = 'db_original'
    return sorted(rows, key=row_key)


BSR_POLICY_VERSION = 9
MAIN_POLICY_VERSION = 4
MAIN_CHANGE_PERCENT = 30
MAIN_REVIEW_PERCENT = 15
OBSERVATION_POLICY_VERSION = 1
MINIMUM_DAYS = 5


def initial_bsr_start(country, product, retailer):
    if new_tv_retailer(country, product, retailer):
        return TV_START
    if dryer_initial_bsr_policy(country, product, retailer):
        return OPERATIONAL_FROM


def observation_key(row):
    # Observation belongs to a retailer/product, regardless of collection slots.
    return (row['product'], row['retailer'])


def observation_eligible(row):
    return (not row.get('preview_mode') and row.get('complete') and row.get('base_status') != 'ERROR'
            and not row.get('refresh_error')
            and any((row.get(metric) or 0) > 0 for metric in (*METRICS, 'collected_count')))


def remember_observation(days, rows, source_date):
    for row in rows:
        key = observation_key(row)
        if observation_eligible(row) and len(days[key]) < MINIMUM_DAYS:
            days[key].add(source_date)


def remember_initial_bsr(samples, rows, source_date, country):
    """Accumulate the first five distinct completed source dates, in date order."""
    for row in rows:
        start = initial_bsr_start(country, row['product'], row['retailer'])
        if (start and str(source_date) >= str(start)
                and operating_history(row, country, source_date) and observation_eligible(row)
                and isinstance(row.get('bsr'), int) and row['bsr'] >= 0):
            days = samples.setdefault(row_key(row), {})
            if source_date in days or len(days) < MINIMUM_DAYS:
                days[source_date] = row['bsr']


def initial_bsr_basis(row, *, use_recent_median=False):
    samples = row.get('bsr_initial_samples', [])
    if len(samples) != MINIMUM_DAYS or len({s['date'] for s in samples}) != MINIMUM_DAYS:
        return None
    values = [s['value'] for s in samples]
    if all(value == 100 for value in values):
        value, rule = 100, 'fixed_100'
    elif use_recent_median:
        return {'rule': 'median_28d'}
    elif all(0 <= value < 100 for value in values) and median(values) > 0:
        value, rule = median(values), 'median_first_5d'
    else:
        return None
    return {'value': value, 'days': MINIMUM_DAYS, 'rule': rule, 'origin': 'first_5_days'}


def tiered_bsr(row, country):
    retailer = str(row['retailer']).strip().casefold()
    product = row['product']
    return (new_tv_retailer(country, product, retailer)
            or (country == 'SEIB' and retailer == 'mediamarkt')
            or (country == 'SEA' and retailer == 'lowes' and product in ('REF', 'LDY', 'LDY_DRYER'))
            or (retailer == 'amazon' and product in {
                'SEA': ('TV',), 'SIEL': ('TV', 'REF', 'LDY'), 'SEG': ('TV', 'REF'),
            }.get(country, ())))


def bidirectional_bsr(row, country):
    """Costco laundry alone treats both 30% decreases and increases as abnormal."""
    return (country == 'SEA' and str(row['retailer']).strip().casefold() == 'costco'
            and str(row['product']).upper() in ('LDY', 'LDY_DRYER'))


def variable_bsr(row, country):
    if jiomart.matches(country, row['product'], row['retailer']):
        return True
    if country == 'SEIB' and is_eci_appliance(row['product'], row['retailer']):
        return True
    if country == 'SEA' and str(row['retailer']).strip().casefold() == 'homedepot':
        return True
    if country == 'SEM' and row['product'] == 'TV' and sem_tv_observation_retailer('sem_tv', row['retailer']):
        return True
    return (country == 'SEA' and str(row['retailer']).strip().casefold() == 'costco'
            and str(row['product']).upper() in ('TV', 'LDY', 'LDY_DRYER')) or tiered_bsr(row, country) or (
        country == 'SEM' and str(row['retailer']).strip().casefold() in ('homedepot', 'coppel'))


def exact_bsr(row, country):
    if country == 'SEA' and bestbuy_dryer.matches(row['product'], row['retailer']):
        return True
    if (country == 'SEA' and str(row['retailer']).strip().casefold() == 'costco'
            and str(row['product']).upper() in ('TV', 'LDY', 'LDY_DRYER')):
        return False
    return (country, str(row['retailer']).strip().casefold()) in {
        ('SEA', 'costco'), ('SEG', 'expert'), ('SEUK', 'currys')}


def _bsr_basis(row, history, country, saved_basis=None):
    """A prior-day reference does not depend on today's receipt or completion."""
    variable = variable_bsr(row, country)
    rule = 'median_28d' if variable else 'fixed_100'
    if row.get('observation_state') in ('observing', 'unknown') and not exact_bsr(row, country):
        return None
    if variable and saved_basis is not None:
        if (saved_basis.get('rule') != rule or saved_basis.get('days', 0) < MINIMUM_DAYS
                or saved_basis.get('value', 0) <= 0):
            return None
        return dict(saved_basis)
    elif variable:
        days = {}
        for index, old in enumerate(history):
            if (old.get('complete') and old.get('bsr') is not None and old['bsr'] > 0
                    and not any(a.get('metric') == 'bsr' and a.get('status') in ('VOLUME_LOW', 'VOLUME_REVIEW')
                                and a.get('rule') != 'fixed_100'
                                for a in old.get('alerts', []))):
                days[old.get('source_date', index)] = old['bsr']
        if len(days) < MINIMUM_DAYS:
            return None
        baseline = median(days.values())
        basis = {'value': baseline, 'days': len(days), 'rule': rule}
    else:
        baseline = 100
        basis = {'value': baseline, 'days': 0, 'rule': rule}
    return basis


def _compare_bsr(row, history, country, *, saved_basis=None):
    """Retain the historical reference even while a collection is absent."""
    if initial_bsr_start(country, row['product'], row['retailer']):
        seuk_tv = new_tv_retailer(country, row['product'], row['retailer'])
        basis = (initial_bsr_basis(row, use_recent_median=seuk_tv)
                 if row.get('observation_state') == 'ready' else None)
        rule = basis['rule'] if basis else 'policy_pending'
        if rule == 'median_28d':
            history = [r for r in history if str(r.get('source_date', '')) >= str(TV_START)]
            basis = _bsr_basis(row, history, country, saved_basis)
    else:
        rule = 'median_28d' if variable_bsr(row, country) else 'fixed_100'
        basis = _bsr_basis(row, history, country, saved_basis)
    variable = rule in ('median_first_5d', 'median_28d')
    if not row['complete'] or row.get('base_status') == 'ERROR' or row.get('refresh_error'):
        return rule, 'pending', basis, None
    if all((row.get(metric) or 0) == 0 for metric in (*METRICS, 'collected_count')):
        return rule, 'missing', basis, None
    if row.get('observation_state') in ('observing', 'unknown') and not exact_bsr(row, country):
        return rule, row['observation_state'], basis, None
    if rule == 'policy_pending':
        return 'policy_pending', 'policy_pending', None, None
    current = row.get('bsr')
    if current is None or basis is None:
        return rule, 'insufficient', basis, None
    baseline = basis['value']
    tiered = variable and tiered_bsr(row, country)
    threshold = 15 if tiered else 30
    low = (current != 100 if exact_bsr(row, country) else (baseline - current) * 100 >= baseline * threshold
           if variable else current < baseline)
    alert = None
    if low:
        review = tiered and (baseline - current) * 100 < baseline * 20
        threshold = 15 if review else 20 if tiered else 30
        alert = {'metric': 'bsr', 'baseline': baseline, 'actual': current,
                 'exact': exact_bsr(row, country),
                 'percent': round((current - baseline) * 100 / baseline, 1),
                 'status': 'VOLUME_REVIEW' if review else 'VOLUME_LOW', 'rule': rule,
                 'reason': (f'BSR 기준 100개 / 수집 {current}개 / 기준 불일치' if exact_bsr(row, country) else f'BSR 기준 100개 / 수집 {current}개 / {100-current}개 부족'
                            if not variable else
                            f'BSR {"최초 5일" if rule == "median_first_5d" else "과거"} 중앙값 {baseline:g}개 / 수집 {current}개 / {threshold}% 이상 감소'
                            + (' / 확인 필요' if review else ''))}
    elif bidirectional_bsr(row, country) and (current - baseline) * 100 >= baseline * 30:
        # VOLUME_LOW is the existing red abnormal severity; direction carries
        # the increase so MAIN's blue VOLUME_HIGH review policy stays unchanged.
        alert = {'metric': 'bsr', 'baseline': baseline, 'actual': current,
                 'exact': False, 'direction': 'increase',
                 'percent': round((current - baseline) * 100 / baseline, 1),
                 'status': 'VOLUME_LOW', 'rule': rule,
                 'reason': f'BSR 과거 중앙값 {baseline:g}개 / 수집 {current}개 / 30% 이상 증가'}
    return rule, 'ready', basis, alert


def current_bsr_decision(row, country):
    """Reapply current thresholds using stored counts and a valid median only.

    Legacy fixed baselines cannot stand in for history. The offline collector
    rebuilds them; until then their BSR comparison is insufficient.
    """
    candidate = {**row, 'complete': row.get('complete', row.get('state') == 'complete')}
    if row.get('state', 'complete') != 'complete':
        candidate['complete'] = False
    saved_basis = row.get('baselines', {}).get('bsr', {}) if variable_bsr(row, country) else None
    rule, state, basis, alert = _compare_bsr(candidate, [], country, saved_basis=saved_basis)
    baselines = {k: v for k, v in row.get('baselines', {}).items() if k != 'bsr'}
    if basis is not None:
        baselines['bsr'] = basis
    alerts = [a for a in row.get('alerts', []) if a.get('metric') != 'bsr']
    if alert:
        alerts.append(alert)
    return {**row, 'baselines': baselines, 'alerts': alerts,
            'bsr_rule': rule, 'bsr_comparison_state': state}


def _main_alert(current, basis):
    """Compare MAIN against its prior median before rounding."""
    baseline = basis.get('value', 0)
    if current is None or baseline <= 0 or basis.get('days', 0) < MINIMUM_DAYS:
        return None
    change = (current - baseline) * 100
    if change <= -baseline * MAIN_CHANGE_PERCENT:
        status = 'VOLUME_LOW'
    elif change <= -baseline * MAIN_REVIEW_PERCENT:
        status = 'VOLUME_REVIEW'
    elif change >= baseline * MAIN_CHANGE_PERCENT:
        status = 'VOLUME_HIGH'
    else:
        return None
    percent = change / baseline
    return {'metric': 'main', 'baseline': baseline, 'actual': current,
            'percent': round(percent, 1), 'status': status,
            'reason': f'MAIN 과거 중앙값 {baseline:g}개 / 수집 {current}개 / '
                      + ('30% 이상 감소' if status == 'VOLUME_LOW' else
                         '15% 이상 30% 미만 감소 / 확인 필요' if status == 'VOLUME_REVIEW' else
                         '30% 이상 증가 / 확인 필요')}


def comparison_rules(row, country):
    """Supply historical bases and current policy for evaluating live counts."""
    if row.get('observation_state') != 'ready':
        return {'bsr': {'baseline': 100, 'days': 0, 'rule': 'fixed_100', 'exact': True}} if exact_bsr(row, country) else {}
    rules = {}
    for metric in ('main', 'bsr'):
        if metric == 'bsr' and initial_bsr_start(country, row['product'], row['retailer']):
            seuk_tv = new_tv_retailer(country, row['product'], row['retailer'])
            basis = row.get('baselines', {}).get('bsr') if seuk_tv else initial_bsr_basis(row)
            if basis:
                tiered = seuk_tv and basis['rule'] == 'median_28d'
                rules[metric] = {'baseline': basis['value'], 'days': basis['days'],
                                 'rule': basis['rule'], 'origin': basis.get('origin'), 'exact': False,
                                 'low_percent': 20 if tiered else 30,
                                 'review_percent': 15 if tiered else None, 'high_percent': None}
            continue
        variable = metric == 'main' or variable_bsr(row, country)
        basis = row.get('baselines', {}).get(metric, {})
        if variable:
            if basis.get('days', 0) < MINIMUM_DAYS or basis.get('value', 0) <= 0:
                continue
            if metric == 'bsr' and basis.get('rule') != 'median_28d':
                continue
        else:
            basis = {'value': 100, 'days': 0, 'rule': 'fixed_100'}
        rules[metric] = {
            'exact': metric == 'bsr' and exact_bsr(row, country),
            'baseline': basis['value'], 'days': basis['days'],
            'rule': 'median_28d' if variable else 'fixed_100',
            'low_percent': (20 if tiered_bsr(row, country) else 30) if metric == 'bsr' else MAIN_CHANGE_PERCENT,
            'review_percent': MAIN_REVIEW_PERCENT if metric == 'main' else 15 if tiered_bsr(row, country) else None,
            'high_percent': MAIN_CHANGE_PERCENT if metric == 'main' else None,
        }
        if metric == 'bsr' and bidirectional_bsr(row, country):
            rules[metric].update(high_percent=30, high_status='VOLUME_LOW')
    return rules


def _main_bsr_alert(row):
    main, bsr = row.get('main'), row.get('bsr')
    if (not row.get('complete', row.get('state') == 'complete')
            or row.get('state', 'complete') != 'complete'
            or row.get('base_status') == 'ERROR' or row.get('refresh_error')
            or row.get('bsr_applicable') is False
            or not isinstance(main, int) or not isinstance(bsr, int)
            or not 0 <= main < bsr):
        return None
    return {'metric': 'main', 'baseline': bsr, 'actual': main,
            'percent': round((main - bsr) * 100 / bsr, 1),
            'status': 'VOLUME_LOW', 'rule': 'main_lt_bsr',
            'reason': f'MAIN {main}건 / BSR {bsr}건 / MAIN이 BSR보다 적음'}


def current_volume_decision(row, country):
    """Reapply MAIN and BSR policies to stored baselines without database writes."""
    if row.get('preview_mode'):
        return {**row, 'alerts': [], 'baselines': {}, 'comparison_state': 'preview', 'bsr_comparison_state': 'preview'}
    if country == 'SEIB' and is_carrefour_tv(row.get('product'), row.get('retailer')):
        elapsed = carrefour_observation_day(row.get('source_date') or row.get('date'))
        if elapsed:
            return {**row, 'observation_state': 'observing', 'observation_days': elapsed,
                    'observation_prior_days': elapsed - 1, 'alerts': [], 'baselines': {},
                    'comparison_state': 'observing', 'bsr_comparison_state': 'observing'}
    if 'verification_state' not in row and row.get('state') == 'pending':
        received = any((row.get(metric) or 0) > 0 for metric in (*METRICS, 'collected_count'))
        row = {**row, 'verification_state': 'waiting' if received else 'collecting'}
    if 'observation_state' not in row:
        # A saved median proves sufficient prior history. Otherwise wait for the
        # offline rebuild; a missing snapshot is not evidence of a new retailer.
        proven = any(b.get('days', 0) >= MINIMUM_DAYS for b in row.get('baselines', {}).values())
        row = {**row, 'observation_state': 'ready' if proven else 'unknown'}
    result = current_bsr_decision(row, country)
    rank_alert = _main_bsr_alert(row)
    rank_alerts = [rank_alert] if rank_alert else []
    if row['observation_state'] != 'ready':
        if exact_bsr(row, country):
            return {**result, 'alerts': [a for a in result['alerts'] if a.get('metric') == 'bsr'] + rank_alerts,
                    'baselines': {k: v for k, v in result['baselines'].items() if k == 'bsr'},
                    'comparison_state': row['observation_state']}
        return {**result, 'alerts': rank_alerts, 'baselines': {},
                'comparison_state': row['observation_state']}
    alerts = [a for a in result.get('alerts', []) if a.get('metric') == 'bsr']
    if (row.get('complete', row.get('state') == 'complete')
            and row.get('state', 'complete') == 'complete'
            and row.get('base_status') != 'ERROR' and not row.get('refresh_error')):
        alert = _main_alert(row.get('main'), row.get('baselines', {}).get('main', {}))
        if alert:
            alerts.insert(0, alert)
    baselines = {k: v for k, v in result.get('baselines', {}).items() if k in ('main', 'bsr')}
    ready = len(comparison_rules({**result, 'baselines': baselines}, country)) == 2
    state = ('pending' if not row.get('complete', row.get('state') == 'complete') else
             'policy_pending' if result['bsr_comparison_state'] == 'policy_pending' else
             'ready' if ready else 'insufficient')
    return {**result, 'alerts': alerts + rank_alerts, 'baselines': baselines, 'comparison_state': state}


def compare_rows(rows, history, country=None, *, observed_dates=None, prior_observation_counts=None,
                 initial_bsr_samples=None):
    """history contains only the previous 28 source dates, never the target day."""
    if country == 'SEUK':
        history = [r for r in history if r.get('source_date', '') >= str(SEUK_START_DATE)]
    if country == 'SEIB':
        history = [r for r in history if not is_eci_appliance(r['product'], r['retailer'])
                   or str(r.get('source_date', '')) >= str(ECI_APPLIANCE_START)]
        history = [r for r in history if not is_carrefour_tv(r['product'], r['retailer'])
                   or str(r.get('source_date', '')) >= str(CARREFOUR_OBSERVATION_START)]
    history = [r for r in history if operating_history(r, country, r.get('source_date', ''))]
    if initial_bsr_samples is None:
        initial_bsr_samples = {}
        for old in sorted(history, key=lambda r: r.get('source_date', '')):
            if old.get('source_date'):
                remember_initial_bsr(initial_bsr_samples, [old], old['source_date'], country)
    groups = defaultdict(list)
    for old in history:
        # Legacy minimum-count failures are not part of the MAIN/BSR policy.
        eligible = old.get('baseline_eligible') or old.get('base_status') in ('CRITICAL', 'WARNING', 'REVIEW')
        if eligible and observation_eligible(old):
            groups[row_key(old)].append(old)
    if observed_dates is None:
        observed_dates = defaultdict(set)
        for index, old in enumerate(history):
            remember_observation(observed_dates, [old], old.get('source_date', index))
    collected_today = {observation_key(row) for row in rows if observation_eligible(row)}
    result = []
    for row in rows:
        if row.get('preview_mode'):
            result.append({**row, 'baselines': {}, 'alerts': [], 'comparison_state': 'preview',
                           'observation_state': 'preview', 'observation_days': 0, 'observation_prior_days': 0,
                           'bsr_rule': 'preview', 'bsr_comparison_state': 'preview',
                           'bsr_policy_version': BSR_POLICY_VERSION, 'main_policy_version': MAIN_POLICY_VERSION,
                           'observation_policy_version': OBSERVATION_POLICY_VERSION})
            continue
        prior_days = min(MINIMUM_DAYS, max(len(observed_dates.get(observation_key(row), ())),
                        (prior_observation_counts or {}).get(observation_key(row), 0)))
        observing = prior_days < MINIMUM_DAYS
        if country == 'SEIB' and is_carrefour_tv(row['product'], row['retailer']):
            elapsed = carrefour_observation_day(row.get('source_date'))
            if elapsed:
                result.append({**current_volume_decision(row, country),
                               'bsr_policy_version': BSR_POLICY_VERSION,
                               'main_policy_version': MAIN_POLICY_VERSION,
                               'observation_policy_version': OBSERVATION_POLICY_VERSION})
                continue
            observing = False
        row = {**row, 'observation_state': 'observing' if observing else 'ready',
               'observation_days': min(MINIMUM_DAYS, prior_days + (observation_key(row) in collected_today)),
               'observation_prior_days': prior_days,
               'observation_policy_version': OBSERVATION_POLICY_VERSION}
        if initial_bsr_start(country, row['product'], row['retailer']):
            row['bsr_initial_samples'] = [{'date': day, 'value': value} for day, value in
                                         sorted(initial_bsr_samples.get(row_key(row), {}).items())]
        baselines, alerts = {}, []
        if not observing:
            values = list({old.get('source_date', index): old['main']
                           for index, old in enumerate(groups[row_key(row)])
                           if (old.get('main') or 0) > 0}.values())
            if len(values) >= MINIMUM_DAYS:
                baselines['main'] = {'value': median(values), 'days': len(values)}
                if row['complete'] and row.get('base_status') != 'ERROR' and not row.get('refresh_error'):
                    alert = _main_alert(row.get('main'), baselines['main'])
                    if alert:
                        alerts.append(alert)
        bsr_rule, bsr_state, bsr_basis, bsr_alert = _compare_bsr(
            row, groups[row_key(row)], country or row.get('country'))
        if bsr_basis is not None:
            baselines['bsr'] = bsr_basis
        if bsr_alert:
            alerts.append(bsr_alert)
        rank_alert = _main_bsr_alert(row)
        if rank_alert:
            alerts.append(rank_alert)
        state = ('pending' if not row['complete'] else 'observing' if observing else
                 'policy_pending' if bsr_state == 'policy_pending' else
                 'ready' if all(baselines.get(m, {}).get('value', 0) > 0 for m in ('main', 'bsr')) else 'insufficient')
        result.append({**row, 'baselines': baselines, 'alerts': alerts, 'comparison_state': state,
                       'bsr_policy_version': BSR_POLICY_VERSION,
                       'main_policy_version': MAIN_POLICY_VERSION,
                       'bsr_rule': bsr_rule, 'bsr_comparison_state': bsr_state})
    return result


def week_start(day):
    return day - timedelta(days=day.weekday())


def build_week(rows_by_date, monday, last_due_date):
    """Missing snapshots are unknown, while recorded completed zeros count in averages."""
    groups = defaultdict(dict)
    for day, rows in rows_by_date.items():
        if monday <= day <= monday + timedelta(days=6):
            for row in rows:
                groups[row_key(row)][day] = row
    due_end = min(monday + timedelta(days=6), last_due_date)
    result = []
    for (product, retailer, slot), days in sorted(groups.items()):
        active_from = next((date.fromisoformat(row['active_from']) for row in days.values() if row.get('active_from')), monday)
        due_days = max(0, (due_end - max(monday, active_from)).days + 1)
        daily = []
        for offset in range(7):
            day = monday + timedelta(days=offset)
            row = days.get(day)
            state = ('error' if row and row.get('preview_mode') and row.get('refresh_error')
                     else 'preview' if row and row.get('preview_mode')
                     else 'not_scheduled' if day < active_from else 'future' if day > last_due_date
                     else 'unknown' if row is None else 'error' if row.get('refresh_error')
                     else 'complete' if row['complete'] else 'pending')
            daily.append({'date': str(day), 'state': state, **(row or {})})
        completed = [r for r in daily if r['state'] == 'complete']
        metrics = {}
        for metric in METRICS:
            values = [r[metric] for r in completed if r.get(metric) is not None]
            metrics[metric] = {'sum': sum(values) if values else None,
                               'average': round(sum(values) / len(values), 1) if values else None}
        result.append({'product': product, 'retailer': retailer, 'slot': slot,
                       'metrics': metrics, 'completed_days': len(completed), 'expected_days': due_days,
                       'missing_days': sum(not any((r.get(metric) or 0) > 0 for metric in (*METRICS, 'collected_count')) for r in completed),
                       'unknown_days': sum(r['state'] in ('unknown', 'error') for r in daily),
                       'partial': len(completed) < due_days or due_days < 7,
                       'daily': daily})
    return result
