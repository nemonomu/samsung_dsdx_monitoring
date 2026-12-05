"""Register correction-history IDs for the existing SEM cross-field rules."""
from django.core.management.base import BaseCommand, CommandError

from apps.common.db import dx_connection, dx_table
from apps.common.sem_retail import SEM_SOURCE_CONFIG
from apps.dx.dx_layer3.cross_field.sem_services import legacy_rule_definitions


class Command(BaseCommand):
    help = 'Register SEM Liverpool, HomeDepot and Coppel cross-field rule IDs.'

    def handle(self, *args, **options):
        rules = 'public.' + dx_table('monitoring_validation_rules')
        with dx_connection() as (connection, cursor):
            cursor.execute(f'LOCK TABLE {rules} IN SHARE ROW EXCLUSIVE MODE')
            for key, source in SEM_SOURCE_CONFIG.items():
                for order, (rule, retailers) in enumerate(legacy_rule_definitions(source), 1):
                    rule_key, name, field1, field2, message = rule
                    code = f'{key}_{rule_key}'
                    scope = (source['section_code'], source['table_name'], code, rule_key)
                    cursor.execute(f"""
                        UPDATE {rules} SET is_active = TRUE
                        WHERE rule_type = 'crossfield' AND section_code = %s AND table_name = %s
                          AND detail_code = %s AND validation_type = %s
                    """, scope)
                    if cursor.rowcount > 1:
                        raise CommandError(f'Duplicate SEM rule registration: {code}')
                    if cursor.rowcount == 0:
                        fields = '|'.join(field for field in (field1, field2) if field)
                        retailer = retailers[0] if len(retailers) == 1 else 'all'
                        cursor.execute(f"""
                            INSERT INTO {rules}
                                (rule_type, section_code, section_name, detail_code, detail_name,
                                 table_name, date_column, product_line, retailer, field1, field2,
                                 validation_type, check_type, error_message, display_columns, select_fields,
                                 query, query_detail, sort_order, is_active, created_at, created_id)
                            VALUES ('crossfield', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                    %s, 'cross_field', %s, %s, %s, '', '', %s, TRUE, NOW(), %s)
                        """, (source['section_code'], source['display_name'], code, name,
                              source['table_name'], source['date_column'], key, retailer, field1,
                              field2, rule_key, message, fields, fields, order, 'setup_sem_legacy_crossfield'))
            connection.commit()
        self.stdout.write(self.style.SUCCESS('SEM cross-field rule IDs registered.'))
