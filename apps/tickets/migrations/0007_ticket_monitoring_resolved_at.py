import re
from datetime import datetime
from zoneinfo import ZoneInfo

from django.db import migrations, models

# Texto gravado pela integração: "Problema resolvido pelo monitoramento em DD/MM/AAAA HH:MM:SS."
RESOLVED_RE = re.compile(r"em (\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2})")
LOCAL_TZ = ZoneInfo("America/Sao_Paulo")


def backfill_monitoring_resolved_at(apps, schema_editor):
    """Chamados do Zabbix que já receberam a nota de resolução passam a mostrar o selo verde."""
    TicketEvent = apps.get_model("tickets", "TicketEvent")
    Ticket = apps.get_model("tickets", "Ticket")
    notes = (
        TicketEvent.objects.filter(metadata__zabbix_recovery=True, ticket__monitoring_resolved_at__isnull=True)
        .order_by("created_at")
    )
    for note in notes:
        resolved_at = note.created_at
        match = RESOLVED_RE.search(note.message or "")
        if match:
            try:
                resolved_at = datetime.strptime(match.group(1), "%d/%m/%Y %H:%M:%S").replace(tzinfo=LOCAL_TZ)
            except ValueError:
                pass
        Ticket.objects.filter(pk=note.ticket_id, monitoring_resolved_at__isnull=True).update(
            monitoring_resolved_at=resolved_at
        )


class Migration(migrations.Migration):
    dependencies = [
        ("tickets", "0006_ticket_source_external_event"),
    ]

    operations = [
        migrations.AddField(
            model_name="ticket",
            name="monitoring_resolved_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Normalizado no monitoramento em"),
        ),
        migrations.RunPython(backfill_monitoring_resolved_at, migrations.RunPython.noop),
    ]
