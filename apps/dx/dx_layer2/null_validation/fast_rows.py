"""Optional, single-snapshot NULL-free batch projection."""
import re

_MAX_IDENTITY_ROWS = 10000
_MAX_IDENTITY_BYTES = 4 * 1024 * 1024


# Kept in sync with str.strip by the full Unicode regression test.
_PYTHON_WHITESPACE = (
    '\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f '
    '\x85\xa0\u1680\u2000\u2001'
    '\u2002\u2003\u2004\u2005\u2006\u2007\u2008'
    '\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
)


def null_batch_rows(cursor, table, date_where, params, columns, column_config):
    """Return (rows, evidence identities, total), or None for the original path."""
    record_columns = list(dict.fromkeys(('id', 'item', 'retailer_sku_name', *columns)))
    if not columns or any(not re.fullmatch(r'[a-z_][a-z0-9_]*', col) for col in record_columns):
        return None
    cursor.execute(f"SELECT {', '.join(record_columns)} FROM {table} WHERE FALSE")
    types = {description[0]: description[1] for description in cursor.description}
    if (types.get('id') not in (20, 21, 23)
            or types.get('item') not in (25, 1043)
            or types.get('retailer_sku_name') not in (25, 1043)):
        return None
    conditions, extra_params = [], []
    for column in columns:
        check_type = column_config[column].get('check_type', 'both')
        if check_type == 'null':
            conditions.append(f'scoped."{column}" IS NULL')
        else:
            if types.get(column) not in (25, 1043):  # text and varchar only
                return None
            blank = f"OCTET_LENGTH(BTRIM(scoped.\"{column}\", %s)) = 0"
            extra_params.append(_PYTHON_WHITESPACE)
            conditions.append(f'(scoped."{column}" IS NOT NULL AND {blank})' if check_type == 'empty'
                              else f'(scoped."{column}" IS NULL OR {blank})')
    mixed_columns = ', '.join(f'scoped."{col}"' for col in record_columns)
    null_columns = ', '.join('NULL' for _ in record_columns)
    cursor.execute(f"""
        WITH scoped AS MATERIALIZED (
            SELECT {', '.join(record_columns)}, ROW_NUMBER() OVER () AS __l2_row_number
            FROM {table} WHERE {date_where}
        ), state AS (
            SELECT COUNT(*) AS total, COALESCE(BOOL_OR({' OR '.join(conditions)}), FALSE) AS has_missing,
                   COALESCE(SUM(COALESCE(OCTET_LENGTH(scoped.item), 0) +
                                COALESCE(OCTET_LENGTH(scoped.retailer_sku_name), 0)), 0) AS identity_bytes
            FROM scoped
        ), identities AS (
            SELECT ARRAY_AGG(scoped.id ORDER BY scoped.__l2_row_number) AS ids,
                   ARRAY_AGG(scoped.item ORDER BY scoped.__l2_row_number) AS items,
                   ARRAY_AGG(scoped.retailer_sku_name ORDER BY scoped.__l2_row_number) AS names
            FROM scoped CROSS JOIN state WHERE NOT state.has_missing
                AND state.total <= {_MAX_IDENTITY_ROWS} AND state.identity_bytes <= {_MAX_IDENTITY_BYTES}
        )
        SELECT state.total, FALSE AS has_missing, identities.ids, identities.items, identities.names,
               {null_columns}, NULL::bigint AS row_order
        FROM state CROSS JOIN identities WHERE NOT state.has_missing
            AND state.total <= {_MAX_IDENTITY_ROWS} AND state.identity_bytes <= {_MAX_IDENTITY_BYTES}
        UNION ALL
        SELECT state.total, TRUE AS has_missing, NULL, NULL, NULL,
               {mixed_columns}, scoped.__l2_row_number AS row_order
        FROM state CROSS JOIN scoped WHERE state.has_missing
            OR state.total > {_MAX_IDENTITY_ROWS} OR state.identity_bytes > {_MAX_IDENTITY_BYTES}
        ORDER BY row_order
    """, [*params, *extra_params])
    result = cursor.fetchall()
    total = result[0][0]
    if result[0][1]:
        return [dict(zip(record_columns, row[5:-1])) for row in result], None, total
    ids, items, names = (values or [] for values in result[0][2:5])
    if len(ids) != total or len(items) != total or len(names) != total:
        raise ValueError('NULL evidence identity count mismatch')
    evidence_records = [{'id': row_id, 'item': item, 'retailer_sku_name': name}
                        for row_id, item, name in zip(ids, items, names)]
    return [], evidence_records, total
