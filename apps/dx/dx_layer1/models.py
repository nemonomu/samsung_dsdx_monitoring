from django.db import models


class ColumnNormalReview(models.Model):
    """A manual decision on an exact source-day column comparison."""
    fingerprint = models.CharField(max_length=64, unique=True)
    environment = models.CharField(max_length=10)
    source_date = models.DateField(db_index=True)
    context = models.JSONField()
    active = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)
    history = models.JSONField(default=list)


class ColumnReviewImage(models.Model):
    review = models.ForeignKey(ColumnNormalReview, null=True, on_delete=models.PROTECT, related_name='images')
    note = models.ForeignKey('ColumnStatisticsNoteEntry', null=True, on_delete=models.PROTECT, related_name='images')
    revision = models.PositiveIntegerField()
    content = models.BinaryField()
    content_type = models.CharField(max_length=32)
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField()

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(review__isnull=False, note__isnull=True)
                       | models.Q(review__isnull=True, note__isnull=False)),
            name='column_review_image_has_one_owner',
        )]


class RetailRankReview(models.Model):
    """Audit of the exact three-day product comparison viewed by a reviewer."""
    fingerprint = models.CharField(max_length=64, unique=True)
    environment = models.CharField(max_length=10)
    source_date = models.DateField(db_index=True)
    context = models.JSONField()
    result = models.CharField(max_length=40, default='미확인')
    memo = models.TextField(blank=True)
    revision = models.PositiveIntegerField(default=0)
    updated_by = models.CharField(max_length=150)
    updated_at = models.DateTimeField()
    history = models.JSONField(default=list)


class RetailRankReviewImage(models.Model):
    """Immutable evidence retained by both current and historical rank reviews."""
    review = models.ForeignKey(RetailRankReview, on_delete=models.PROTECT, related_name='images')
    revision = models.PositiveIntegerField()
    name = models.CharField(max_length=200)
    content = models.BinaryField()
    content_type = models.CharField(max_length=32)
    size = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField()


class ColumnCheckLink(models.Model):
    """Preserve old check URLs after the URL editor was retired."""

    environment = models.CharField(max_length=10)
    country = models.CharField(max_length=4)
    product = models.CharField(max_length=12)
    retailer = models.CharField(max_length=80)
    column = models.CharField(max_length=120, blank=True)
    url = models.URLField(max_length=4000)
    revision = models.PositiveIntegerField(default=1)
    updated_by = models.CharField(max_length=150)
    updated_at = models.DateTimeField()
    history = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['environment', 'country', 'product', 'retailer', 'column'],
            name='column_check_link_unique')]


class ColumnStatisticsNote(models.Model):
    environment = models.CharField(max_length=10)
    country = models.CharField(max_length=4)
    product = models.CharField(max_length=12)
    retailer = models.CharField(max_length=80)
    column = models.CharField(max_length=120)
    source_date = models.DateField(null=True)
    text = models.TextField(max_length=2000, blank=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['environment', 'country', 'product', 'retailer', 'column'],
            name='column_statistics_note_unique')]


class ColumnStatisticsNoteEntry(models.Model):
    environment = models.CharField(max_length=10)
    country = models.CharField(max_length=4)
    product = models.CharField(max_length=12)
    retailer = models.CharField(max_length=80)
    column = models.CharField(max_length=120)
    source_date = models.DateField()
    text = models.TextField(max_length=2000)
    created_by = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    request_id = models.UUIDField(unique=True, editable=False)
    legacy_source = models.OneToOneField(
        ColumnStatisticsNote, null=True, on_delete=models.PROTECT, related_name='dated_excerpt')

    class Meta:
        indexes = [models.Index(
            fields=['environment', 'country', 'product', 'retailer', 'source_date'],
            name='column_note_entry_scope')]


class ColumnStatisticsMemoChange(models.Model):
    """Changes to a memo's display, linked to its original note or review events."""
    environment = models.CharField(max_length=10)
    country = models.CharField(max_length=4)
    product = models.CharField(max_length=12)
    retailer = models.CharField(max_length=80)
    column = models.CharField(max_length=120)
    source_date = models.DateField(db_index=True)
    memo_key = models.CharField(max_length=80)
    source_keys = models.JSONField(default=list)
    text = models.TextField(max_length=2000, null=True)
    revision = models.PositiveIntegerField()
    created_by = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=('environment', 'source_date', 'memo_key', 'revision'),
            name='column_memo_change_revision',
        )]


class CollectionDailySnapshot(models.Model):
    country = models.CharField(max_length=4)
    inspection_date = models.DateField()
    source_date = models.DateField()
    rows = models.JSONField(default=list)
    digest = models.CharField(max_length=64)
    refresh_error = models.BooleanField(default=False)
    updated_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['country', 'inspection_date'], name='collection_daily_unique')]
        indexes = [models.Index(fields=['country', 'source_date'], name='collection_daily_source')]


class CollectionWeeklySnapshot(models.Model):
    country = models.CharField(max_length=4)
    week_start = models.DateField()
    rows = models.JSONField(default=list)
    updated_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['country', 'week_start'], name='collection_week_unique')]


class CollectionStatisticsLease(models.Model):
    name = models.CharField(max_length=40, primary_key=True)
    owner = models.CharField(max_length=36)
    expires_at = models.DateTimeField()


class RetailNormalReview(models.Model):
    """Manual decisions are separate from automatic collection results."""

    fingerprint = models.CharField(max_length=64, unique=True)
    inspection_date = models.DateField(db_index=True)
    context = models.JSONField()
    active = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)
    history = models.JSONField(default=list)


class CollectionIssue(models.Model):
    """An original source-day incident; later dates never replace its evidence."""
    environment = models.CharField(max_length=10)
    country = models.CharField(max_length=4)
    product = models.CharField(max_length=12)
    retailer = models.CharField(max_length=80)
    source_date = models.DateField()
    column = models.CharField(max_length=120, blank=True)  # empty = whole collection
    severity = models.CharField(max_length=20)
    status = models.CharField(max_length=12, default='open')
    baseline = models.FloatField(null=True)
    observed_count = models.PositiveIntegerField()
    current_count = models.PositiveIntegerField()
    evidence = models.JSONField(default=dict)
    first_detected_at = models.DateTimeField()
    last_checked_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['environment', 'country', 'product', 'retailer', 'source_date', 'column'],
            name='collection_issue_unique')]
        indexes = [models.Index(fields=['environment', 'status', 'source_date'], name='collection_issue_open')]


class CollectionIssueEvent(models.Model):
    issue = models.ForeignKey(CollectionIssue, on_delete=models.CASCADE, related_name='events')
    action = models.CharField(max_length=20)
    username = models.CharField(max_length=150, blank=True)
    reason = models.TextField(blank=True)
    evidence = models.JSONField(default=dict)
    created_at = models.DateTimeField()


class CollectionIssueScan(models.Model):
    environment = models.CharField(max_length=10)
    country = models.CharField(max_length=4)
    product = models.CharField(max_length=12)
    retailer = models.CharField(max_length=80)
    coverage_start = models.DateField(null=True)
    start_basis = models.CharField(max_length=20, blank=True)
    scanned_through = models.DateField(null=True)
    last_full_source_date = models.DateField(null=True)
    last_checked_at = models.DateTimeField(null=True)
    error = models.BooleanField(default=False)
    policy_version = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['environment', 'country', 'product', 'retailer'], name='collection_issue_scan_unique')]
