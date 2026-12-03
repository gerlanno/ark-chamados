from datetime import date

from django.db.models import Count, Q, QuerySet

from apps.accounts.models import User

from .models import Ticket

OPEN_STATUS_FILTER = Q(is_closed=False) & (Q(status=Ticket.Status.OPEN) | Q(status__istartswith="EM ABERTO"))
DONE_STATUS_FILTER = Q(is_closed=True) | Q(status=Ticket.Status.DONE)
CANCELED_STATUS_FILTER = Q(is_closed=False) & Q(status=Ticket.Status.CANCELED)
IN_PROGRESS_STATUS_FILTER = (
    Q(is_closed=False)
    & ~Q(status=Ticket.Status.OPEN)
    & ~Q(status__istartswith="EM ABERTO")
    & ~Q(status=Ticket.Status.DONE)
    & ~Q(status=Ticket.Status.CANCELED)
)


def _parse_iso_date(raw: str) -> date | None:
    val = (raw or "").strip()
    if not val:
        return None
    try:
        return date.fromisoformat(val)
    except ValueError:
        return None


def get_kpi_counts() -> dict[str, int]:
    """Retorna os totais globais dos cards KPI considerando apenas chamados não excluídos."""
    return Ticket.objects.filter(is_deleted=False).aggregate(
        total=Count("id"),
        open=Count("id", filter=OPEN_STATUS_FILTER),
        in_progress=Count("id", filter=IN_PROGRESS_STATUS_FILTER),
        done=Count("id", filter=DONE_STATUS_FILTER),
    )


def filter_tickets_queryset(params, user: User) -> QuerySet[Ticket]:
    """Aplica todos os filtros e ordenação da fila de chamados mantendo joins otimizados."""
    qs = Ticket.objects.filter(is_deleted=False).select_related(
        "solver_department",
        "assignee",
        "created_by",
        "closed_by",
        "closure_classification",
    )

    query = (params.get("q") or "").strip()
    if query:
        qs = qs.filter(
            Q(protocol__icontains=query)
            | Q(bdesk_ticket__icontains=query)
            | Q(client_code__icontains=query)
            | Q(designator__icontains=query)
            | Q(contact_email__icontains=query)
            | Q(contact_info__icontains=query)
            | Q(solver_department__name__icontains=query)
            | Q(classification__icontains=query)
            | Q(closure_classification__name__icontains=query)
            | Q(assignee__name__icontains=query)
            | Q(subject__icontains=query)
        )

    status = (params.get("status") or "ALL").strip()
    if status == "__GROUP_OPEN__":
        qs = qs.filter(OPEN_STATUS_FILTER)
    elif status == "__GROUP_PROGRESS__":
        qs = qs.filter(IN_PROGRESS_STATUS_FILTER)
    elif status == "__GROUP_DONE__":
        qs = qs.filter(DONE_STATUS_FILTER)
    elif status and status != "ALL":
        qs = qs.filter(status=status)

    priority = (params.get("priority") or "ALL").strip()
    if priority and priority != "ALL":
        qs = qs.filter(priority=priority)

    solver_dept = (params.get("solver_department") or "ALL").strip()
    if solver_dept and solver_dept != "ALL":
        if solver_dept.isdigit():
            qs = qs.filter(solver_department_id=int(solver_dept))
        else:
            qs = qs.filter(solver_department__name=solver_dept)

    classification = (params.get("classification") or "ALL").strip()
    if classification and classification != "ALL":
        qs = qs.filter(classification=classification)

    assignee = (params.get("assignee") or "ALL").strip()
    if assignee == "__ME__":
        qs = qs.filter(assignee_id=user.id)
    elif assignee == "__UNASSIGNED__":
        qs = qs.filter(assignee__isnull=True)
    elif assignee and assignee != "ALL":
        if assignee.isdigit():
            qs = qs.filter(assignee_id=int(assignee))
        else:
            qs = qs.filter(assignee__name=assignee)

    bdesk = (params.get("bdesk") or "ALL").strip()
    if bdesk == "__WITH_BDESK__":
        qs = qs.exclude(bdesk_ticket="")
    elif bdesk == "__WITHOUT_BDESK__":
        qs = qs.filter(bdesk_ticket="")
    elif bdesk and bdesk != "ALL":
        qs = qs.filter(bdesk_ticket=bdesk)

    date_from = _parse_iso_date(params.get("date_from") or "")
    if date_from:
        qs = qs.filter(contact_at__date__gte=date_from)

    date_to = _parse_iso_date(params.get("date_to") or "")
    if date_to:
        qs = qs.filter(contact_at__date__lte=date_to)

    sort_order = (params.get("sort") or "newest").strip()
    if sort_order == "oldest":
        qs = qs.order_by("created_at", "id")
    else:
        qs = qs.order_by("-created_at", "-id")

    return qs
