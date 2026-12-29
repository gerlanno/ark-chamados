import hmac
import json
import logging
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import User

from .analytics import OPEN_AGE_OPTIONS, build_bulk_closed_report, build_overview_analytics
from .export import EXPORT_COLUMNS, build_bulk_closed_csv_response, build_tickets_csv_response
from .filters import MULTI_VALUE_FILTER_KEYS, filter_tickets_queryset, get_kpi_counts, get_multi
from .forms import CloseTicketForm, EditTicketDetailsForm, NewTicketForm
from .models import (
    ClosureClassification,
    Department,
    OpeningClassification,
    Ticket,
    TicketAttachment,
    TicketEvent,
    TicketOpeningSetting,
)
from .services import (
    MAX_NOTE_FILES,
    SAFE_INLINE_IMAGE_TYPES,
    TicketRuleError,
    add_ticket_note,
    assign_ticket_to_user,
    bulk_close_zabbix_tickets,
    change_ticket_status,
    close_ticket,
    create_ticket,
    get_allowed_opening_classifications,
    get_allowed_statuses_for_department,
    TICKET_OPENING_BLOCKED_MESSAGE,
    is_ticket_opening_blocked,
    set_ticket_opening_blocked,
    soft_delete_ticket,
    transfer_ticket_department,
    unassign_ticket,
    update_bdesk_ticket,
    update_ticket_details,
    zabbix_normalized_open_tickets,
)
from .zabbix import RESULT_CREATED, ZabbixPayloadError, handle_zabbix_event

logger = logging.getLogger(__name__)

PAGE_SIZE = 25


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


def _get_active_ticket_or_404(ticket_id: int) -> Ticket:
    return get_object_or_404(Ticket, pk=ticket_id, is_deleted=False)


def _build_filter_state(params) -> dict[str, str | list[str]]:
    """Estado dos filtros da fila: listas nas chaves multivalor ([] = sem filtro), str nas demais."""
    sort_val = (params.get("sort") or "newest").strip()
    if sort_val not in ("newest", "oldest"):
        sort_val = "newest"
    state: dict[str, str | list[str]] = {"q": (params.get("q") or "").strip()}
    for key in MULTI_VALUE_FILTER_KEYS:
        state[key] = get_multi(params, key)
    state.update(
        {
            "bdesk": (params.get("bdesk") or "ALL").strip() or "ALL",
            "date_from": (params.get("date_from") or "").strip(),
            "date_to": (params.get("date_to") or "").strip(),
            "sort": sort_val,
        }
    )
    return state


def _build_list_context(request, params=None) -> dict:
    source = params if params is not None else request.GET
    filter_state = _build_filter_state(source)
    qs = filter_tickets_queryset(filter_state, request.user)
    paginator = Paginator(qs, PAGE_SIZE)
    page_number = source.get("page") or 1
    page_obj = paginator.get_page(page_number)

    query_params = {
        k: v
        for k, v in filter_state.items()
        if v and not (v == "ALL" or (k == "sort" and v == "newest"))
    }
    return {
        "page_obj": page_obj,
        "tickets_total_filtered": paginator.count,
        "filter_state": filter_state,
        "filter_querystring": urlencode(query_params, doseq=True),
        "kpis": get_kpi_counts(),
    }


def _status_options() -> list[str]:
    """Status universais seguidos dos status já usados em chamados ativos, sem repetição."""
    used_statuses = list(
        Ticket.objects.filter(is_deleted=False)
        .values_list("status", flat=True)
        .distinct()
        .order_by("status")
    )
    status_options: list[str] = []
    seen_st: set[str] = set()
    for s in [*Ticket.UNIVERSAL_STATUSES, *used_statuses]:
        if s and s not in seen_st:
            seen_st.add(s)
            status_options.append(s)
    return status_options


def _status_choices(status_options: list[str]) -> list[tuple[str, str]]:
    """Lista (valor, rótulo) de status do componente de seleção múltipla, com os grupos no topo."""
    return [
        ("__GROUP_OPEN__", "Em Aberto (todos)"),
        ("__GROUP_PROGRESS__", "Em Andamento (todos)"),
        ("__GROUP_DONE__", "Concluídos / Encerrados"),
        *[(s, s) for s in status_options],
    ]


def _department_choices(departments) -> list[tuple[str, str]]:
    """Lista (id em texto, nome) dos departamentos para o componente de seleção múltipla."""
    return [(str(d.id), d.name) for d in departments]


def _build_filter_options() -> dict:
    departments = Department.objects.filter(is_active=True)
    assignee_users = (
        User.objects.filter(assigned_tickets__is_deleted=False).distinct().order_by("name")
    )
    bdesk_codes = list(
        Ticket.objects.filter(is_deleted=False)
        .exclude(bdesk_ticket="")
        .values_list("bdesk_ticket", flat=True)
        .distinct()
        .order_by("bdesk_ticket")
    )

    status_options = _status_options()

    opening_names = list(
        OpeningClassification.objects.filter(is_active=True)
        .values_list("name", flat=True)
        .distinct()
        .order_by("name")
    )
    used_classifications = list(
        Ticket.objects.filter(is_deleted=False)
        .values_list("classification", flat=True)
        .distinct()
        .order_by("classification")
    )
    classification_options = sorted({*opening_names, *used_classifications} - {""})

    # Listas (valor, rótulo) do componente de seleção múltipla (multi_select_filter.html).
    # Valores sempre em texto, para casar com as listas de filter_state.
    assignee_choices = [
        ("__ME__", "Atribuídos a mim"),
        ("__UNASSIGNED__", "Não atribuídos"),
        *[(str(u.id), u.name) for u in assignee_users],
    ]

    return {
        "status_choices": _status_choices(status_options),
        "priority_choices": [(str(v), label) for v, label in Ticket.Priority.choices],
        "department_choices": _department_choices(departments),
        "classification_choices": [(c, c) for c in classification_options],
        "assignee_choices": assignee_choices,
        "departments": departments,
        "assignee_users": assignee_users,
        "bdesk_codes": bdesk_codes,
        "classification_options": classification_options,
        "priorities": Ticket.Priority.choices,
        "status_options": status_options,
    }


def _build_detail_context(
    ticket: Ticket,
    user: User,
    *,
    active_tab: str = "notes",
    bdesk_feedback: str = "",
    details_feedback: str = "",
    details_error: str = "",
    edit_details_open: bool = False,
    note_error: str = "",
    transfer_error: str = "",
    close_error: str = "",
    action_error: str = "",
    just_created: bool = False,
) -> dict:
    ticket = Ticket.objects.select_related(
        "solver_department",
        "assignee",
        "created_by",
        "closed_by",
        "closure_classification",
    ).get(pk=ticket.pk, is_deleted=False)

    all_events = list(
        ticket.events.select_related("actor")
        .prefetch_related("attachments")
        .order_by("-created_at", "-id")
    )
    note_events = [ev for ev in all_events if ev.event_type == TicketEvent.EventType.NOTE]

    is_assigned_to_me = ticket.assignee_id == user.id
    can_edit_work = (not ticket.is_closed) and is_assigned_to_me
    # Dados do chamado e Bdesk: responsável atribuído ou Admin (mesma regra do serviço).
    can_edit_data = (not ticket.is_closed) and (is_assigned_to_me or user.is_admin)
    can_transfer_or_close = (
        (not ticket.is_closed)
        and (ticket.assignee_id is not None)
        and (is_assigned_to_me or user.is_admin)
    )

    transfer_departments = Department.objects.filter(is_active=True).exclude(
        pk=ticket.solver_department_id
    )
    closure_classifications = ClosureClassification.objects.filter(
        is_active=True,
        department_id=ticket.solver_department_id,
    )
    allowed_statuses = get_allowed_statuses_for_department(ticket.solver_department)
    if ticket.status and ticket.status not in allowed_statuses:
        allowed_statuses = [ticket.status, *allowed_statuses]

    opening_classifications = get_allowed_opening_classifications(ticket.solver_department)
    if ticket.classification and ticket.classification not in opening_classifications:
        opening_classifications = [ticket.classification, *opening_classifications]

    related_bdesk_count = 0
    if ticket.bdesk_ticket:
        related_bdesk_count = (
            Ticket.objects.filter(is_deleted=False, bdesk_ticket=ticket.bdesk_ticket)
            .exclude(pk=ticket.pk)
            .count()
        )

    return {
        "ticket": ticket,
        "all_events": all_events,
        "note_events": note_events,
        "notes_count": len(note_events),
        "logs_count": len(all_events),
        "active_tab": active_tab if active_tab in ("notes", "logs") else "notes",
        "is_assigned_to_me": is_assigned_to_me,
        "can_edit_work": can_edit_work,
        "can_transfer_or_close": can_transfer_or_close,
        "can_edit_bdesk": can_edit_data,
        "can_edit_details": can_edit_data,
        "can_delete": user.is_admin,
        "transfer_departments": transfer_departments,
        "closure_classifications": closure_classifications,
        "allowed_statuses": allowed_statuses,
        "opening_classifications": opening_classifications,
        "max_note_files": MAX_NOTE_FILES,
        "related_bdesk_count": related_bdesk_count,
        "bdesk_feedback": bdesk_feedback,
        "details_feedback": details_feedback,
        "details_error": details_error,
        "edit_details_open": edit_details_open,
        "note_error": note_error,
        "transfer_error": transfer_error,
        "close_error": close_error,
        "action_error": action_error,
        "just_created": just_created,
    }


def _render_detail_response(
    request,
    ticket: Ticket,
    *,
    trigger_refresh: bool = True,
    extra_triggers: dict | None = None,
    **detail_kwargs,
) -> HttpResponse:
    detail_ctx = _build_detail_context(ticket, request.user, **detail_kwargs)
    html = render_to_string("tickets/partials/ticket_detail_modal.html", detail_ctx, request=request)
    response = _no_store(HttpResponse(html))

    # arkTicketsChanged vem primeiro: o htmx dispara os eventos na ordem do JSON, no elemento
    # que fez a requisição. Se closeNewTicketModal rodasse antes, o formulário de abertura
    # sairia do DOM e arkTicketsChanged não chegaria ao body (fila e KPIs não atualizavam).
    triggers: dict = {}
    if trigger_refresh:
        triggers["arkTicketsChanged"] = True
    triggers.update(extra_triggers or {})
    if triggers:
        response["HX-Trigger-After-Settle"] = json.dumps(triggers)

    return response


@require_GET
@login_required
def dashboard_view(request):
    ctx = _build_list_context(request)
    ctx.update(_build_filter_options())
    ctx["active_nav"] = "queue"
    return _no_store(render(request, "tickets/dashboard.html", ctx))


@require_GET
@login_required
def ticket_list_view(request):
    ctx = _build_list_context(request)
    html_parts = [render_to_string("tickets/partials/ticket_table.html", ctx, request=request)]

    if request.GET.get("include_kpis") == "1":
        html_parts.append(
            render_to_string("tickets/partials/kpis.html", {**ctx, "oob": True}, request=request)
        )
        options_ctx = _build_filter_options()
        options_ctx["filter_state"] = ctx["filter_state"]
        options_ctx["oob"] = True
        html_parts.append(
            render_to_string(
                "tickets/partials/dynamic_filter_selects.html",
                options_ctx,
                request=request,
            )
        )

    return _no_store(HttpResponse("\n".join(html_parts)))


@require_GET
@login_required
def opening_classifications_partial(request):
    """Retorna as opções HTML de classificação de abertura conforme o departamento selecionado."""
    dept_id = (request.GET.get("solver_department") or request.GET.get("department_id") or "").strip()
    selected = (request.GET.get("selected") or "").strip()
    options: list[str] = []
    if dept_id.isdigit():
        dept = Department.objects.filter(pk=int(dept_id), is_active=True).first()
        if dept:
            options = get_allowed_opening_classifications(dept)
    return _no_store(
        render(
            request,
            "tickets/partials/opening_classifications_options.html",
            {"options": options, "selected": selected, "has_department": bool(dept_id.isdigit() and options)},
        )
    )


def _opening_blocked_modal(request):
    """Aviso no lugar do formulário de novo chamado enquanto a abertura está bloqueada."""
    response = render(request, "tickets/partials/new_ticket_blocked_modal.html", {"message": TICKET_OPENING_BLOCKED_MESSAGE})
    response["HX-Retarget"] = "#newTicketModalContainer"
    response["HX-Reswap"] = "innerHTML"
    return _no_store(response)


@require_GET
@login_required
def new_ticket_modal_view(request):
    if is_ticket_opening_blocked():
        return _opening_blocked_modal(request)
    form = NewTicketForm()
    now_local = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
    return _no_store(
        render(
            request,
            "tickets/partials/new_ticket_modal.html",
            {
                "form": form,
                "departments": Department.objects.filter(is_active=True),
                "opening_options": [],
                "priorities": Ticket.Priority.choices,
                "contact_at_default": now_local,
                "contact_at_max": now_local,
            },
        )
    )


@require_POST
@login_required
def ticket_create_view(request):
    if is_ticket_opening_blocked():
        return _opening_blocked_modal(request)
    form = NewTicketForm(request.POST)
    if not form.is_valid():
        dept_id = (request.POST.get("solver_department") or "").strip()
        opening_options: list[str] = []
        if dept_id.isdigit():
            dept = Department.objects.filter(pk=int(dept_id), is_active=True).first()
            if dept:
                opening_options = get_allowed_opening_classifications(dept)
        response = render(
            request,
            "tickets/partials/new_ticket_modal.html",
            {
                "form": form,
                "departments": Department.objects.filter(is_active=True),
                "opening_options": opening_options,
                "priorities": Ticket.Priority.choices,
                "form_data": request.POST,
                "contact_at_default": request.POST.get("contact_at", ""),
                "contact_at_max": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
            },
        )
        response["HX-Retarget"] = "#newTicketModalContainer"
        response["HX-Reswap"] = "innerHTML"
        return _no_store(response)

    cleaned = form.cleaned_data
    try:
        ticket = create_ticket(
            actor=request.user,
            client_code=cleaned["client_code"],
            designator=cleaned["designator"],
            bdesk_ticket=cleaned["bdesk_ticket"],
            contact_email=cleaned["contact_email"],
            contact_info=cleaned["contact_info"],
            solver_department=cleaned["solver_department"],
            classification=cleaned["classification"],
            priority=cleaned["priority"],
            subject=cleaned["subject"],
            description=cleaned["description"],
            contact_at=cleaned["contact_at"],
        )
    except TicketRuleError:
        # Bloqueio ligado entre abrir o formulário e enviar: nada é criado.
        return _opening_blocked_modal(request)

    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=True,
        extra_triggers={"closeNewTicketModal": True},
        active_tab="notes",
        just_created=True,
    )


@require_GET
@login_required
def ticket_detail_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.GET.get("tab", "notes")
    ctx = _build_detail_context(ticket, request.user, active_tab=active_tab)
    return _no_store(render(request, "tickets/partials/ticket_detail_modal.html", ctx))


@require_POST
@login_required
def ticket_assign_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    try:
        ticket = assign_ticket_to_user(ticket=ticket, actor=request.user)
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            action_error=str(exc),
        )
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=True,
        active_tab=active_tab,
    )


@require_POST
@login_required
def ticket_unassign_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    try:
        ticket = unassign_ticket(ticket=ticket, actor=request.user)
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            action_error=str(exc),
        )
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=True,
        active_tab=active_tab,
    )


@require_POST
@login_required
def ticket_status_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    new_status = (request.POST.get("status") or "").strip()
    try:
        ticket = change_ticket_status(ticket=ticket, actor=request.user, new_status=new_status)
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            action_error=str(exc),
        )
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=True,
        active_tab=active_tab,
    )


@require_POST
@login_required
def ticket_bdesk_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    bdesk_val = request.POST.get("bdesk_ticket", "")
    try:
        ticket, changed = update_bdesk_ticket(ticket=ticket, actor=request.user, bdesk_ticket=bdesk_val)
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            action_error=str(exc),
        )
    feedback = "Ticket Bdesk salvo com sucesso." if changed else ""
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=changed,
        active_tab=active_tab,
        bdesk_feedback=feedback,
    )


@require_POST
@login_required
def ticket_edit_details_view(request, ticket_id: int):
    """Edita Código Cliente, Designador, E-mail, Contato e Classificação de um chamado aberto."""
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    form = EditTicketDetailsForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Dados inválidos."
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            edit_details_open=True,
            details_error=first_err,
        )

    cleaned = form.cleaned_data
    try:
        ticket, changed = update_ticket_details(
            ticket=ticket,
            actor=request.user,
            client_code=cleaned["client_code"],
            designator=cleaned["designator"],
            contact_email=cleaned["contact_email"],
            contact_info=cleaned["contact_info"],
            classification=cleaned["classification"],
            contact_at=cleaned.get("contact_at"),
        )
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            edit_details_open=True,
            details_error=str(exc),
        )

    feedback = "Dados do chamado atualizados com sucesso." if changed else "Nenhuma alteração detectada."
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=changed,
        active_tab=active_tab,
        details_feedback=feedback,
    )


@require_POST
@login_required
def ticket_note_create_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    text = request.POST.get("note_text", "")
    files = request.FILES.getlist("images")
    try:
        add_ticket_note(
            ticket=ticket,
            actor=request.user,
            text=text,
            uploaded_files=files,
        )
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab="notes",
            note_error=str(exc),
        )
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=False,
        active_tab="notes",
    )


@require_POST
@login_required
def ticket_transfer_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    target_dept_id = (request.POST.get("target_department") or "").strip()
    if not target_dept_id.isdigit():
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            transfer_error="Selecione um departamento de destino.",
        )

    target_dept = get_object_or_404(Department, pk=int(target_dept_id))
    try:
        ticket = transfer_ticket_department(
            ticket=ticket,
            actor=request.user,
            target_department=target_dept,
        )
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            transfer_error=str(exc),
        )
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=True,
        active_tab=active_tab,
    )


@require_POST
@login_required
def ticket_close_view(request, ticket_id: int):
    ticket = _get_active_ticket_or_404(ticket_id)
    active_tab = request.POST.get("active_tab", "notes")
    form = CloseTicketForm(request.POST, department=ticket.solver_department)
    if not form.is_valid():
        if "normalization_at" in form.errors:
            err_msg = "Informe a Data de normalização válida antes de encerrar o chamado."
        elif "closure_classification" in form.errors:
            err_msg = "Selecione uma Classificação de encerramento válida para o departamento atual."
        else:
            err_msg = "Preencha corretamente os dados de encerramento."
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            close_error=err_msg,
        )

    try:
        ticket = close_ticket(
            ticket=ticket,
            actor=request.user,
            normalization_at=form.cleaned_data["normalization_at"],
            closure_classification=form.cleaned_data["closure_classification"],
        )
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            active_tab=active_tab,
            close_error=str(exc),
        )
    return _render_detail_response(
        request,
        ticket,
        trigger_refresh=True,
        active_tab=active_tab,
    )


@require_POST
@login_required
def ticket_delete_view(request, ticket_id: int):
    """Exclui logicamente um chamado — permitido exclusivamente para Administrador."""
    if not request.user.is_admin:
        raise PermissionDenied("Apenas administradores podem excluir chamados.")

    ticket = _get_active_ticket_or_404(ticket_id)
    try:
        soft_delete_ticket(ticket=ticket, actor=request.user)
    except TicketRuleError as exc:
        return _render_detail_response(
            request,
            ticket,
            trigger_refresh=False,
            action_error=str(exc),
        )

    response = _no_store(HttpResponse(""))
    response["HX-Trigger-After-Settle"] = json.dumps(
        {"closeDetailModal": True, "arkTicketsChanged": True}
    )
    return response


@require_GET
@login_required
def attachment_serve_view(request, attachment_id: int):
    """Serve anexos apenas para colaboradores autenticados (inline só para imagens seguras)."""
    attachment = get_object_or_404(
        TicketAttachment.objects.select_related("event__ticket"),
        pk=attachment_id,
        event__ticket__is_deleted=False,
    )
    try:
        file_handle = attachment.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404("Arquivo de anexo não encontrado.") from exc

    ct = (attachment.content_type or "application/octet-stream").lower()
    disposition = "inline" if ct in SAFE_INLINE_IMAGE_TYPES else "attachment"
    response = FileResponse(file_handle, content_type=ct)
    safe_name = Path(attachment.original_name or "anexo").name.replace('"', "")
    response["Content-Disposition"] = f'{disposition}; filename="{safe_name}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _period_presets(date_from: str, date_to: str) -> list[dict]:
    """Atalhos de período da Visão Geral (filtram pela data do contato)."""
    today = timezone.localdate()
    presets = [
        ("Hoje", today, today),
        ("7 dias", today - timedelta(days=6), today),
        ("30 dias", today - timedelta(days=29), today),
    ]
    items = [
        {
            "label": label,
            "date_from": start.isoformat(),
            "date_to": end.isoformat(),
            "active": date_from == start.isoformat() and date_to == end.isoformat(),
        }
        for label, start, end in presets
    ]
    items.append({"label": "Tudo", "date_from": "", "date_to": "", "active": not date_from and not date_to})
    return items


@require_GET
@login_required
def overview_view(request):
    """Visão Geral (painel de operação e SLA) — exclusiva para Gestor e Administrador.

    Página própria com filtros na URL. Requisições HTMX (filtros e atualização automática)
    recebem só o conteúdo do painel.
    """
    if not request.user.can_view_overview:
        raise PermissionDenied("Apenas gestores e administradores podem acessar a Visão Geral.")

    # Departamento e status aceitam vários valores; ids não numéricos são ignorados.
    dept_values = [v for v in get_multi(request.GET, "department") if v.isdigit()]
    statuses = get_multi(request.GET, "status")
    open_age = (request.GET.get("open_age") or "").strip()
    date_from = (request.GET.get("date_from") or "").strip()
    date_to = (request.GET.get("date_to") or "").strip()

    analytics = build_overview_analytics(
        department_ids=[int(v) for v in dept_values],
        statuses=statuses,
        open_age=open_age,
        date_from=date_from,
        date_to=date_to,
    )
    ctx = {
        "analytics": analytics,
        "department_choices": _department_choices(Department.objects.filter(is_active=True)),
        "status_choices": _status_choices(_status_options()),
        "selected_dept_ids": dept_values,
        "open_age_options": OPEN_AGE_OPTIONS,
        "period_presets": _period_presets(date_from, date_to),
        "active_nav": "overview",
    }
    template = "tickets/partials/overview_content.html" if request.headers.get("HX-Request") else "tickets/overview.html"
    return _no_store(render(request, template, ctx))


def _bulk_closed_report(params) -> tuple[dict, list[str]]:
    dept_values = [v for v in get_multi(params, "department") if v.isdigit()]
    report = build_bulk_closed_report(
        department_ids=[int(v) for v in dept_values],
        date_from=(params.get("date_from") or "").strip(),
        date_to=(params.get("date_to") or "").strip(),
    )
    return report, dept_values


@require_GET
@login_required
def bulk_closed_view(request):
    """Analítico dos chamados encerrados em lote (mesmo acesso da Visão Geral)."""
    if not request.user.can_view_overview:
        raise PermissionDenied("Apenas gestores e administradores podem ver os encerrados em lote.")
    report, dept_values = _bulk_closed_report(request.GET)
    ctx = {
        "report": report,
        "department_choices": _department_choices(Department.objects.filter(is_active=True)),
        "selected_dept_ids": dept_values,
        "period_presets": _period_presets(report["date_from"], report["date_to"]),
        "query_string": request.GET.urlencode(),
        "active_nav": "bulk_closed",
    }
    partial = "tickets/partials/bulk_closed_content.html"
    template = partial if request.headers.get("HX-Request") else "tickets/bulk_closed.html"
    return _no_store(render(request, template, ctx))


@require_GET
@login_required
def bulk_closed_csv_view(request):
    if not request.user.is_admin:
        raise PermissionDenied("Apenas administradores podem exportar chamados.")
    report, _ = _bulk_closed_report(request.GET)
    return build_bulk_closed_csv_response(report["rows"])


@login_required
def ticket_opening_view(request):
    """Menu do Admin: bloqueia ou libera a abertura de chamados (ARK só para consulta)."""
    if not request.user.is_admin:
        raise PermissionDenied("Apenas administradores podem alterar o bloqueio de abertura.")
    if request.method == "POST":
        set_ticket_opening_blocked(actor=request.user, blocked=request.POST.get("action") == "block")
        response = _no_store(render(request, "tickets/partials/ticket_opening_modal.html", _opening_context()))
        # Recarrega a página: botão "Novo chamado" e aviso mudam em todas as telas.
        response["HX-Refresh"] = "true"
        return response
    return _no_store(render(request, "tickets/partials/ticket_opening_modal.html", _opening_context()))


def _opening_context() -> dict:
    return {"setting": TicketOpeningSetting.objects.filter(pk=1).select_related("changed_by").first()}


DEFAULT_BULK_CLOSURE = "NORMALIZADO SEM INTERVENCAO"


def _bulk_close_context(user: User, **extra) -> dict:
    tickets = list(zabbix_normalized_open_tickets())
    departments = []
    for dept in sorted({t.solver_department for t in tickets}, key=lambda d: d.name):
        options = list(ClosureClassification.objects.filter(department=dept, is_active=True))
        default_id = next((c.id for c in options if c.name.upper() == DEFAULT_BULK_CLOSURE), None)
        departments.append({"department": dept, "options": options, "default_id": default_id})
    return {"tickets": tickets, "departments": departments, "current_user_id": user.id, **extra}


@login_required
def zabbix_bulk_close_view(request):
    """Modal de encerramento em lote dos chamados normalizados do Zabbix (somente Admin)."""
    if not request.user.is_admin:
        raise PermissionDenied("Apenas administradores podem encerrar chamados em lote.")
    template = "tickets/partials/zabbix_bulk_close_modal.html"
    if request.method != "POST":
        return _no_store(render(request, template, _bulk_close_context(request.user)))

    ticket_ids = [int(v) for v in request.POST.getlist("ticket_id") if v.isdigit()]
    chosen = {
        int(key.removeprefix("closure_")): int(value)
        for key, value in request.POST.items()
        if key.startswith("closure_") and key.removeprefix("closure_").isdigit() and value.isdigit()
    }
    by_id = ClosureClassification.objects.in_bulk(chosen.values())
    closed, skipped = bulk_close_zabbix_tickets(
        actor=request.user,
        ticket_ids=ticket_ids,
        classifications={dept_id: by_id.get(cid) for dept_id, cid in chosen.items()},
    )
    ctx = _bulk_close_context(request.user, closed=closed, skipped=skipped, submitted=True)
    response = _no_store(render(request, template, ctx))
    if closed:
        response["HX-Trigger-After-Settle"] = json.dumps({"arkTicketsChanged": True})
    return response


@require_GET
@login_required
def export_csv_modal_view(request):
    if not request.user.is_admin:
        raise PermissionDenied("Apenas administradores podem exportar chamados.")
    filter_state = _build_filter_state(request.GET)
    filtered_count = filter_tickets_queryset(filter_state, request.user).count()
    return _no_store(
        render(
            request,
            "tickets/partials/export_csv_modal.html",
            {
                "export_columns": EXPORT_COLUMNS,
                "filter_state": filter_state,
                "filtered_count": filtered_count,
            },
        )
    )


@require_GET
@login_required
def export_csv_view(request):
    if not request.user.is_admin:
        raise PermissionDenied("Apenas administradores podem exportar chamados.")
    filter_state = _build_filter_state(request.GET)
    qs = filter_tickets_queryset(filter_state, request.user)
    selected_keys = request.GET.getlist("columns")
    delimiter = request.GET.get("delimiter", ";")
    return build_tickets_csv_response(qs, selected_keys=selected_keys, delimiter=delimiter)


def _log_safe(value) -> str:
    """Troca caracteres não imprimíveis (CR, LF, ESC...) por espaço, evitando injeção de linhas no log."""
    return "".join(ch if ch.isprintable() else " " for ch in str(value))


@csrf_exempt
@require_POST
def zabbix_webhook_view(request):
    """Recebe eventos da mídia webhook do Zabbix (autenticação por token Bearer)."""
    token = settings.ARK_ZABBIX_TOKEN
    if not token:
        return JsonResponse({"error": "integração Zabbix desativada"}, status=503)

    provided = request.headers.get("Authorization", "")
    if not hmac.compare_digest(provided.encode(), f"Bearer {token}".encode()):
        logger.warning("Webhook Zabbix: token ausente ou inválido.")
        return JsonResponse({"error": "não autorizado"}, status=401)

    try:
        payload = json.loads(request.body)
    except ValueError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "O corpo deve ser um objeto JSON."}, status=400)

    try:
        outcome = handle_zabbix_event(payload)
    except ZabbixPayloadError as exc:
        logger.info("Webhook Zabbix: payload inválido (%s).", exc)
        return JsonResponse({"error": str(exc)}, status=400)
    except (Department.DoesNotExist, User.DoesNotExist):
        logger.exception("Webhook Zabbix: departamento SUPORTE GRC ou usuário Zabbix ausente.")
        return JsonResponse({"error": "configuração da integração ausente"}, status=500)

    ticket = outcome.ticket
    logger.info(
        "Webhook Zabbix: event_id=%s result=%s protocol=%s",
        _log_safe(payload.get("event_id", ""))[:64],
        outcome.result,
        ticket.protocol if ticket else "-",
    )
    body = {
        "result": outcome.result,
        "protocol": ticket.protocol if ticket else None,
        "ticket_id": ticket.pk if ticket else None,
    }
    if outcome.reason:
        body["reason"] = outcome.reason
    return JsonResponse(body, status=201 if outcome.result == RESULT_CREATED else 200)
