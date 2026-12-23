from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('dx_layer1', '0014_columnreviewimage_note')]

    operations = [
        migrations.CreateModel(
            name='ColumnStatisticsMemoChange',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('environment', models.CharField(max_length=10)),
                ('country', models.CharField(max_length=4)),
                ('product', models.CharField(max_length=12)),
                ('retailer', models.CharField(max_length=80)),
                ('column', models.CharField(max_length=120)),
                ('source_date', models.DateField(db_index=True)),
                ('memo_key', models.CharField(max_length=80)),
                ('source_keys', models.JSONField(default=list)),
                ('text', models.TextField(max_length=2000, null=True)),
                ('revision', models.PositiveIntegerField()),
                ('created_by', models.CharField(max_length=150)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={'constraints': [models.UniqueConstraint(
                fields=('environment', 'source_date', 'memo_key', 'revision'),
                name='column_memo_change_revision',
            )]},
        ),
    ]
