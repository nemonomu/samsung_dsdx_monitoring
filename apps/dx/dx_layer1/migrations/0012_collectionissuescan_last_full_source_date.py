from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('dx_layer1', '0011_columnstatisticsnote')]

    operations = [
        migrations.AddField(
            model_name='collectionissuescan',
            name='last_full_source_date',
            field=models.DateField(null=True),
        ),
    ]
