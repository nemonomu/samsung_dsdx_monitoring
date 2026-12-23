import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('dx_layer1', '0013_dated_column_statistics_notes')]

    operations = [
        migrations.AlterField(
            model_name='columnreviewimage',
            name='review',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='images', to='dx_layer1.columnnormalreview'),
        ),
        migrations.AddField(
            model_name='columnreviewimage',
            name='note',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='images', to='dx_layer1.columnstatisticsnoteentry'),
        ),
        migrations.AddConstraint(
            model_name='columnreviewimage',
            constraint=models.CheckConstraint(
                condition=(models.Q(review__isnull=False, note__isnull=True)
                           | models.Q(review__isnull=True, note__isnull=False)),
                name='column_review_image_has_one_owner',
            ),
        ),
    ]
