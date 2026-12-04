# Local DX query timing

Set `DX_QUERY_PROFILE=1` before starting a local Django process with `DEBUG=True`.
Each request logs `dx_query_profile`: resolved view name, execute/executemany call
count, total execute time, and the 20 slowest calls (milliseconds, SHA-256 prefix
of the raw SQL, project-relative Python source path and line). SQL text, parameter values,
and URL paths are not logged. Use the source path and line to trace the call; the identifier distinguishes its
SQL strings without exposing them. The identifier is not a normalized SQL statement;
interpolated values change its hash. A failed execute is counted. Time excludes
connection setup, fetching rows after execute, and page rendering. A cache hit may
produce zero calls. Parallel requests have separate context-local profiles.

Coverage: cursors created through `apps.common.db.get_dx_connection()` in the
request's own thread, including `dx_connection()` and `execute_dx_query()`.
The Layer 1 daily and column overview pools and Layer 2 NULL review pool carry
the request context and are included when their work completes before the request
ends. Other worker threads, late work after a failed request, connections created
directly with psycopg2, custom cursor factories overriding the
default, Django ORM, MySQL and work outside the HTTP request are not included.
The output is therefore a partial count, not the total database load. Do not
activate the switch in production; `DEBUG=False` disables the middleware even if
it is installed. The profiler writes only to the configured Python logger.
