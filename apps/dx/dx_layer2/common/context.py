from apps.common.db_timeout import is_read_timeout
"""
Layer 2 공통 상수 및 컨텍스트
"""


LAYER_CONTEXT = {
    'number': 2,
    'name': '형식/NULL 검수',
    'name_en': 'Formatting & Null Validation',
    'color': '#0d9488',
}

SECTION_TITLES = {
    'dashboard': '대시보드',
    'null_validation': 'NULL 검증',
    'format_validation': '형식 검증',
    'anomaly_validation': '중복 검증',
    'null_review_log': 'NULL 검수 로그',
}

SEDA_RETAIL_SIDEBAR_CHILDREN = tuple(
    {'name': f'SEDA {product}', 'label': product,
     'detail_code': f'seda_{product.lower()}_retail'}
    for product in ('TV', 'REF', 'LDY')
)
SEDA_RETAIL_CATEGORIES = {child['detail_code'] for child in SEDA_RETAIL_SIDEBAR_CHILDREN}


TSE_RETAIL_SIDEBAR_CHILDREN = (
    {
        'name': 'TSE TV',
        'label': 'TV',
        'detail_code': 'tse_tv_retail',
    },
    {
        'name': 'TSE REF',
        'label': 'REF',
        'detail_code': 'tse_ref_retail',
    },
    {
        'name': 'TSE LDY',
        'label': 'LDY',
        'detail_code': 'tse_ldy_retail',
    },
)

SEA_RETAIL_SIDEBAR_CHILDREN = (
    {
        'name': 'SEA TV',
        'label': 'TV',
        'detail_code': 'tv_retail',
    },
    {
        'name': 'SEA REF',
        'label': 'REF',
        'detail_code': 'sea_ref_retail',
    },
    {
        'name': 'SEA LDY',
        'label': 'LDY',
        'detail_code': 'sea_ldy_retail',
    },
    {'name': 'SEA LDY_DRYER', 'label': 'LDY_DRYER', 'detail_code': 'sea_ldy_dryer_retail'},
)
SEA_RETAIL_CATEGORIES = {
    child['detail_code'] for child in SEA_RETAIL_SIDEBAR_CHILDREN
}

SIEL_RETAIL_SIDEBAR_CHILDREN = (
    {
        'name': 'SIEL TV',
        'label': 'TV',
        'detail_code': 'siel_tv_retail',
    },
    {
        'name': 'SIEL REF',
        'label': 'REF',
        'detail_code': 'siel_ref_retail',
    },
    {
        'name': 'SIEL LDY',
        'label': 'LDY',
        'detail_code': 'siel_ldy_retail',
    },
)
SIEL_RETAIL_CATEGORIES = {
    child['detail_code'] for child in SIEL_RETAIL_SIDEBAR_CHILDREN
}

SEG_RETAIL_SIDEBAR_CHILDREN = (
    {'name': 'SEG TV', 'label': 'TV', 'detail_code': 'seg_tv_retail'},
    {'name': 'SEG REF', 'label': 'REF', 'detail_code': 'seg_ref_retail'},
    {'name': 'SEG LDY', 'label': 'LDY', 'detail_code': 'seg_ldy_retail'},
    {'name': 'SEG LDY_DRYER', 'label': 'LDY_DRYER', 'detail_code': 'seg_ldy_dryer_retail'},
)

SEM_RETAIL_SIDEBAR_CHILDREN = (
    {'name': 'SEM TV', 'label': 'TV', 'detail_code': 'sem_tv_retail'},
    {'name': 'SEM REF', 'label': 'REF', 'detail_code': 'sem_ref_retail'},
    {'name': 'SEM LDY', 'label': 'LDY', 'detail_code': 'sem_ldy_retail'},
    {'name': 'SEM LDY_DRYER', 'label': 'LDY_DRYER', 'detail_code': 'sem_ldy_dryer_retail'},
)
SEM_RETAIL_CATEGORIES = {
    child['detail_code'] for child in SEM_RETAIL_SIDEBAR_CHILDREN
}


DISPLAY_NAME_OVERRIDES = {
    'tv_retail': 'SEA TV',
    'sea_ref_retail': 'SEA REF',
    'sea_ldy_retail': 'SEA LDY',
    'sea_ldy_dryer_retail': 'SEA LDY_DRYER',
    'siel_tv_retail': 'SIEL TV',
    'siel_ref_retail': 'SIEL REF',
    'siel_ldy_retail': 'SIEL LDY',
    'sem_tv_retail': 'SEM TV',
    'sem_ref_retail': 'SEM REF',
    'sem_ldy_retail': 'SEM LDY',
    'sem_ldy_dryer_retail': 'SEM LDY_DRYER',
}


def _get_display_name(category, info):
    return DISPLAY_NAME_OVERRIDES.get(category, info['display_name'])


def _legacy_display_order(category):
    """Keep SEA first and YouTube immediately behind the TSE group."""
    return {
        'tv_retail': 0,
        'sea_ref_retail': 1,
        'sea_ldy_retail': 2,
        'sea_ldy_dryer_retail': 2.5,
        'siel_tv_retail': 3,
        'siel_ref_retail': 4,
        'siel_ldy_retail': 5,
        'sem_tv_retail': 6,
        'sem_ref_retail': 7,
        'sem_ldy_retail': 8,
        'sem_ldy_dryer_retail': 8.1,
        'youtube': 9,
    }.get(category, 10)



def get_status(issue_count):
    """상태 기준: 0건 = OK, 1건 이상 = CRITICAL"""
    return 'OK' if issue_count == 0 else 'CRITICAL'


def get_sidebar_items():
    """사이드바 하위항목 — 카테고리 목록에서 추출 (데이터 조회 없음)"""
    from apps.dx.dx_layer2.null_validation.services import load_null_check_config
    config = load_null_check_config()
    items = [
        {'key': category, 'name': _get_display_name(category, info)}
        for category, info in sorted(
            config.items(), key=lambda item: _legacy_display_order(item[0])
        )
    ]
    return {
        'null': items,
        'format': items,
        'anomaly': items,
    }


def build_sidebar_groups(section, focus=''):
    from apps.dx.dx_layer2.null_validation.services import (
        get_all_categories,
        load_null_check_config,
    )
    config = load_null_check_config()

    def make_items(sec):
        items = []
        sea_added = False
        siel_added = False
        sem_added = False
        for category, info in sorted(
            config.items(), key=lambda item: _legacy_display_order(item[0])
        ):
            if category.startswith(('seg_', 'seib_', 'seuk_')):
                continue
            if category in SEDA_RETAIL_CATEGORIES:
                continue
            display_name = _get_display_name(category, info)
            item_active = (
                section == sec
                and focus in (
                    display_name, info['display_name'], category,
                )
            )
            if category in SEA_RETAIL_CATEGORIES:
                if sea_added:
                    continue
                sea_added = True
                sea_children = []
                for child in SEA_RETAIL_SIDEBAR_CHILDREN:
                    detail_code = child['detail_code']
                    child_info = config.get(detail_code)
                    if child_info is None:
                        continue
                    child_item = dict(child)
                    child_display_name = _get_display_name(
                        detail_code, child_info
                    )
                    focus_names = (
                        child_item['name'], child_display_name,
                        child_info['display_name'], detail_code,
                    )
                    if detail_code == 'tv_retail':
                        focus_names += ('SEA Retail',)
                    child_item['active'] = (
                        section == sec
                        and focus in focus_names
                    )
                    sea_children.append(child_item)
                items.append({
                    'name': 'SEA Retail',
                    'active': any(
                        child['active'] for child in sea_children
                    ),
                    'children': sea_children,
                })
                continue
            if category in SIEL_RETAIL_CATEGORIES:
                if siel_added:
                    continue
                siel_added = True
                siel_children = []
                for child in SIEL_RETAIL_SIDEBAR_CHILDREN:
                    detail_code = child['detail_code']
                    child_info = config.get(detail_code)
                    if child_info is None:
                        continue
                    child_item = dict(child)
                    child_item['active'] = (
                        section == sec
                        and focus in (
                            child['name'],
                            _get_display_name(detail_code, child_info),
                            child_info['display_name'],
                            detail_code,
                        )
                    )
                    siel_children.append(child_item)
                items.append({
                    'name': 'SIEL Retail',
                    'active': any(
                        child['active'] for child in siel_children
                    ),
                    'children': siel_children,
                })
                continue
            if category in SEM_RETAIL_CATEGORIES:
                if sem_added:
                    continue
                sem_added = True
                children = []
                for child in SEM_RETAIL_SIDEBAR_CHILDREN:
                    detail_code = child['detail_code']
                    child_info = config.get(detail_code)
                    if child_info is None:
                        continue
                    child_item = dict(child)
                    child_item['active'] = (
                        section == sec
                        and focus in (
                            child['name'],
                            _get_display_name(detail_code, child_info),
                            child_info['display_name'], detail_code,
                        )
                    )
                    children.append(child_item)
                items.append({
                    'name': 'SEM Retail',
                    'active': any(child['active'] for child in children),
                    'children': children,
                })
                continue
            items.append({
                'name': display_name,
                'active': item_active,
            })
        return items

    section_items = {
        'null_validation': make_items('null_validation'),
        'format_validation': make_items('format_validation'),
        'anomaly_validation': make_items('anomaly_validation'),
    }
    active_categories = set(get_all_categories())
    from apps.common.seuk_retail import SEUK_SOURCE_CONFIG
    seuk_children = [
        {'name': s['display_name'], 'label': s['category'], 'detail_code': s['section_code'],
         'active': section in ('null_validation', 'format_validation', 'anomaly_validation') and focus in (s['display_name'], s['section_code'])}
        for s in SEUK_SOURCE_CONFIG.values() if s['section_code'] in active_categories]
    if seuk_children:
        for target_section in ('null_validation', 'format_validation', 'anomaly_validation'):
            section_items[target_section].append({
                'name': 'SEUK Retail', 'children': seuk_children,
                'active': section == target_section and any(c['active'] for c in seuk_children),
            })
    from apps.common.seib_retail import SEIB_SOURCE_CONFIG
    seib_children = [
        {'name': s['display_name'], 'label': s['category'], 'detail_code': s['section_code'],
         'active': section in ('null_validation', 'format_validation', 'anomaly_validation') and focus in (s['display_name'], s['section_code'])}
        for s in SEIB_SOURCE_CONFIG.values() if s['section_code'] in active_categories]
    if seib_children:
        for target_section in ('null_validation', 'format_validation', 'anomaly_validation'):
            section_items[target_section].append({
                'name': 'SEIB Retail', 'children': seib_children,
                'active': section == target_section and any(c['active'] for c in seib_children),
            })

    for section_name in ('null_validation', 'format_validation', 'anomaly_validation'):
        seda_children = [
            {**child, 'active': section == section_name
             and focus in (child['name'], child['detail_code'])}
            for child in SEDA_RETAIL_SIDEBAR_CHILDREN
            if child['detail_code'] in active_categories
        ]
        if seda_children:
            items = section_items[section_name]
            insert_at = next((index for index, item in enumerate(items)
                              if item['name'] != 'SEA Retail'), len(items))
            items.insert(insert_at, {'name': 'SEDA Retail', 'children': seda_children,
                                    'active': any(child['active'] for child in seda_children)})

    # Keep SEG in the same country order as the dashboard: SIEL, SEG, SEM.
    for section_name in (
            'null_validation', 'format_validation', 'anomaly_validation'):
        items = section_items[section_name]
        seg_children = []
        for child in SEG_RETAIL_SIDEBAR_CHILDREN:
            if child['detail_code'] not in active_categories:
                continue
            child_item = dict(child)
            child_item['active'] = (
                section == section_name
                and focus in (child['name'], child['detail_code'])
            )
            seg_children.append(child_item)

        if not seg_children:
            continue
        seg_parent = {
            'name': 'SEG Retail',
            'active': any(child['active'] for child in seg_children),
            'children': seg_children,
        }
        insert_index = next(
            (
                index for index, item in enumerate(items)
                if item['name'] in ('SEM Retail', 'TSE Retail', 'YouTube')
            ),
            len(items),
        )
        items.insert(insert_index, seg_parent)

    for section_name, items in section_items.items():
        tse_children = []
        for child in TSE_RETAIL_SIDEBAR_CHILDREN:
            if child['detail_code'] not in active_categories:
                continue
            child_item = dict(child)
            child_item['active'] = (
                section == section_name
                and focus in (child['name'], child['detail_code'])
            )
            tse_children.append(child_item)

        if not tse_children:
            continue
        tse_parent = {
            'name': 'TSE Retail',
            'active': any(child['active'] for child in tse_children),
            'children': tse_children,
        }
        youtube_index = next(
            (
                index for index, item in enumerate(items)
                if item['name'] == _get_display_name(
                    'youtube', config.get('youtube', {'display_name': 'YouTube'})
                )
            ),
            len(items),
        )
        items.insert(youtube_index, tse_parent)

    return [
        {'key': 'null_validation', 'icon': '🔍', 'label': 'NULL 검증',
         'expanded': section == 'null_validation', 'active': section == 'null_validation', 'items': section_items['null_validation']},
        {'key': 'format_validation', 'icon': '📋', 'label': '형식 검증',
         'expanded': section == 'format_validation', 'active': section == 'format_validation', 'items': section_items['format_validation']},
        {'key': 'anomaly_validation', 'icon': '🔄', 'label': '중복 검증',
         'expanded': section == 'anomaly_validation',
         'active': section == 'anomaly_validation',
         'items': section_items['anomaly_validation']},
        {'key': 'null_review_log', 'icon': '📝', 'label': 'NULL 검수 로그',
         'href': '/dx/layer2/review-log/',
         'active': section == 'null_review_log'},
    ]


def build_context(section, request):
    from django.conf import settings
    from apps.common.dx_performance import phase2_enabled

    focus = request.GET.get('focus', '')
    sidebar_items = {}
    sidebar_groups = []
    sidebar_unavailable = False
    try:
        sidebar_items = get_sidebar_items()
        sidebar_groups = build_sidebar_groups(section, focus)
    except Exception as exc:
        if not is_read_timeout(exc):
            raise
        sidebar_unavailable = True
    return {
        'layer': LAYER_CONTEXT,
        'section': section,
        'section_title': SECTION_TITLES.get(section, ''),
        'target_date': request.GET.get('date', ''),
        'sidebar_items': sidebar_items,
        'sidebar_unavailable': sidebar_unavailable,
        'parallel_sidebar': (section in ('null_validation', 'anomaly_validation')
                             and phase2_enabled() and getattr(settings, 'DX_DB_POOL_SIZE', 0) != 1),
        'sidebar_title': 'Layer 2 검증',
        'sidebar_base_url': '/dx/layer2/',
        'sidebar_groups': sidebar_groups,
    }


def normalize_stats_error(exc):
    return ('timeout' if isinstance(exc, TimeoutError)
            or getattr(exc, 'pgcode', None) == '57014'
            or getattr(exc, 'sqlstate', None) == '57014' else 'error')


def append_stats_safely(cursor, target_date, validation, name, function, **kwargs):
    """Keep confirmed tables when one independent source fails."""
    savepoint = 'layer2_source_stats'
    cursor.execute(f'SAVEPOINT {savepoint}')
    before = len(validation['tables'])
    try:
        return function(cursor, target_date, validation, **kwargs)
    except Exception as exc:
        cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
        print(f'[WARN] layer2_{name}_stats: {exc}')
        validation['load_error'] = True
        validation.setdefault('failed_sources', []).append(name)
        validation.setdefault('source_errors', {})[name] = normalize_stats_error(exc)
        return sum(table.get('total_issues', 0) for table in validation['tables'][before:])
    finally:
        cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
