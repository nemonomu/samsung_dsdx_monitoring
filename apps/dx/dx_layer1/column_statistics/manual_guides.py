import logging

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.dx.dx_document.manual import current_revision, dx_access, seed_data
from apps.dx.dx_document.manual_catalog import prepare_data
from apps.dx.dx_document.manual_links import guide_urls


@dx_access
@require_GET
@never_cache
def manual_guides(request):
    try:
        revision = current_revision()
        guides = guide_urls(prepare_data(revision.data if revision else seed_data()))
    except DatabaseError:
        logging.getLogger(__name__).exception('Column manual lookup failed')
        return JsonResponse({'guides': {}, 'manual_error': True})
    return JsonResponse({'guides': guides, 'manual_error': False})
