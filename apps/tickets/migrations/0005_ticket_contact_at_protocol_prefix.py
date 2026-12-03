from django.db import migrations, models


def backfill_contact_at(apps, schema_editor):
    """Chamados já existentes: a hora do contato passa a ser a própria hora do registro."""
    Ticket = apps.get_model("tickets", "Ticket")
    Ticket.objects.filter(contact_at__isnull=True).update(contact_at=models.F("created_at"))


class Migration(migrations.Migration):
    dependencies = [
        ("tickets", "0004_seed_excel_catalogs"),
    ]

    operations = [
        # Protocolo passa a ter o prefixo "ARK-" (ARK-DDMMAAAA-XXXXX = 18 caracteres).
        # Os protocolos antigos (DDMMAAAA-XXXXX) são mantidos como estão: eles aparecem
        # nas mensagens imutáveis da auditoria e não devem ser reescritos.
        migrations.AlterField(
            model_name="ticket",
            name="protocol",
            field=models.CharField(db_index=True, max_length=20, unique=True, verbose_name="Protocolo"),
        ),
        migrations.AlterField(
            model_name="ticket",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Registrado em"),
        ),
        migrations.AddField(
            model_name="ticket",
            name="contact_at",
            field=models.DateTimeField(db_index=True, null=True, verbose_name="Data/hora do contato"),
        ),
        migrations.RunPython(backfill_contact_at, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="ticket",
            name="contact_at",
            field=models.DateTimeField(
                db_index=True,
                help_text="Momento real em que o cliente fez contato. Base do tempo em aberto (SLA).",
                verbose_name="Data/hora do contato",
            ),
        ),
    ]
