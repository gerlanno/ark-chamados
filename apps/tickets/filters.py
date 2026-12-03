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

# Chaves da fila que aceitam vários valores (?status=A&status=B). Dentro da chave os valores
# são combinados com OU; entre chaves diferentes, com E.
MULTI_VALUE_FILTER_KEYS = ("status", "priority", "solver_department", "classification", "assignee")

STATUS_GROUP_FILTERS = {
    "__GROUP_OPEN__": OPEN_STATUS_FILTER,
    "__GROUP_PROGRESS__": IN_PROGRESS_STATUS_FILTER,
    "__GROUP_DONE__": DONE_STATUS_FILTER,
}


def get_multi(params, key: str) -> list[str]:
    """Lê os valores de uma chave multivalor.

    Aceita QueryDict (usa getlist) ou dict comum (valor lista/tupla ou str). Descarta vazios
    e "ALL" e remove duplicatas mantendo a ordem. Lista vazia significa "sem filtro".
    """
    if hasattr(params, "getlist"):
        raw_values = params.getlist(key)
    else:
        raw = params.get(key)
        if raw is None:
            raw_values = []
        elif isinstance(raw, (list, tuple)):
            raw_values = list(raw)
        else:
            raw_values = [raw]

    values: list[str] = []
    for raw in raw_values:
        val = str(raw or "").strip()
        if val and val != "ALL" and val not in values:
            values.append(val)
    return values


def status_q(values: list[str]) -> Q | None:
    """OU entre os grupos de status e os status específicos; None quando não há valores."""
    if not values:
        return None
    combined = Q()
    for val in values:
        combined |= STATUS_GROUP_FILTERS.get(val, Q(status=val))
    return combined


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

    status_filter = status_q(get_multi(params, "status"))
    if status_filter is not None:
        qs = qs.filter(status_filter)

    priorities = get_multi(params, "priority")
    if priorities:
        qs = qs.filter(priority__in=priorities)

    solver_depts = get_multi(params, "solver_department")
    if solver_depts:
        dept_ids = [int(v) for v in solver_depts if v.isdigit()]
        dept_names = [v for v in solver_depts if not v.isdigit()]
        dept_q = Q()
        if dept_ids:
            dept_q |= Q(solver_department_id__in=dept_ids)
        if dept_names:
            dept_q |= Q(solver_department__name__in=dept_names)
        qs = qs.filter(dept_q)

    classifications = get_multi(params, "classification")
    if classifications:
        qs = qs.filter(classification__in=classifications)

    assignees = get_multi(params, "assignee")
    if assignees:
        assignee_q = Q()
        assignee_ids = []
        assignee_names = []
        for val in assignees:
            if val == "__ME__":
                assignee_q |= Q(assignee_id=user.id)
            elif val == "__UNASSIGNED__":
                assignee_q |= Q(assignee__isnull=True)
            elif val.isdigit():
                assignee_ids.append(int(val))
            else:
                assignee_names.append(val)
        if assignee_ids:
            assignee_q |= Q(assignee_id__in=assignee_ids)
        if assignee_names:
            assignee_q |= Q(assignee__name__in=assignee_names)
        qs = qs.filter(assignee_q)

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
