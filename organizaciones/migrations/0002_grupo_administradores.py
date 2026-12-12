from django.db import migrations


NOMBRE_GRUPO = "Administradores de plataforma"


def crear_grupo(apps, schema_editor):
    alias = schema_editor.connection.alias
    grupos = apps.get_model("auth", "Group").objects.using(alias)
    tipos = apps.get_model("contenttypes", "ContentType").objects.using(alias)
    permisos = apps.get_model("auth", "Permission").objects.using(alias)

    tipo, _ = tipos.get_or_create(app_label="organizaciones", model="organizacion")
    grupo, _ = grupos.get_or_create(name=NOMBRE_GRUPO)
    for codigo, nombre in [
        ("view_organizacion", "Can view organización"),
        ("aprobar_organizacion", "Puede aprobar organizaciones"),
    ]:
        permiso, _ = permisos.get_or_create(
            content_type=tipo, codename=codigo, defaults={"name": nombre}
        )
        grupo.permissions.add(permiso)


class Migration(migrations.Migration):
    dependencies = [
        ("organizaciones", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(crear_grupo, migrations.RunPython.noop)]
