"""Typed column projection for NULL summary reads only."""


def source_columns(cursor, table_name):
    cursor.execute(f'SELECT source.* FROM {table_name} source WHERE FALSE')
    return {column[0] for column in cursor.description}


def select_columns(available, required):
    columns = list(dict.fromkeys(('id', 'item', 'retailer_sku_name', 'account_name', 'batch_id', *required)))
    return [column for column in columns if column in available]


def selection_sql(columns):
    if not columns:
        return 'source.*'
    return ', '.join('source."' + column.replace('"', '""') + '"' for column in columns)


def projection_for_request(cursor, table_name):
    cached = None

    def build(required):
        nonlocal cached
        if cached is None:
            cached = source_columns(cursor, table_name)
        return select_columns(cached, required)

    return build
