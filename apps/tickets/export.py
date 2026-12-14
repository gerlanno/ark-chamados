import csv
from dataclasses import dataclass
from typing import Callable

from django.db.models import QuerySet
from django.http import HttpResponse
from django.utils import timezone

from .models import Ticket


def _fmt_dt(dt) -> str:
    if not dt:
        return ""
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M")


def sanitize_csv_cell(value) -> str:
    """Previne execução de fórmulas ao abrir o CSV no Excel (CSV injection)."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        # Mantém números negativos simples intactos; neutraliza qualquer expressão suspeita
        if text[0] == "-" and text[1:].replace(".", "", 1).replace(",", "", 1).isdigit():
            return text
        return f"'{text}"
    return text


@dataclass(frozen=True)
class ExportColumn:
    key: str
    label: str
    default_selected: bool
    getter: Callable[[Ticket], str]


EXPORT_COLUMNS: list[ExportColumn] = [
    ExportColumn("protocol", "Protocolo", True, lambda t: t.protocol),
    ExportColumn("bdesk_ticket", "Ticket Bdesk", True, lambda t: t.bdesk_ticket or ""),
    ExportColumn("client_code", "Código Cliente", True, lambda t: t.client_code),
    ExportColumn("designator", "Designador", True, lambda t: t.designator),
    ExportColumn("contact_email", "E-mail", True, lambda t: t.contact_email),
    ExportColumn("contact_info", "Contato", True, lambda t: t.contact_info),
    ExportColumn("solver_department", "Departamento Solucionador", True, lambda t: t.solver_department.name),
    ExportColumn("classification", "Classificação", True, lambda t: t.classification),
    ExportColumn("priority", "Prioridade", True, lambda t: t.priority),
    ExportColumn("status", "Status", True, lambda t: t.status),
    ExportColumn("is_closed", "Encerrado", True, lambda t: "Sim" if t.is_closed else "Não"),
    ExportColumn("assignee", "Responsável", True, lambda t: t.assignee.name if t.assignee else "Não atribuído"),
    ExportColumn("subject", "Assunto", True, lambda t: t.subject),
    ExportColumn("description", "Descrição", False, lambda t: t.description),
    ExportColumn("created_by", "Aberto por", True, lambda t: t.created_by.name),
    ExportColumn("contact_at", "Data/Hora do Contato", True, lambda t: _fmt_dt(t.contact_at)),
    ExportColumn("created_at", "Registrado em", True, lambda t: _fmt_dt(t.created_at)),
    ExportColumn("open_duration", "Tempo Aberto", True, lambda t: t.open_duration_display),
    ExportColumn("updated_at", "Última Atualização", False, lambda t: _fmt_dt(t.updated_at)),
    ExportColumn("normalization_at", "Data de Normalização", True, lambda t: _fmt_dt(t.normalization_at)),
    ExportColumn(
        "closure_classification",
        "Classificação de Encerramento",
        True,
        lambda t: t.closure_classification.name if t.closure_classification else "",
    ),
    ExportColumn("closed_by", "Encerrado por", False, lambda t: t.closed_by.name if t.closed_by else ""),
    ExportColumn("closed_at", "Data de Encerramento", False, lambda t: _fmt_dt(t.closed_at)),
]

EXPORT_COLUMN_MAP: dict[str, ExportColumn] = {col.key: col for col in EXPORT_COLUMNS}


def build_tickets_csv_response(
    queryset: QuerySet[Ticket],
    selected_keys: list[str] | None = None,
    delimiter: str = ";",
) -> HttpResponse:
    """Gera download CSV com UTF-8 BOM respeitando colunas escolhidas e filtros ativos."""
    chosen = [EXPORT_COLUMN_MAP[k] for k in (selected_keys or []) if k in EXPORT_COLUMN_MAP]
    if not chosen:
        chosen = [col for col in EXPORT_COLUMNS if col.default_selected]

    sep = "," if delimiter == "," else ";"
    now_str = timezone.localtime().strftime("%d%m%Y-%H%M")
    filename = f"ark-chamados-{now_str}.csv"

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")

    writer = csv.writer(response, delimiter=sep, quoting=csv.QUOTE_MINIMAL)
    writer.writerow([col.label for col in chosen])

    for ticket in queryset.iterator(chunk_size=500):
        writer.writerow([sanitize_csv_cell(col.getter(ticket)) for col in chosen])

    return response


def build_bulk_closed_csv_response(rows: list[dict]) -> HttpResponse:
    """CSV do analítico "Encerrados em lote" (mesmo recorte da tela, colunas fixas)."""
    now_str = timezone.localtime().strftime("%d%m%Y-%H%M")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="ark-encerrados-em-lote-{now_str}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=";", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(
        [
            "Protocolo",
            "Código Cliente",
            "Designador",
            "Departamento Solucionador",
            "Classificação de Encerramento",
            "Data/Hora do Contato",
            "Data de Normalização",
            "Duração da queda",
            "Data de Encerramento",
            "Tempo até encerrar",
            "Encerrado por",
        ]
    )
    for row in rows:
        t = row["ticket"]
        values = [
            t.protocol,
            t.client_code,
            t.designator,
            t.solver_department.name,
            row["closure"],
            _fmt_dt(t.contact_at),
            _fmt_dt(t.normalization_at),
            row["outage"],
            _fmt_dt(t.closed_at),
            row["to_close"],
            t.closed_by.name if t.closed_by else "",
        ]
        writer.writerow([sanitize_csv_cell(v) for v in values])
    return response
