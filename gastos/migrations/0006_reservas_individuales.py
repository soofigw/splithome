from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("gastos", "0005_liquidacion_cancelada")]

    operations = [
        migrations.RemoveConstraint(
            model_name="liquidacion",
            name="liquidacion_abierta_por_casa",
        ),
    ]
