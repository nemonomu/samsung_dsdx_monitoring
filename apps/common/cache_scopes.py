"""Conservative cache invalidation scopes for known DX writes."""
import json
from collections import defaultdict

from apps.common.subsidiaries import COUNTRY_CODES, RETAIL_SOURCES, region_of


def _table_regions():
    regions = defaultdict(set)
    for source in RETAIL_SOURCES.values():
        table = source.source_table
        regions[table].add(region_of(source.subsidiary_code))
        if table.startswith('public.'):
            regions[table.removeprefix('public.')].add(region_of(source.subsidiary_code))
    return {table: next(iter(values)) for table, values in regions.items() if len(values) == 1}


_TABLE_REGIONS = _table_regions()
_SEA_DUPLICATE_TABLES = frozenset(('tv_retail', 'costco_tv_retail', 'sea_ref_retail',
                                    'sea_ldy_retail', 'sea_ldy_dryer_retail'))


def _json(request):
    try:
        data = json.loads(request.body)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _country_scope(country, layers):
    if not isinstance(country, str) or country not in COUNTRY_CODES:
        return ()
    return tuple((region_of(country), layer) for layer in layers)


def _table_scope(table, layers):
    if not isinstance(table, str) or table not in _TABLE_REGIONS:
        return ()
    return tuple((_TABLE_REGIONS[table], layer) for layer in layers)


def write_scopes(request):
    """Return affected region/layer pairs, or () when global invalidation is needed."""
    if request.method != 'POST':
        return ()
    path = request.path_info
    if path.startswith('/dx/layer'):
        path = path[3:]

    if path == '/layer1/api/column-review/':
        try:
            country = request.POST.get('country')
        except Exception:
            return ()
        return _country_scope(country, (1, 4))
    if path == '/layer1/api/column-statistics/notes/':
        try:
            data = request.POST if request.content_type == 'multipart/form-data' else _json(request)
            return _country_scope(data.get('country'), (4,))
        except Exception:
            return ()
    if path == '/layer1/api/retail-reviews/':
        context = _json(request).get('context')
        return _country_scope(context.get('country'), (1, 4)) if isinstance(context, dict) else ()
    if path == '/layer1/api/volume-review/':
        return _country_scope(_json(request).get('country'), (1, 4))

    if path == '/layer2/api/null-review/':
        data = _json(request)
        if data.get('correction_type', 'null') not in ('null', 'null_check'):
            return ()
        return _table_scope(data.get('table_name'), (2, 3, 4))
    if path == '/layer2/api/update-cell/':
        data = _json(request)
        if data.get('correction_type', 'null') not in ('null', 'null_check', 'duplicate'):
            return ()
        return _table_scope(data.get('table_name'), (1, 2, 3, 4))
    if path == '/layer2/api/duplicate-cleanup/':
        table = _json(request).get('table')
        if isinstance(table, str) and table in _SEA_DUPLICATE_TABLES:
            return _country_scope('SEA', (1, 2, 3, 4))
        return ()
    if path == '/layer3/api/update-cell/':
        return _table_scope(_json(request).get('table_name'), (1, 2, 3, 4))
    if path == '/layer3/api/review/':
        return _table_scope(_json(request).get('table_name'), (3, 4))
    return ()
