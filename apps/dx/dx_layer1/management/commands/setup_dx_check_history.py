from django.core.management.base import BaseCommand

from apps.common.db import dx_connection
from apps.common.dx_check_history import prepare_history


class Command(BaseCommand):
    help = 'Prepare the PostgreSQL audit table for closeout notes and collection issues.'

    def handle(self, *args, **options):
        with dx_connection() as (connection, cursor):
            prepare_history(cursor)
            connection.commit()
        self.stdout.write(self.style.SUCCESS('DX closeout history table ready.'))
