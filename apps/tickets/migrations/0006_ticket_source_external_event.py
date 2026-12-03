from django.contrib.auth.hashers import make_password
from django.db import migrations, models

ZABBIX_USER_EMAIL = "zabbix@ark.local"


def create_zabbix_user(apps, schema_editor):
    """Usuário de sistema que assina os chamados abertos pelo Zabbix. Inativo e sem senha: não faz login."""
    User = apps.get_model("accounts", "User")
    User.objects.get_or_create(
        email=ZABBIX_USER_EMAIL,
        defaults={
            "name": "Zabbix (monitoramento)",
            "password": make_password(None),
            "is_active": False,
            "is_staff": False,
            "role": "user",
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("tickets", "0005_ticket_contact_at_protocol_prefix"),
        ("accounts", "0002_alter_user_role"),
    ]

    operations = [
        migrations.AddField(
            model_name="ticket",
            name="external_event_id",
            field=models.CharField(blank=True, default="", max_length=64, verbose_name="ID do evento externo"),
        ),
        migrations.AddField(
            model_name="ticket",
            name="source",
            field=models.CharField(
                choices=[("manual", "Manual"), ("zabbix", "Zabbix")],
                db_index=True,
                default="manual",
                max_length=20,
                verbose_name="Origem",
            ),
        ),
        migrations.AddConstraint(
            model_name="ticket",
            constraint=models.UniqueConstraint(
                condition=models.Q(("external_event_id", ""), _negated=True),
                fields=("source", "external_event_id"),
                name="uniq_ticket_source_external_event",
            ),
        ),
        # O reverse não remove o usuário: ele pode já ser autor de chamados e da auditoria (PROTECT).
        migrations.RunPython(create_zabbix_user, migrations.RunPython.noop),
    ]
