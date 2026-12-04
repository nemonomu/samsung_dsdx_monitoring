"""Apply the DX read budget only to explicitly permitted web requests."""
from functools import wraps
from apps.common.db_timeout import dx_read_timeout


def scoped_read(view, predicate=None):
    limited = dx_read_timeout(view)

    @wraps(view)
    def dispatch(request, *args, **kwargs):
        if request.method in ('GET', 'HEAD') and (predicate is None or predicate(request)):
            return limited(request, *args, **kwargs)
        return view(request, *args, **kwargs)

    return dispatch
