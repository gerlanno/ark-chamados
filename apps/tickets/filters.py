from django.db.models import Count, Q, QuerySet

from apps.accounts.models import User

from .models import Ticket


def get_kpi_counts() -> dict[str, int]:
    """Retorna os totais globais dos cards KPI em uma única consulta agregada."""
    return Ticket.objects.aggregate(
        total=Count("id"),
        open=Count("id", filter=Q(status=Ticket.Status.OPEN)),
        in_progress=Count("id", filter=Q(status=Ticket.Status.IN_PROGRESS)),
        done=Count("id", filter=Q(status=Ticket.Status.DONE)),
    )


def filter_tickets_queryset(params, user: User) -> QuerySet[Ticket]:
    """Aplica todos os filtros da fila de chamados mantendo otimização de joins."""
    qs = Ticket.objects.select_related(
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
    if status and status != "ALL":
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

    return qs
