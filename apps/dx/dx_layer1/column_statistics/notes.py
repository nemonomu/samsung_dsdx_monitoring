"""Dated column remarks and assignment of preserved remarks without a data date."""
from collections import defaultdict
from datetime import date, timedelta, timezone as tz
from difflib import SequenceMatcher
from hashlib import sha256
import json
import logging
import re
from unicodedata import normalize
from uuid import UUID

from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Count, Prefetch, Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from apps.common.inspection_dates import COUNTRY_OFFSETS
from apps.dx.dx_document.manual import dx_access
from apps.dx.dx_document.manual_catalog import retailer_token
from apps.dx.dx_layer1.collection_issues.retry import retry_locked_write
from apps.dx.dx_layer1.collection_issues.services import environment
from apps.dx.dx_layer1.models import (
    CollectionIssue, ColumnNormalReview, ColumnReviewImage, ColumnStatisticsMemoChange,
    ColumnStatisticsNote, ColumnStatisticsNoteEntry,
)

from .reviews import image_url, read_images
from .services import EXCLUDED_COLUMNS, catalog


# The duplicate cleanup applies to the requested data date only.
MEMO_CLEANUP_DATE = date(2026, 12, 23)


def selection(data):
    country, product, retailer, column = (data.get(k) for k in ('country', 'product', 'retailer', 'column'))
    if not all(isinstance(v, str) for v in (country, product, retailer, column)):
        raise ValueError('국가·제품군·리테일러·컬럼을 확인하세요.')
    if column and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,119}', column):
        raise ValueError('컬럼명이 올바르지 않습니다.')
    token = retailer_token(retailer)
    if not any(s['country'] == country and s['product'] == product and
               any(retailer_token(r) == token for r in s['retailers']) for s in catalog()):
        raise ValueError('등록된 국가·제품군·리테일러를 선택하세요.')
    return dict(environment=environment(), country=country, product=product, retailer=token, column=column)


def source_day(value):
    try:
        day = date.fromisoformat(value)
        if value == day.isoformat() and day <= timezone.localdate(timezone=tz(timedelta(hours=9))):
            return day
    except (TypeError, ValueError):
        pass
    raise ValueError('판정 데이터일을 확인해주세요.')


def serialize(note):
    item = {'text': note.text, 'created_at': note.created_at.isoformat()}
    if isinstance(note, ColumnStatisticsNote):
        return {**item, 'memo_key': f'legacy:{note.pk}', 'legacy_id': note.pk, 'revision': note.revision,
                'updated_at': note.updated_at.isoformat(), 'has_excerpt': getattr(note, 'has_excerpt', False)}
    images = [{'url': image_url(image)} for image in note.images.all()]
    return {**item, 'memo_key': f'note:{note.pk}', 'created_by': note.created_by, 'images': images}


def same_memo(left, right):
    left, right = (re.sub(r'[^\w]+', '', normalize('NFKC', text).casefold()) for text in (left, right))
    return bool(left and right and (left == right or (
        min(len(left), len(right)) >= 12
        and re.findall(r'\d+', left) == re.findall(r'\d+', right)
        and SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.9
    )))


def decisions_for(scope, column, day, *, include_earlier=True):
    period = {'source_date__lte': day} if include_earlier else {'source_date': day}
    records = ColumnNormalReview.objects.filter(
        environment=scope['environment'], context__country=scope['country'],
        context__product=scope['product'], context__column=column, **period,
    ).order_by('-source_date', '-pk')
    decisions = []
    for record in records.iterator():
        context = record.context
        if retailer_token(context['retailer']) != scope['retailer']:
            continue
        for index, entry in reversed(list(enumerate(record.history))):
            decisions.append({
                **entry, 'source_date': str(record.source_date), 'memo_key': f'review:{record.pk}:{index}',
                'baseline': context.get('baseline'), 'current': context.get('current'),
                'status': context.get('status'), 'batch_ids': context.get('batch_ids'),
            })
    return sorted(decisions, key=lambda entry: (entry['source_date'], entry['at']), reverse=True)


def review_memo(decision):
    if decision['action'] != 'confirm' and not decision.get('memo_in_notes'):
        return None
    memo, images = decision.get('memo') or '', decision.get('images') or []
    if not memo and not images:
        return None
    return {'text': memo, 'images': images, 'created_at': decision['at'], 'memo_key': decision.get('memo_key'),
            'created_by': decision.get('username', '')}


def source_keys(entry):
    return entry.get('source_keys') or ([entry['memo_key']] if entry.get('memo_key') else [])


def merge_images(target, entry):
    target['source_keys'] = list(dict.fromkeys((*source_keys(target), *source_keys(entry))))
    if entry.get('images'):
        unique = {image['url']: image for image in (*target.get('images', ()), *entry['images'])}
        target['images'] = list(unique.values())


def cleanup_day_memos(entries):
    day = MEMO_CLEANUP_DATE
    prefix = re.compile(
        rf'^\s*(?:{day.year}\s*[-./년]\s*)?{day.month}\s*[-./월]\s*{day.day}(?:\s*일|\.)?'
        r'(?!\d)(?:\s+|(?=\[)|$)'
    )
    ordered = sorted(entries, key=lambda entry: parse_datetime(entry['created_at']))
    grouped = []
    for entry in ordered:
        text = prefix.sub('', normalize('NFKC', entry['text']), count=1)
        first = next((candidate for candidate, original in grouped if same_memo(original, text)), None)
        if first is None:
            grouped.append((entry, text))
        else:
            merge_images(first, entry)
    return [entry for entry, _ in grouped]


def add_review_memos(entries, decisions, day):
    review_notes = [memo for decision in decisions if decision['source_date'] == str(day)
                    and (memo := review_memo(decision)) is not None]
    if day == MEMO_CLEANUP_DATE:
        entries[:] = cleanup_day_memos([*entries, *review_notes])
        return
    for note in review_notes:
        memo = note['text']
        matching = next((entry for entry in entries if same_memo(entry['text'], memo)), None)
        if matching is None and not memo and entries:
            matching = entries[0]
        if matching is None:
            entries.append(note)
        else:
            merge_images(matching, note)


def note_images(query):
    return query.prefetch_related(Prefetch('images',
                                           queryset=ColumnReviewImage.objects.only('pk', 'note_id')))


def memo_changes(scope, day, *, include_earlier=False):
    period = {'source_date__lte': day} if include_earlier else {'source_date': day}
    changes = {}
    for change in ColumnStatisticsMemoChange.objects.filter(**scope, **period).order_by('pk').iterator():
        for key in change.source_keys:
            changes[str(change.source_date), key] = change
    return changes


def display_memos(entries, changes, day=None):
    visible = []
    for entry in entries:
        source_day = str(day) if day is not None else entry['source_date']
        matching = [changes[source_day, key] for key in source_keys(entry) if (source_day, key) in changes]
        change = max(matching, key=lambda item: item.pk, default=None)
        if change and (change.text is None or change.memo_key not in source_keys(entry)):
            continue
        if change:
            entry = {**entry, 'text': change.text, 'memo_revision': change.revision,
                     'edited_at': change.created_at.isoformat(), 'edited_by': change.created_by}
        visible.append(entry)
    return visible


def scoped_day_memos(scope, day, *, created_before=None):
    period = {'source_date': day}
    if created_before is not None:
        period['created_at__lt'] = created_before
    entries = [serialize(note) for note in note_images(
        ColumnStatisticsNoteEntry.objects.filter(**scope, **period).order_by('-pk'))]
    entries.extend(serialize(note) for note in ColumnStatisticsNote.objects.filter(
        **scope, **period).exclude(text=''))
    decisions = decisions_for(scope, scope['column'], day, include_earlier=False)
    if created_before is not None:
        decisions = [entry for entry in decisions if (at := parse_datetime(entry['at'])) is not None
                     and at.tzinfo is not None and at < created_before]
    add_review_memos(entries, decisions, day)
    return entries


def attach_detected_counts(entries, scope, retailer):
    days = {entry['source_date'] for entry in entries}
    if not days:
        return
    detected = {str(issue.source_date): issue for issue in CollectionIssue.objects.filter(
        **{**scope, 'retailer': retailer}, source_date__in=days,
    ).only('source_date', 'first_detected_at', 'baseline', 'observed_count', 'severity')}
    for entry in entries:
        issue = detected.get(entry['source_date'])
        if issue and issue.first_detected_at <= parse_datetime(entry['created_at']):
            entry.update(baseline=issue.baseline, current=issue.observed_count, status=issue.severity)


def list_notes(data):
    scope = selection({**data, 'column': data.get('column', '')})
    column = scope.pop('column')
    if column:
        scope['column'] = column
    day = source_day(data.get('source_date'))
    grouped = defaultdict(list)
    dated = ColumnStatisticsNoteEntry.objects.filter(**scope)
    for note in note_images(dated.filter(source_date=day).order_by('-pk')):
        grouped[note.column].append(serialize(note))
    unassigned = {}
    legacy = ColumnStatisticsNote.objects.filter(**scope).filter(
        Q(source_date=day) | Q(source_date__isnull=True)).exclude(text='').select_related('dated_excerpt')
    for note in legacy:
        if note.source_date is None:
            excerpt = getattr(note, 'dated_excerpt', None)
            unassigned[note.column] = {**serialize(note), 'has_excerpt': excerpt is not None,
                                       'excerpt_text': excerpt.text if excerpt else ''}
        else:
            grouped[note.column].append(serialize(note))
    result = {'notes': grouped, 'unassigned': unassigned}
    changes = memo_changes(scope, day, include_earlier=bool(column))
    if column:
        decisions = decisions_for(scope, column, day)
        add_review_memos(grouped[column], decisions, day)
        earlier = [
            {**serialize(note), 'source_date': str(note.source_date)}
            for note in note_images(dated.filter(source_date__lt=day).order_by('-source_date', '-pk'))
        ]
        earlier.extend(
            {**serialize(note), 'source_date': str(note.source_date)}
            for note in ColumnStatisticsNote.objects.filter(**scope, source_date__lt=day).exclude(text='')
        )
        canonical_retailer = next(
            name for source in catalog()
            if (source['country'], source['product']) == (scope['country'], scope['product'])
            for name in source['retailers'] if retailer_token(name) == scope['retailer']
        )
        earlier = display_memos(earlier, changes)
        attach_detected_counts(earlier, scope, canonical_retailer)
        result.update(decisions=decisions, earlier_notes=sorted(
            earlier, key=lambda entry: (entry['source_date'], entry['created_at']), reverse=True))
    for key, entries in grouped.items():
        grouped[key] = display_memos(entries, changes, day)
    return JsonResponse(result)


def note_summary(data):
    start, end = (source_day(data.get(key)) for key in ('start_date', 'end_date'))
    if start > end:
        raise ValueError('메모 조회 시작일과 종료일을 확인해주세요.')
    scope = {'environment': environment()}
    for field in ('country', 'product'):
        if data.get(field):
            scope[field] = data[field]
    if data.get('retailer'):
        scope['retailer'] = retailer_token(data['retailer'])
    if data.get('inspection_range') == '1':
        offsets = [COUNTRY_OFFSETS.get(scope['country'], 0)] if 'country' in scope else COUNTRY_OFFSETS.values()
        start += timedelta(days=max(min(offsets), 1 - start.toordinal()))
        end += timedelta(days=max(offsets))
    keys = ('country', 'product', 'retailer', 'column', 'source_date')
    period = Q(source_date__range=(start, end))
    entries = ColumnStatisticsNoteEntry.objects.filter(period, **scope).order_by().values_list(*keys)
    counts = {tuple(fields): count for *fields, count in entries.annotate(count=Count('pk'))}
    for key in ColumnStatisticsNote.objects.filter(period | Q(source_date__isnull=True), **scope).exclude(
            text='').values_list(*keys):
        counts[key] = counts.get(key, 0) + 1
    if start <= MEMO_CLEANUP_DATE <= end:
        counts.update(cleanup_day_counts(scope, keys))
    changed_scopes = ColumnStatisticsMemoChange.objects.filter(period, **scope).order_by().values_list(*keys).distinct()
    for key in changed_scopes:
        day = key[-1]
        identity = {'environment': scope['environment'], **dict(zip(keys[:-1], key[:-1]))}
        entries = display_memos(scoped_day_memos(identity, day), memo_changes(identity, day), day)
        counts[key] = len(entries)
    return JsonResponse({'counts': [[*key, count] for key, count in counts.items()]})


def cleanup_day_counts(scope, keys):
    day = MEMO_CLEANUP_DATE
    entries = defaultdict(list)
    for model in (ColumnStatisticsNoteEntry, ColumnStatisticsNote):
        for row in model.objects.filter(**scope, source_date=day).exclude(text='').values_list(
                *keys, 'text', 'created_at'):
            entries[tuple(row[:-2])].append({'text': row[-2], 'created_at': row[-1].isoformat()})
    reviews = ColumnNormalReview.objects.filter(environment=scope['environment'], source_date=day)
    for field in ('country', 'product'):
        if field in scope:
            reviews = reviews.filter(**{f'context__{field}': scope[field]})
    for context, history in reviews.values_list('context', 'history').iterator():
        retailer = retailer_token(context['retailer'])
        if scope.get('retailer', retailer) != retailer:
            continue
        key = (context['country'], context['product'], retailer, context['column'], day)
        entries[key].extend(memo for decision in history if (memo := review_memo(decision)) is not None)
    return {key: len(cleanup_day_memos(notes)) for key, notes in entries.items()}


def assign_legacy(identity, day, legacy_id, revision):
    if type(legacy_id) is not int or not 1 <= legacy_id < 2**53 \
            or type(revision) is not int or not 1 <= revision < 2**31:
        raise ValueError('연결할 기존 비고를 확인해주세요.')
    matching = ColumnStatisticsNote.objects.filter(
        **identity, pk=legacy_id, revision=revision, dated_excerpt__isnull=True).exclude(text='')
    matching.filter(source_date__isnull=True).update(source_date=day)
    note = matching.filter(source_date=day).first()
    if note is None:
        return JsonResponse({'error': '기존 비고가 변경되었습니다. 다시 조회해주세요.'}, status=409)
    return JsonResponse({'note': serialize(note)})


@transaction.atomic
def change_memo(identity, day, data, author):
    key, revision, action = data.get('memo_key'), data.get('memo_revision'), data.get('action')
    if (not isinstance(key, str) or not re.fullmatch(r'(?:note|legacy):\d+|review:\d+:\d+', key)
            or len(key) > 80 or type(revision) is not int or not 0 <= revision < 2**31 - 1):
        raise ValueError('수정할 메모를 확인해주세요.')
    text = data.get('text') if action == 'edit' else None
    if action == 'edit' and (not isinstance(text, str) or not text.strip() or len(text) > 2000 or '\x00' in text):
        raise ValueError('비고를 1~2000자로 입력해주세요.')
    entries = scoped_day_memos(identity, day)
    original = next((entry for entry in entries if entry.get('memo_key') == key), None)
    if original is None:
        return JsonResponse({'error': '해당 날짜의 메모를 찾을 수 없습니다.'}, status=404)
    visible = display_memos([original], memo_changes(identity, day), day)
    if not visible or visible[0].get('memo_revision', 0) != revision:
        return JsonResponse({'error': '메모가 이미 변경되었습니다. 다시 조회해주세요.'}, status=409)
    ColumnStatisticsMemoChange.objects.create(
        **identity, source_date=day, memo_key=key, source_keys=source_keys(original),
        text=text.strip() if text is not None else None, revision=revision + 1, created_by=author,
    )
    return JsonResponse({'saved': True})


@transaction.atomic
def append_note(identity, day, text, request_id, author, images=()):
    if not isinstance(text, str) or not text.strip() or len(text) > 2000 or '\x00' in text:
        raise ValueError('비고를 1~2000자로 입력해주세요.')
    if not isinstance(request_id, str) or len(request_id) != 36:
        raise ValueError('저장 요청 번호를 확인해주세요.')
    try:
        token = UUID(request_id)
    except ValueError as exc:
        raise ValueError('저장 요청 번호를 확인해주세요.') from exc
    values = {**identity, 'source_date': day, 'text': text.strip(), 'created_by': author}
    note, created = ColumnStatisticsNoteEntry.objects.get_or_create(request_id=token, defaults=values)
    digests = [sha256(raw).hexdigest() for raw, _ in images]
    if created:
        ColumnReviewImage.objects.bulk_create([
            ColumnReviewImage(note=note, revision=0, created_at=note.created_at,
                              content=raw, content_type=content_type, digest=digest)
            for (raw, content_type), digest in zip(images, digests)
        ])
    elif (any(getattr(note, key) != value for key, value in values.items())
          or list(note.images.order_by('pk').values_list('digest', flat=True)) != digests):
        return JsonResponse({'error': '이미 사용한 저장 요청입니다. 다시 조회해주세요.'}, status=409)
    return JsonResponse({'note': serialize(note)}, status=201 if created else 200)


@dx_access
@require_http_methods(['GET', 'POST'])
@csrf_protect
@never_cache
def notes(request):
    try:
        if request.method == 'GET':
            data = request.GET.dict()
            if data.get('summary') == '1':
                return note_summary(data)
            return list_notes(data)
        if request.content_type == 'multipart/form-data':
            data = request.POST.dict()
        else:
            if len(request.body) > 16000:
                return JsonResponse({'error': '비고는 최대 2000자까지 입력할 수 있습니다.'}, status=413)
            data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError('비고 입력을 확인해주세요.')
        identity = selection(data)
        if not identity['column'] or identity['column'] in EXCLUDED_COLUMNS:
            raise ValueError('수집 항목을 확인해주세요.')
        day = source_day(data.get('source_date'))
        if data.get('action') in ('edit', 'delete'):
            return retry_locked_write(lambda: change_memo(identity, day, data, request.user.get_username()))
        if 'legacy_id' in data:
            return retry_locked_write(lambda: assign_legacy(
                identity, day, data['legacy_id'], data.get('revision')))
        images = read_images(request.FILES.getlist('images'))
        return retry_locked_write(lambda: append_note(
            identity, day, data.get('text'), data.get('request_id'), request.user.get_username(), images))
    except (json.JSONDecodeError, UnicodeError):
        return JsonResponse({'error': '비고 입력을 확인해주세요.'}, status=400)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except IntegrityError:
        return JsonResponse({'error': '메모가 이미 변경되었습니다. 다시 조회해주세요.'}, status=409)
    except DatabaseError:
        logging.getLogger(__name__).exception('Column statistics note storage failed')
        return JsonResponse({'error': '비고에 접근하지 못했습니다. 잠시 후 다시 시도해주세요.'}, status=503)
