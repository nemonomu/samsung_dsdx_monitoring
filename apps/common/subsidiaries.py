"""Read the monitoring app's independent SQLite retail registry once per process."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from dataclasses import dataclass


@dataclass(frozen=True)
class Subsidiary:
    name: str
    inspection_offset: int
    region: str
    products: tuple


@dataclass(frozen=True)
class RetailSource:
    subsidiary_code: str
    product: str
    source_table: str
    backup_table: str
    date_column: str
    date_mode: str
    retailers: tuple


REGISTRY_FILE = Path(__file__).with_name('data') / 'dx_subsidiaries.sqlite3'


def _read_registry():
    uri = REGISTRY_FILE.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        retailers = {}
        for key, name in db.execute(
            'SELECT source_key, retailer FROM dx_subsidiary_retailer ORDER BY source_key, display_order'
        ):
            retailers.setdefault(key, []).append(name)
        sources = {
            key: RetailSource(*fields, tuple(retailers[key]))
            for key, *fields in db.execute(
                'SELECT source_key, subsidiary_code, product, source_table, backup_table, '
                'date_column, date_mode FROM dx_subsidiary_source ORDER BY subsidiary_code, display_order'
            )
        }
        subsidiaries = {
            code: Subsidiary(name, offset, region, tuple(
                s.product for s in sources.values() if s.subsidiary_code == code
            ))
            for code, name, offset, region in db.execute(
                'SELECT code, country_name, inspection_offset, region FROM dx_subsidiary ORDER BY display_order'
            )
        }
    return subsidiaries, sources


SUBSIDIARIES, RETAIL_SOURCES = _read_registry()
COUNTRY_CODES = tuple(SUBSIDIARIES)
COUNTRY_NAMES = {code: sub.name for code, sub in SUBSIDIARIES.items()}
INSPECTION_OFFSETS = {code: sub.inspection_offset for code, sub in SUBSIDIARIES.items()}


def _region_groups(americas):
    if americas is None:
        members = {code for code, sub in SUBSIDIARIES.items() if sub.region == 'americas'}
    else:
        members = {code.strip().upper() for code in americas.split(',') if code.strip()}
        unknown = members.difference(SUBSIDIARIES)
        if unknown:
            raise ValueError(f'Unknown DX_AMERICAS_SUBSIDIARIES: {sorted(unknown)}')
    return {
        'americas': tuple(code for code in COUNTRY_CODES if code in members),
        'global': tuple(code for code in COUNTRY_CODES if code not in members),
    }


REGIONS = _region_groups(os.environ.get('DX_AMERICAS_SUBSIDIARIES'))


def region_of(code):
    if code not in SUBSIDIARIES:
        raise KeyError(code)
    return 'americas' if code in REGIONS['americas'] else 'global'


def codes_in(region):
    return REGIONS[region]
