"""Country column summaries and prepared column counts."""
import logging
from apps.common.query_profile import submit_profiled
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from functools import lru_cache
from itertools import chain
from pathlib import Path

from django.conf import settings
from django.core.cache.backends.filebased import FileBasedCache
from django.utils import timezone

from apps.common.db import dx_connection
from apps.common.dryer_onboarding import is_preview
from apps.common.inspection_dates import PRODUCT_ORDER, resolve_monitoring_date
from apps.common.monitoring_cache import monitoring_cache_generation, monitoring_cached_value
from apps.common.cache_read_scopes import country_layer_scope
from apps.common.seib_retail import is_eci_appliance_preview
from apps.dx.dx_layer1.collection_issues.errors import storage_error
from apps.dx.dx_layer1.collection_issues.queries import raw_counts
from apps.dx.dx_layer1.siel_retail import jiomart

from .comparison import BASELINE_DAYS, attach_comparisons, collection_complete
from .services import catalog, daily_counts, select_source


logger = logging.getLogger(__name__)
_WINDOW = BASELINE_DAYS + 1
_PREPARED_TTL = 20 * 60  # The existing collection-issue job runs every 15 minutes.
_HISTORY_MAX_AGE = timedelta(seconds=_PREPARED_TTL)
_PREPARED_MAX_AGE = timedelta(minutes=5)
_POOL = ThreadPoolExecutor(max_workers=getattr(settings, 'DX_COLUMN_OVERVIEW_WORKERS', 4),
                           thread_name_prefix='column-overview')


@lru_cache(maxsize=4)
def _file_cache(path):
    return FileBasedCache(str(path), {'TIMEOUT': _PREPARED_TTL, 'OPTIONS': {'MAX_ENTRIES': 512}})


def _prepared_cache():
    directory = getattr(settings, 'MONITORING_CACHE_DIR', None)
    base = Path(directory) if directory is not None else Path(settings.BASE_DIR) / '.cache' / 'dx-monitoring'
    return _file_cache(base / ('test' if settings.DEBUG else 'production') / 'column-counts')


def prepared_generation():
    if getattr(settings, 'MONITORING_CACHE_ENABLED', True):
        try:
            return monitoring_cache_generation()
        except OSError:
            logger.warning('Column statistics snapshot directory unavailable', exc_info=True)
    return None


def _key(scope, day, generation):
    return 'column-counts:v3:' + ':'.join((generation, *scope, str(day)))


def _preview(scope, target):
    country, product, retailer = scope
    return (country == 'SEIB' and is_eci_appliance_preview(product, retailer, target)
            or jiomart.matches(*scope) and jiomart.preview(target)
            or is_preview(country, product, retailer, target))


def _window(data, target, totals, now):
    end = data['dates'].index(str(target)) + 1
    if end < _WINDOW:
        return None
    daily = data['daily'][end - _WINDOW:end]
    daily = [*daily[:-1], {**daily[-1], 'raw_total': totals.get(str(target), 0)}]
    return {**data, 'dates': data['dates'][end - _WINDOW:end], 'daily': daily,
            'updated_at': now.isoformat()}


def prepare_recent(data, totals, days, previous_day, now, generation):
    """Reuse the incident scan's history, plus one due day's counts if needed."""
    if generation is None:
        return
    scope = tuple(data[key] for key in ('country', 'product', 'retailer'))
    cache = _prepared_cache()
    for day in days:
        if (day < previous_day - timedelta(days=2) or _preview(scope, day)
                or not collection_complete(*scope, day, now)):
            continue
        window = _window(data, day, totals, now)
        if window is not None:
            cache.set(_key(scope, day, generation), window)

    current_day = previous_day + timedelta(days=1)
    if (previous_day not in days or _preview(scope, previous_day) or _preview(scope, current_day)
            or not collection_complete(*scope, current_day, now)):
        return
    yesterday = _window(data, previous_day, totals, now)
    if yesterday is None:
        return
    today = daily_counts(*scope, current_day, 1)
    if today['columns'] != yesterday['columns']:
        return  # The overview reads a fresh full window after a config change.
    today_totals = raw_counts(*scope, current_day, current_day)
    today['dates'] = yesterday['dates'][1:] + today['dates']
    today['daily'] = yesterday['daily'][1:] + today['daily']
    cache.set(_key(scope, current_day, generation), _window(today, current_day, today_totals, now))


def selected_scopes(country, product, retailer, inspection_date):
    selections = []
    for entry in catalog():
        if entry['country'] != country or product not in ('all', entry['product']):
            continue
        for name in entry['retailers']:
            if retailer not in ('all', name):
                continue
            scope = (country, entry['product'], name)
            source = select_source(*scope)
            mapping = resolve_monitoring_date(inspection_date, country, source['key'])
            selections.append((scope, date.fromisoformat(mapping['source_date'])))
    if not selections:
        raise ValueError('Invalid column statistics scope')
    order = {product: index for index, product in enumerate((*PRODUCT_ORDER, 'LDY_DRYER'))}
    return sorted(selections, key=lambda entry: order[entry[0][1]])


def history_reuse_enabled(scope):
    return ':'.join(scope) in getattr(settings, 'DX_COLUMN_HISTORY_REUSE_SCOPES', ())


def _prior_key(scope, target, generation):
    return 'column-prior:' + _key(scope, target, generation)


def _matching_window(data, expected):
    try:
        columns = set(data['columns'])
        updated = datetime.fromisoformat(data['updated_at'])
        return (bool(columns) and updated.utcoffset() is not None and data['dates'] == expected
                and [row['date'] for row in data['daily']] == expected
                and all(isinstance(row['total'], int) and row['total'] >= 0
                        and columns == row['counts'].keys()
                        and all(isinstance(count, int) and 0 <= count <= row['total']
                                for count in row['counts'].values())
                        for row in data['daily']))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _prior_window(scope, target):
    generation = prepared_generation() if history_reuse_enabled(scope) else None
    if not generation:
        return None, None
    now = timezone.now()
    expected = [str(target - timedelta(days=offset)) for offset in range(BASELINE_DAYS, 0, -1)]
    selection = (scope, target - timedelta(days=1))
    recent = _prepared_counts([selection], generation=generation).get(selection)
    if (_matching_window(recent, [str(target - timedelta(days=_WINDOW)), *expected])
            and _fresh_snapshot(recent, now, max_age=_HISTORY_MAX_AGE)):
        recent = {**recent, 'dates': recent['dates'][1:], 'daily': recent['daily'][1:]}
    else:
        recent = None
    try:
        saved = _prepared_cache().get(_prior_key(scope, target, generation))
    except Exception:
        logger.warning('Failed to load previously read column history', exc_info=True)
        saved = None
    if (_matching_window(saved, expected) and _fresh_snapshot(saved, now, max_age=_HISTORY_MAX_AGE)
            and (recent is None or datetime.fromisoformat(saved['updated_at'])
                 >= datetime.fromisoformat(recent['updated_at']))):
        return generation, saved
    return generation, recent


def _remember_prior(scope, target, window, started, generation):
    previous = target - timedelta(days=1)
    if window is None or not collection_complete(*scope, previous, started) or _preview(scope, previous):
        return
    try:
        _prepared_cache().set(_prior_key(scope, target, generation), {
            'dates': window['dates'][:-1], 'daily': window['daily'][:-1],
            'columns': window['columns'], 'updated_at': window['updated_at'],
        })
    except (OSError, ValueError):
        logger.warning('Failed to save previously read column history', exc_info=True)


def _live_identity(scope, target, history):
    return [*scope, str(target), history['updated_at'] if history else None]


def live_counts(scope, target, *, refresh=False):
    preview = _preview(scope, target)
    if preview:
        generation, history = None, None
    elif refresh:
        generation, history = (prepared_generation() if history_reuse_enabled(scope) else None), None
    else:
        generation, history = _prior_window(scope, target)

    def read():
        country, product, retailer = scope

        def collect(days):
            started = timezone.now()
            with dx_connection() as (_, cursor):
                data = daily_counts(*scope, target, days, cursor=cursor)
                if country == 'SEIB' and is_eci_appliance_preview(product, retailer, target):
                    totals = {str(target): data['daily'][-1]['total']}
                else:
                    totals = raw_counts(*scope, target, target, cursor=cursor)
            return data, totals, started

        data, totals, started = collect(1 if history else _WINDOW)
        active_generation = generation
        if history:
            active_generation = prepared_generation()
            if data['columns'] == history['columns'] and generation == active_generation:
                data['dates'] = history['dates'] + data['dates']
                prior_rows = [{key: value for key, value in row.items() if key != 'raw_total'}
                              for row in history['daily']]
                data['daily'] = prior_rows + data['daily']
                data['read_days'] = 1
            else:
                data, totals, started = collect(_WINDOW)
        data.setdefault('read_days', _WINDOW)
        window = _window(data, target, totals, started)
        if (data['read_days'] == _WINDOW and generation and generation == active_generation
                and generation == prepared_generation()):
            _remember_prior(scope, target, window, started, generation)
        return window

    if refresh or preview:
        return read()
    return monitoring_cached_value('column-overview-live-v5', _live_identity(scope, target, history), read,
                                   scope=country_layer_scope(scope[0], 1))


def _prepared_counts(selections, *, generation=None):
    if generation is None:
        generation = prepared_generation()
    if generation is None:
        return {}
    keys = {_key(scope, day, generation): (scope, day) for scope, day in selections
            if not _preview(scope, day)}
    try:
        stored = _prepared_cache().get_many(keys)
    except Exception:
        logger.warning('Failed to load prepared column statistics', exc_info=True)
        return {}
    if prepared_generation() != generation:
        return {}
    usable = {}
    for key, entry in stored.items():
        scope, target = keys[key]
        dates = [str(target - timedelta(days=i)) for i in range(BASELINE_DAYS, -1, -1)]
        if (_matching_window(entry, dates)
                and (entry.get('country'), entry.get('product'), entry.get('retailer')) == scope
                and isinstance(entry['daily'][-1].get('raw_total'), int)
                and entry['daily'][-1]['raw_total'] >= 0):
            usable[(scope, target)] = entry
    return usable


def _fresh_snapshot(result, now, *, max_age=_PREPARED_MAX_AGE):
    return result and timedelta(0) <= now - datetime.fromisoformat(result['updated_at']) <= max_age


def detail_counts(scope, target, days):
    if days != _WINDOW or _preview(scope, target):
        return None
    selection = (scope, target)
    result = _prepared_counts([selection]).get(selection)
    if _fresh_snapshot(result, timezone.now()):
        return result
    _, history = _prior_window(scope, target)
    return monitoring_cached_value('column-overview-live-v5', _live_identity(scope, target, history),
                                   scope=country_layer_scope(scope[0], 1))


def _compare(data, target, now):
    compared = attach_comparisons(data, target, now)
    if any(row['status'] == 'uncollected' for row in compared['comparisons']):
        from .observations import apply_collection_coverage

        apply_collection_coverage(compared, target)
    return compared


def _active_reviews(country, comparisons):
    from .reviews import Review, environment

    dates = {data['comparison_date'] for data in comparisons}
    return set(Review.objects.filter(environment=environment(), active=True,
                                    source_date__in=dates, context__country=country)
               .values_list('fingerprint', flat=True))


def _summary(data, active_reviews):
    from .reviews import context_for, review_keys

    rows = []
    for row in data['comparisons']:
        item = {'column': row['column'], 'status': row['status']}
        if (row['status'] in ('abnormal', 'review')
                and any(key in active_reviews for key in review_keys(context_for(data, row)))):
            item['review'] = {'active': True}
        rows.append(item)
    item = {'product': data['product'], 'retailer': data['retailer'],
            'comparison_date': data['comparison_date'], 'total': data['daily'][-1]['total'],
            'column_count': len(data['columns']), 'comparisons': rows}
    for key in ('read_days', 'issue_history_error', 'issue_history_diagnostic'):
        if key in data:
            item[key] = data[key]
    return item


def _observe(counts, day, now):
    from .observations import remember_comparison

    compared = attach_comparisons(counts, day, now)
    try:
        remember_comparison(compared, day)
    except Exception as exc:
        compared['issue_history_error'] = True
        compared['issue_history_diagnostic'] = storage_error(exc, 'remember_comparison')
    return compared


def country_overview(country, selections, *, include_reviews, now=None, record_issues=False, refresh=False):
    now = now or timezone.now()
    prepared = {}
    if not refresh:
        eligible = selections
        if record_issues:
            enabled = getattr(settings, 'DX_COLUMN_PREPARED_SCOPES', ())
            eligible = [(scope, day) for scope, day in selections
                        if ':'.join(scope) in enabled and history_reuse_enabled(scope)
                        and collection_complete(*scope, day, now)]
        if eligible:
            prepared = _prepared_counts(eligible)
        if record_issues:
            prepared = {selection: {**result, 'read_days': 0}
                        for selection, result in prepared.items() if _fresh_snapshot(result, now)}
    compare = _observe if record_issues else _compare
    read_options = {'refresh': True} if refresh else {}
    futures = {submit_profiled(_POOL, live_counts, *selection, **read_options): selection
               for selection in selections if selection not in prepared}
    ready = chain(
        ((selection, None) for selection in prepared),
        ((futures[future], future) for future in as_completed(futures)),
    )
    scoped = {}
    for selection, future in ready:
        scope, day = selection
        try:
            counts = prepared[selection] if future is None else future.result()
            scoped[selection] = compare(counts, day, now)
        except Exception:
            scoped[selection] = None
            logger.warning('Column statistics unavailable for %s on %s', scope, day, exc_info=True)

    comparisons = [data for data in scoped.values() if data is not None]
    active, review_error = set(), False
    if include_reviews and any(row['status'] in ('abnormal', 'review')
                               for data in comparisons for row in data['comparisons']):
        try:
            active = _active_reviews(country, comparisons)
        except Exception:
            review_error = True
            logger.warning('Column statistics overview review status unavailable', exc_info=True)
    return {'rows': [_summary(scoped[selection], active) if scoped[selection] is not None
                     else {'product': scope[1], 'retailer': scope[2], 'comparison_date': str(day), 'error': True}
                     for selection in selections for scope, day in [selection]],
            'updated_at': min((data['updated_at'] for data in comparisons), default=None),
            'review_error': review_error}
