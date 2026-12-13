from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gastos", "0003_metodo_liquidacion")]

    operations = [
        migrations.AddField(
            model_name="liquidacion",
            name="version_checkout",
            field=models.PositiveSmallIntegerField(default=1, editable=False),
        ),
        migrations.AlterField(
            model_name="liquidacion",
            name="version_checkout",
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
    ]
