"""Conservative cache dependencies for scoped monitoring reads."""
from apps.common.subsidiaries import region_of


def country_layer_scope(country, layer):
    try:
        return region_of(country), layer
    except (KeyError, TypeError):
        return None, layer


def layer1_country_request(request):
    return country_layer_scope(request.GET.get('country'), 1)


def sem_layer1_request(_request):
    return country_layer_scope('SEM', 1)


def layer1_request(_request):
    return None, 1


def layer3_request(_request):
    return None, 3


def l2_null_request(request):
    # Other L2 sections retain their original global cache dependency.
    if request.GET.get('section') != 'null_validation':
        return None
    # Category resolution reads live configuration and can resolve aliases to
    # another source. Keep lookup I/O-free and invalidate across L2 regions.
    return None, 2


def layer3_field_missing_request(request):
    # These product aliases select a single source family in field_missing/services.py.
    product = request.GET.get('product_line', request.GET.get('type', 'tv'))
    return _layer3_field_missing_product(product)


def layer3_field_missing_detection_request(request):
    return _layer3_field_missing_product(request.GET.get('type', 'tv'))


def layer3_field_missing_by_field_request(request):
    return _layer3_field_missing_product(request.GET.get('product_line', 'tv'))


def _layer3_field_missing_product(product):
    countries = {'tv': 'SEA', 'ref': 'SEA', 'sea_ref': 'SEA',
                 'ldy': 'SEA', 'sea_ldy': 'SEA', 'sem_tv': 'SEM', 'seib_tv': 'SEIB'}
    return country_layer_scope(countries.get(product), 3)


def layer3_cross_field_request(request):
    # Mirror only explicit country branches in cross_field/api.py.
    product = str(request.GET.get('type', 'tv') or '').lower()
    products = {
        'SEA': ('tv', 'sea_ref', 'sea_ldy', 'sea_ldy_dryer'),
        'SEM': ('sem_tv', 'sem_ref', 'sem_ldy', 'sem_ldy_dryer'),
        'SIEL': ('siel_tv', 'siel_ref', 'siel_ldy'),
        'SEG': ('seg_tv', 'seg_ref', 'seg_ldy', 'seg_ldy_dryer'),
        'SEIB': ('seib_tv', 'seib_ref', 'seib_ldy', 'seib_ldy_dryer'),
        'SEDA': ('seda_tv', 'seda_ref', 'seda_ldy'),
        'TSE': ('tse_tv', 'tse_ref', 'tse_ldy'),
    }
    country = next((code for code, names in products.items() if product in names), None)
    return country_layer_scope(country, 3)
