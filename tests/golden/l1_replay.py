"""Replay saved L1 counts through the current pure normalizer; no network or DB."""
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from unittest.mock import patch
from django.test import override_settings
from pathlib import Path

from apps.common.inspection_dates import SOURCE_COUNTRY_BY_KEY
from apps.dx.dx_layer1.collection_statistics.calculations import normalize_check, current_volume_decision, OFFSETS
from apps.dx.dx_layer1.common.retail_verification import verification_state
from apps.dx.dx_layer1.dashboard import collection_services

HERE = Path(__file__).resolve().parent


def replay():
    fixture = json.loads((HERE / 'l1_saved_inputs.json').read_text(encoding='utf-8'))
    activation = json.loads((HERE / 'production_source_activation_20261202.json').read_text(encoding='utf-8'))
    transitions = defaultdict(set)
    for day, targets in activation.items():
        for target in targets:
            country, product, _ = target.split(':', 2)
            transitions[f'{country.lower()}_{product.lower()}'].add(day)
    outputs = {}
    for key, country in SOURCE_COUNTRY_BY_KEY.items():
        product = key[len(country) + 1:].upper()
        dates = {'2026-09-12'} | transitions[key]
        entries = fixture['sources'][key]
        source_slots = fixture['source_slots'][key]
        for transition in sorted(dates):
            for shift in (-1, 0, 1):
                # Activation dates are source dates; SEA/SEDA inspect D+1.
                source = date.fromisoformat(transition) + timedelta(days=shift)
                inspection = source + timedelta(days=OFFSETS[country])
                missing = {**entries[0], 'actual': 0, 'actual_count': 0, 'count': 0,
                           'total': 0, 'raw_count': 0, 'main_count': 0, 'bsr_count': 0,
                           'items': [], 'batch_id': '', 'collection_phase': 'complete'}
                pending = {**missing, 'status': 'PENDING', 'collection_phase': 'pending'}
                missing['status'] = 'CRITICAL'
                for phase, rows, slots in (
                    ('saved_counts_replay', entries, source_slots),
                    ('synthetic_pending', [pending], source_slots[:1]),
                    ('synthetic_missing', [missing], source_slots[:1]),
                ):
                    grouped = {}
                    for slot, row in zip(slots, rows):
                        grouped.setdefault(slot, []).append(row)
                    check = {'check_type': fixture['check_types'][country],
                             'phase': ('pending' if phase == 'synthetic_pending' else
                                       'complete' if phase == 'synthetic_missing' else fixture['check_phases'][country]),
                             'categories': [{'name': product, 'time_slots': [
                                 {'name': name, 'retailers': group} for name, group in grouped.items()
                             ]}]}
                    result = normalize_check(check, country, inspection)
                    outputs[f'{key}|{transition}|{shift:+}|{phase}'] = [
                        current_volume_decision(row, country) for row in result
                    ]
    # The saved observation has no validation_label field. These are synthetic
    # state inputs to the real state function, not observed missing-source cases.
    outputs['synthetic_receipt_states'] = {
        'pending_zero': verification_state({'phase': 'pending'}, {}, {'status': 'PENDING', 'actual': 0}),
        'pending_received': verification_state({'phase': 'pending'}, {}, {'status': 'PENDING', 'actual': 3}),
        'complete_missing': verification_state({'phase': 'complete'}, {}, {'status': 'CRITICAL', 'actual': 0}),
    }
    source = ('Costco', 'TV', 'synthetic_table', 'synthetic_date')
    def no_rows(_fetch, _source, _scope, _complete):
        return 0, None, None, 0, 0
    with patch.object(collection_services, 'SOURCES', (source,)), override_settings(DX_DDAY_RECEIPTS_DIR=None):
        outputs['synthetic_dday_cases'] = {
            label: collection_services.get_collection_status(date(2026, 12, 2),
                datetime(2026, 12, 2, hour, minute), read=no_rows)['retailers'][0]
            for label, hour, minute in [('before', 0, 0), ('after', 23, 59)]
        }
    return outputs
