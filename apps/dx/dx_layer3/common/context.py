from apps.common.db_timeout import is_read_timeout
"""
Layer 3 공통 컨텍스트 빌더 — 사이드바, 레이아웃 등
"""

from apps.dx.dx_layer3.dashboard.services import (
    load_timeseries_rules,
    load_crossfield_rules,
    load_category_rules,
)
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from apps.common.siel_retail import SIEL_SOURCE_CONFIG
from apps.dx.dx_layer3.cross_field.seg_sources import SEG_SOURCE_CONFIG
from apps.common.sem_retail import SEM_SOURCE_CONFIG
from apps.common.tse_retail import TSE_SOURCE_CONFIG
from apps.common.seda_retail import SEDA_SOURCE_CONFIG
from apps.common.seib_retail import SEIB_SOURCE_CONFIG
from apps.common.seuk_retail import SEUK_SOURCE_CONFIG


LAYER_CONTEXT = {
    'number': 3,
    'name': '이상치/특수 케이스 검수',
    'name_en': 'Outlier & Anomaly Detection',
    'color': '#d97706',
}

SECTION_TITLES = {
    'dashboard': '대시보드',
    'time_series': '시계열 이상치',
    'cross_field': '크로스 필드 검증',
    'category_spec': '카테고리별 특성',
    'field_missing': '필드 누락',
}


def _load_sidebar_rules(loader, failures):
    try:
        return loader(strict=True)
    except Exception:
        failures.append(True)
        return []


def _get_sidebar_items(failures=None):
    """사이드바 하위항목 — 규칙 정의에서 이름 목록 추출 (데이터 조회 없음)"""
    sidebar = {}
    failures = failures if failures is not None else []

    ts_rules = _load_sidebar_rules(load_timeseries_rules, failures)
    sidebar['time_series'] = []
    seen_ts = set()
    for r in ts_rules:
        name = r['detail_name']
        if name not in seen_ts:
            seen_ts.add(name)
            sidebar['time_series'].append({'name': name, 'detail_code': r['detail_code']})

    crossfield_rules = _load_sidebar_rules(load_crossfield_rules, failures)
    sea_sections = {
        'tv_retail': {
            'name': 'SEA Retail', 'label': 'TV', 'detail_code': 'tv',
        },
        'sea_ref_retail': {
            'name': 'SEA REF', 'label': 'REF', 'detail_code': 'sea_ref',
        },
        'sea_ldy_retail': {
            'name': 'SEA LDY', 'label': 'LDY', 'detail_code': 'sea_ldy',
        },
        'sea_ldy_dryer_retail': {
            'name': 'SEA LDY_DRYER', 'label': 'LDY_DRYER', 'detail_code': 'sea_ldy_dryer',
        },
    }
    tse_section_codes = {
        source['section_code'] for source in TSE_SOURCE_CONFIG.values()
    }
    siel_section_codes = {
        source['section_code'] for source in SIEL_SOURCE_CONFIG.values()
    }
    seg_section_codes = {
        source['section_code'] for source in SEG_SOURCE_CONFIG.values()
    }
    sem_section_codes = {
        source['section_code'] for source in SEM_SOURCE_CONFIG.values()
    }
    seda_section_codes = {source['section_code'] for source in SEDA_SOURCE_CONFIG.values()}
    seuk_section_codes = {source['section_code'] for source in SEUK_SOURCE_CONFIG.values()}
    seib_section_codes = {source['section_code'] for source in SEIB_SOURCE_CONFIG.values()}
    crossfield_items = []
    seen_crossfield_sections = set()
    sea_item_index = None
    for rule in crossfield_rules:
        section_code = str(rule.get('section_code') or '').strip()
        section_name = str(rule.get('section_name') or '').strip()
        if section_code in sea_sections:
            if sea_item_index is None:
                sea_item_index = len(crossfield_items)
            continue
        if (
            not section_name
            or section_code in siel_section_codes
            or section_code in seg_section_codes
            or section_code in sem_section_codes
            or section_code in tse_section_codes
            or section_code in seda_section_codes
            or section_code in seib_section_codes
            or section_code in seuk_section_codes
        ):
            continue

        identity = section_code or section_name
        if identity in seen_crossfield_sections:
            continue
        seen_crossfield_sections.add(identity)

        crossfield_items.append(section_name)

    active_sections = {
        str(rule.get('section_code') or '').strip()
        for rule in crossfield_rules
    }
    seda_children = [
        {'name': source['display_name'], 'label': source['category'], 'detail_code': code}
        for code, source in SEDA_SOURCE_CONFIG.items()
        if source['section_code'] in active_sections
    ]
    sea_children = [
        dict(child)
        for section_code, child in sea_sections.items()
        if section_code in active_sections
    ]
    if sea_children:
        if sea_item_index is None:
            sea_item_index = len(crossfield_items)
        crossfield_items.insert(sea_item_index, {
            'name': 'SEA Retail',
            'children': sea_children,
        })

    siel_children = []
    for detail_code, source in SIEL_SOURCE_CONFIG.items():
        if source['section_code'] not in active_sections:
            continue
        siel_children.append({
            'name': source['display_name'],
            'label': source['category'],
            'detail_code': detail_code,
        })
    siel_item_index = None
    if siel_children:
        siel_item_index = (
            sea_item_index + 1
            if sea_item_index is not None
            else len(crossfield_items)
        )
        crossfield_items.insert(siel_item_index, {
            'name': 'SIEL Retail',
            'children': siel_children,
        })

    seg_children = []
    for detail_code, source in SEG_SOURCE_CONFIG.items():
        if source['section_code'] not in active_sections:
            continue
        seg_children.append({
            'name': source['display_name'],
            'label': source['category'],
            'detail_code': detail_code,
        })
    seg_item_index = None
    if seg_children:
        seg_item_index = (
            siel_item_index + 1
            if siel_item_index is not None
            else sea_item_index + 1
            if sea_item_index is not None
            else len(crossfield_items)
        )
        crossfield_items.insert(seg_item_index, {
            'name': 'SEG Retail',
            'children': seg_children,
        })

    active_tse_sections = active_sections
    tse_children = []
    for detail_code, source in TSE_SOURCE_CONFIG.items():
        if source['section_code'] not in active_tse_sections:
            continue
        tse_children.append({
            'name': source['display_name'],
            'label': source['category'],
            'detail_code': detail_code,
        })
    if tse_children:
        tse_item = {
            'name': 'TSE Retail',
            'children': tse_children,
        }
        insert_at = (
            seg_item_index + 1
            if seg_item_index is not None
            else siel_item_index + 1
            if siel_item_index is not None
            else sea_item_index + 1
            if sea_item_index is not None
            else len(crossfield_items)
        )
        crossfield_items.insert(insert_at, tse_item)

    sem_children = [{
        'name': source['display_name'],
        'label': source['category'],
        'detail_code': detail_code,
    } for detail_code, source in SEM_SOURCE_CONFIG.items()]
    if sem_children:
        tse_index = next((
            index for index, item in enumerate(crossfield_items)
            if isinstance(item, dict) and item.get('name') == 'TSE Retail'
        ), len(crossfield_items))
        crossfield_items.insert(tse_index, {
            'name': 'SEM Retail',
            'children': sem_children,
        })

    if seda_children:
        insert_at = next((
            index + 1 for index, item in enumerate(crossfield_items)
            if isinstance(item, dict) and item.get('name') == 'SEA Retail'
        ), 0)
        crossfield_items.insert(insert_at, {
            'name': 'SEDA Retail', 'children': seda_children,
        })

    seib_children = [
        {'name': source['display_name'], 'label': source['category'], 'detail_code': code}
        for code, source in SEIB_SOURCE_CONFIG.items()
        if source['section_code'] in active_sections
    ]
    if seib_children:
        insert_at = next((
            index + 1 for index, item in enumerate(crossfield_items)
            if isinstance(item, dict) and item.get('name') == 'SEDA Retail'
        ), len(crossfield_items))
        crossfield_items.insert(insert_at, {'name': 'SEIB Retail', 'children': seib_children})

    seuk_children = [
        {'name': source['display_name'], 'label': source['category'], 'detail_code': code}
        for code, source in SEUK_SOURCE_CONFIG.items()
        if source['section_code'] in active_sections
    ]
    if seuk_children:
        insert_at = next((
            index + 1 for index, item in enumerate(crossfield_items)
            if isinstance(item, dict) and item.get('name') == 'SEIB Retail'
        ), len(crossfield_items))
        crossfield_items.insert(insert_at, {'name': 'SEUK Retail', 'children': seuk_children})

    sidebar['cross_field'] = crossfield_items

    sidebar['category_spec'] = list(dict.fromkeys(
        r['section_name'] for r in _load_sidebar_rules(load_category_rules, failures) if r.get('section_name')
    ))

    sidebar['field_missing'] = [{
        'name': 'SEA Retail',
        'children': [
            {'name': 'TV', 'label': 'TV', 'detail_code': 'tv'},
            {'name': 'REF', 'label': 'REF', 'detail_code': 'sea_ref'},
            {'name': 'LDY', 'label': 'LDY', 'detail_code': 'sea_ldy'},
        ],
    }]

    return sidebar


def _build_sidebar_groups(section, focus='', detail_code='', sidebar=None):
    if sidebar is None:
        sidebar = _get_sidebar_items()

    crossfield_items = []
    for item in sidebar['cross_field']:
        if not isinstance(item, dict):
            crossfield_items.append({'name': item, 'active': False})
            continue

        if not item.get('children'):
            item_detail_code = item.get('detail_code', '')
            crossfield_items.append({
                'name': item['name'],
                'detail_code': item_detail_code,
                'active': (
                    section == 'cross_field'
                    and (
                        focus == item['name']
                        or (item_detail_code and detail_code == item_detail_code)
                    )
                ),
            })
            continue

        children = []
        for child in item.get('children', []):
            child_item = dict(child)
            child_item['active'] = (
                section == 'cross_field'
                and (
                    focus == child['name']
                    or detail_code == child['detail_code']
                )
            )
            children.append(child_item)
        crossfield_items.append({
            'name': item['name'],
            'active': any(child['active'] for child in children),
            'children': children,
        })

    field_missing_items = []
    for item in sidebar['field_missing']:
        if not isinstance(item, dict) or not item.get('children'):
            item_name = item.get('name', '') if isinstance(item, dict) else item
            field_missing_items.append({
                'name': item_name,
                'active': section == 'field_missing' and focus == item_name,
            })
            continue

        children = []
        for child in item['children']:
            child_item = dict(child)
            child_item['active'] = (
                section == 'field_missing'
                and (
                    focus == child['name']
                    or detail_code == child['detail_code']
                )
            )
            children.append(child_item)
        field_missing_items.append({
            'name': item['name'],
            'active': any(child['active'] for child in children),
            'children': children,
        })
    return [
        {'key': 'time_series', 'icon': '📈', 'label': '시계열 이상치',
         'expanded': section == 'time_series', 'active': section == 'time_series',
         'items': [{'name': n['name'], 'detail_code': n['detail_code'], 'active': False} for n in sidebar['time_series']]},
        {'key': 'cross_field', 'icon': '🔗', 'label': '크로스 필드 검증',
         'expanded': section == 'cross_field', 'active': section == 'cross_field',
         'items': crossfield_items},
        {'key': 'category_spec', 'icon': '📋', 'label': '카테고리별 특성',
         'expanded': section == 'category_spec', 'active': section == 'category_spec',
         'items': [{'name': n, 'active': False} for n in sidebar['category_spec']]},
        {'key': 'field_missing', 'icon': '🔍', 'label': '필드 누락',
         'expanded': section == 'field_missing', 'active': section == 'field_missing',
         'items': field_missing_items},
    ]


def build_context(section, request):
    focus = request.GET.get('focus', '')
    detail_code = request.GET.get('detail_code', '')
    failures = []
    sidebar = _get_sidebar_items(failures)
    from apps.common.dx_performance import phase2_enabled
    return {
        'phase2_enabled': phase2_enabled(),
        'layer': LAYER_CONTEXT,
        'section': section,
        'section_title': SECTION_TITLES.get(section, ''),
        'target_date': request.GET.get('date', ''),
        'cross_field_products': [
            'tv', 'sea_ref', 'sea_ldy', 'sea_ldy_dryer',
            *SEDA_SOURCE_CONFIG, *SEIB_SOURCE_CONFIG, *SEUK_SOURCE_CONFIG,
            *SIEL_SOURCE_CONFIG, *SEG_SOURCE_CONFIG, *SEM_SOURCE_CONFIG, *TSE_SOURCE_CONFIG,
        ] + ([] if 'market_comp_product' in DISABLED_SOURCE_TABLES else ['market']),
        'sidebar_items': sidebar,
        'sidebar_unavailable': bool(failures),
        'sidebar_title': 'Layer 3 검증',
        'sidebar_base_url': '/dx/layer3/',
        'sidebar_groups': _build_sidebar_groups(section, focus, detail_code, sidebar),
    }
