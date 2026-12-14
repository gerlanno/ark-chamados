from datetime import datetime, timedelta
from statistics import median

from django.utils import timezone

from .filters import _parse_iso_date, status_q
from .models import Department, Ticket, TicketEvent, format_duration_seconds

# Faixas de tempo em aberto (chave, rótulo, segundos). Comparação estrita (>).
# O tempo é o mesmo da coluna "Tempo Aberto" da fila (Ticket.open_duration_seconds).
OPEN_AGE_OPTIONS: list[tuple[str, str, int | None]] = [
    ("", "Qualquer", None),
    ("45m", "> 45 min", 45 * 60),
    ("2h", "> 2 h", 2 * 3600),
    ("4h", "> 4 h", 4 * 3600),
    ("8h", "> 8 h", 8 * 3600),
    ("24h", "> 24 h", 24 * 3600),
    ("72h", "> 72 h", 72 * 3600),
]
_OPEN_AGE_SECONDS = {key: secs for key, _label, secs in OPEN_AGE_OPTIONS}

# Idade dos chamados ainda não encerrados (backlog), em faixas na ordem natural.
AGING_BUCKETS: list[tuple[str, int | None]] = [
    ("Até 45 min", 45 * 60),
    ("45 min a 2 h", 2 * 3600),
    ("2 h a 4 h", 4 * 3600),
    ("4 h a 8 h", 8 * 3600),
    ("8 h a 24 h", 24 * 3600),
    ("24 h a 72 h", 72 * 3600),
    ("Acima de 72 h", None),
]
# Faixas a partir das quais a idade do backlog é sinalizada como atenção/crítica.
AGING_WARN_FROM = 3  # "4 h a 8 h"
AGING_CRIT_FROM = 5  # "24 h a 72 h"

TOP_ROWS = 8


def _pct(part: int, whole: int) -> float:
    return round(part * 100 / whole, 1) if whole else 0.0


def _nice_max(value: int) -> int:
    """Topo "redondo" do eixo, divisível em 4 faixas inteiras (4, 8, 12, 20, 40, 80, 120, 200...)."""
    magnitude = 1
    while True:
        for factor in (1, 2, 3, 5):
            step = factor * magnitude
            if step * 4 >= value:
                return step * 4
        magnitude *= 10


def _timeline(tickets: list, now: datetime, date_from, date_to) -> dict:
    """Entradas (pela hora do contato) e encerramentos (pela hora de encerramento) no tempo.

    Granularidade pelo intervalo: por hora até 2 dias, por dia até 45 dias, por semana acima.
    """
    tz = timezone.get_current_timezone()
    local_now = timezone.localtime(now, tz)
    contacts = [timezone.localtime(t.contact_at, tz) for t in tickets if t.contact_at]
    if date_from:
        start = datetime.combine(date_from, datetime.min.time(), tzinfo=tz)
    elif contacts:
        start = min(contacts)
    else:
        start = local_now
    if date_to:
        end = min(datetime.combine(date_to, datetime.max.time(), tzinfo=tz), local_now)
    else:
        end = local_now
    if end < start:
        end = start

    span = end - start
    if span <= timedelta(days=2):
        step, unit = timedelta(hours=1), "hour"
        first = start.replace(minute=0, second=0, microsecond=0)
    elif span <= timedelta(days=45):
        step, unit = timedelta(days=1), "day"
        first = start.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        step, unit = timedelta(days=7), "week"
        day0 = start.replace(hour=0, minute=0, second=0, microsecond=0)
        first = day0 - timedelta(days=day0.weekday())

    buckets = []
    cursor = first
    while cursor <= end:
        buckets.append({"start": cursor, "opened": 0, "closed": 0})
        cursor = cursor + step

    def _index(dt):
        if dt is None:
            return None
        local = timezone.localtime(dt, tz)
        if local < first:
            return None
        idx = int((local - first) // step)
        return idx if idx < len(buckets) else None

    for t in tickets:
        i = _index(t.contact_at)
        if i is not None:
            buckets[i]["opened"] += 1
        if t.is_closed and t.closed_at:
            j = _index(t.closed_at)
            if j is not None:
                buckets[j]["closed"] += 1

    peak = max([max(b["opened"], b["closed"]) for b in buckets] or [0])
    axis_max = _nice_max(peak)
    for b in buckets:
        start_dt = b["start"]
        if unit == "hour":
            b["label"] = start_dt.strftime("%Hh")
            b["full_label"] = start_dt.strftime("%d/%m %Hh")
        elif unit == "day":
            b["label"] = start_dt.strftime("%d/%m")
            b["full_label"] = start_dt.strftime("%d/%m/%Y")
        else:
            b["label"] = start_dt.strftime("%d/%m")
            b["full_label"] = "Semana de " + start_dt.strftime("%d/%m/%Y")
        b["opened_pct"] = _pct(b["opened"], axis_max)
        b["closed_pct"] = _pct(b["closed"], axis_max)
    # Rótulos do eixo X: no máximo ~12 visíveis para não colidirem.
    every = max(1, -(-len(buckets) // 12))
    for i, b in enumerate(buckets):
        b["show_label"] = (i % every == 0) or (i == len(buckets) - 1)
    unit_label = {"hour": "por hora", "day": "por dia", "week": "por semana"}[unit]
    return {
        "buckets": buckets,
        "peak": peak,
        "axis_max": axis_max,
        # Linhas de grade de cima para baixo (valor e posição % a partir da base).
        "ticks": [{"value": axis_max * k // 4, "pct": k * 25} for k in (4, 3, 2, 1, 0)],
        "unit": unit,
        "unit_label": unit_label,
        "opened_total": sum(b["opened"] for b in buckets),
        "closed_total": sum(b["closed"] for b in buckets),
    }


def build_overview_analytics(
    *,
    department_ids: list[int] | None = None,
    statuses: list[str] | None = None,
    open_age: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict:
    """Calcula métricas analíticas de volume e SLA (abertura -> encerramento) por departamento."""
    qs = Ticket.objects.filter(is_deleted=False).select_related("solver_department", "assignee")

    selected_departments: list[Department] = []
    if department_ids:
        selected_departments = list(Department.objects.filter(pk__in=department_ids).order_by("name"))
        # Ids inexistentes não viram "sem filtro": o recorte fica vazio se nenhum existir.
        qs = qs.filter(solver_department_id__in=[d.id for d in selected_departments])
    single_department = selected_departments[0] if len(selected_departments) == 1 else None

    statuses = list(statuses or [])
    status_filter = status_q(statuses)
    if status_filter is not None:
        qs = qs.filter(status_filter)

    open_age = (open_age or "").strip()
    if open_age not in _OPEN_AGE_SECONDS:
        open_age = ""
    open_age_secs = _OPEN_AGE_SECONDS[open_age]

    parsed_from = _parse_iso_date(date_from)
    if parsed_from:
        qs = qs.filter(contact_at__date__gte=parsed_from)

    parsed_to = _parse_iso_date(date_to)
    if parsed_to:
        qs = qs.filter(contact_at__date__lte=parsed_to)

    tickets = list(qs)
    if open_age_secs is not None:
        tickets = [t for t in tickets if t.open_duration_seconds > open_age_secs]
    now = timezone.now()

    total = len(tickets)
    open_count = 0
    progress_count = 0
    done_count = 0
    canceled_count = 0

    closed_durations: list[int] = []
    still_open_durations: list[int] = []

    sla_buckets = {
        "up_to_4h": {"label": "Até 4 horas", "count": 0},
        "4h_to_24h": {"label": "De 4h a 24h", "count": 0},
        "24h_to_72h": {"label": "De 24h a 72h", "count": 0},
        "over_72h": {"label": "Acima de 72h", "count": 0},
    }

    dept_stats: dict[str, dict] = {}
    class_stats: dict[str, dict] = {}

    backlog_total = 0
    backlog_unassigned = 0
    backlog_high = 0
    zabbix_down = 0
    zabbix_normalized = 0
    aging_counts = [0] * len(AGING_BUCKETS)
    workload: dict[str, int] = {}

    for t in tickets:
        kind = t.status_badge_kind
        if not t.is_closed and kind != "canceled":
            backlog_total += 1
            if t.assignee_id is None:
                backlog_unassigned += 1
            else:
                workload[t.assignee.name] = workload.get(t.assignee.name, 0) + 1
            if t.priority == Ticket.Priority.HIGH:
                backlog_high += 1
            if t.source == Ticket.Source.ZABBIX:
                if t.monitoring_resolved_at:
                    zabbix_normalized += 1
                else:
                    zabbix_down += 1
            age = t.open_duration_seconds
            for idx, (_label, limit) in enumerate(AGING_BUCKETS):
                if limit is None or age <= limit:
                    aging_counts[idx] += 1
                    break
        if kind == "done":
            done_count += 1
        elif kind == "canceled":
            canceled_count += 1
        elif kind == "open":
            open_count += 1
        else:
            progress_count += 1

        if t.is_closed and t.closed_at:
            dur = max(0, int((t.closed_at - t.contact_at).total_seconds()))
            closed_durations.append(dur)
            if dur <= 4 * 3600:
                sla_buckets["up_to_4h"]["count"] += 1
            elif dur <= 24 * 3600:
                sla_buckets["4h_to_24h"]["count"] += 1
            elif dur <= 72 * 3600:
                sla_buckets["24h_to_72h"]["count"] += 1
            else:
                sla_buckets["over_72h"]["count"] += 1
        elif kind != "canceled":
            still_open_durations.append(max(0, int((now - t.contact_at).total_seconds())))

        d_name = t.solver_department.name
        d_entry = dept_stats.setdefault(
            d_name,
            {
                "name": d_name,
                "total": 0,
                "open": 0,
                "in_progress": 0,
                "done": 0,
                "canceled": 0,
                "closed_durations": [],
            },
        )
        d_entry["total"] += 1
        if kind == "canceled":
            d_entry["canceled"] += 1
        if kind == "done":
            d_entry["done"] += 1
        elif kind == "open":
            d_entry["open"] += 1
        elif kind == "progress":
            d_entry["in_progress"] += 1
        if t.is_closed and t.closed_at:
            d_entry["closed_durations"].append(max(0, int((t.closed_at - t.contact_at).total_seconds())))

        c_name = t.classification or "Não informada"
        c_entry = class_stats.setdefault(
            c_name,
            {"name": c_name, "total": 0, "done": 0, "closed_durations": []},
        )
        c_entry["total"] += 1
        if kind == "done":
            c_entry["done"] += 1
        if t.is_closed and t.closed_at:
            c_entry["closed_durations"].append(max(0, int((t.closed_at - t.contact_at).total_seconds())))

    closed_total = len(closed_durations)
    avg_sla = format_duration_seconds(sum(closed_durations) / closed_total) if closed_total else "—"
    med_sla = format_duration_seconds(median(closed_durations)) if closed_total else "—"
    min_sla = format_duration_seconds(min(closed_durations)) if closed_total else "—"
    max_sla = format_duration_seconds(max(closed_durations)) if closed_total else "—"

    avg_open_age = (
        format_duration_seconds(sum(still_open_durations) / len(still_open_durations))
        if still_open_durations
        else "—"
    )
    resolution_rate = round((done_count / total) * 100, 1) if total else 0.0

    bucket_rows = []
    for bucket in sla_buckets.values():
        pct = round((bucket["count"] / closed_total) * 100) if closed_total else 0
        bucket_rows.append({"label": bucket["label"], "count": bucket["count"], "pct": pct})

    department_rows = []
    dept_peak = max([e["total"] for e in dept_stats.values()] or [0])
    for entry in sorted(dept_stats.values(), key=lambda x: (-x["total"], x["name"])):
        durs = entry["closed_durations"]
        avg_dept_sla = format_duration_seconds(sum(durs) / len(durs)) if durs else "—"
        department_rows.append(
            {
                "name": entry["name"],
                "total": entry["total"],
                "open": entry["open"],
                "in_progress": entry["in_progress"],
                "done": entry["done"],
                "canceled": entry["canceled"],
                "avg_sla": avg_dept_sla,
                # Largura da barra empilhada (relativa ao maior departamento) e de cada parte.
                "bar_pct": _pct(entry["total"], dept_peak),
                "open_pct": _pct(entry["open"], entry["total"]),
                "in_progress_pct": _pct(entry["in_progress"], entry["total"]),
                "done_pct": _pct(entry["done"], entry["total"]),
                "canceled_pct": _pct(entry["canceled"], entry["total"]),
            }
        )

    classification_rows = []
    for entry in sorted(class_stats.values(), key=lambda x: (-x["total"], x["name"])):
        durs = entry["closed_durations"]
        avg_cls_sla = format_duration_seconds(sum(durs) / len(durs)) if durs else "—"
        classification_rows.append(
            {
                "name": entry["name"],
                "total": entry["total"],
                "done": entry["done"],
                "avg_sla": avg_cls_sla,
            }
        )

    aging_peak = max(aging_counts or [0])
    aging_rows = [
        {
            "label": label,
            "count": aging_counts[idx],
            "pct": _pct(aging_counts[idx], aging_peak),
            "share": _pct(aging_counts[idx], backlog_total),
            "level": "crit" if idx >= AGING_CRIT_FROM else ("warn" if idx >= AGING_WARN_FROM else "ok"),
        }
        for idx, (label, _limit) in enumerate(AGING_BUCKETS)
    ]
    aging_over_4h = sum(aging_counts[AGING_WARN_FROM:])

    workload_items = sorted(workload.items(), key=lambda kv: (-kv[1], kv[0]))
    workload_peak = max([backlog_unassigned] + [n for _name, n in workload_items] or [0])
    workload_rows = [
        {"name": name, "count": n, "pct": _pct(n, workload_peak), "unassigned": False}
        for name, n in workload_items[:TOP_ROWS]
    ]
    if len(workload_items) > TOP_ROWS:
        rest = sum(n for _name, n in workload_items[TOP_ROWS:])
        workload_rows.append(
            {"name": f"Outros ({len(workload_items) - TOP_ROWS})", "count": rest, "pct": _pct(rest, workload_peak), "unassigned": False}
        )
    if backlog_unassigned:
        workload_rows.insert(
            0,
            {"name": "Sem responsável", "count": backlog_unassigned, "pct": _pct(backlog_unassigned, workload_peak), "unassigned": True},
        )

    class_peak = max([r["total"] for r in classification_rows] or [0])
    top_classifications = [dict(r, pct=_pct(r["total"], class_peak)) for r in classification_rows[:TOP_ROWS]]
    if len(classification_rows) > TOP_ROWS:
        rest = sum(r["total"] for r in classification_rows[TOP_ROWS:])
        top_classifications.append(
            {"name": f"Outras ({len(classification_rows) - TOP_ROWS})", "total": rest, "pct": _pct(rest, class_peak), "done": None, "avg_sla": ""}
        )

    sla_peak = max([b["count"] for b in bucket_rows] or [0])
    for b in bucket_rows:
        b["bar_pct"] = _pct(b["count"], sla_peak)

    return {
        "selected_departments": selected_departments,
        "single_department": single_department,
        "statuses": statuses,
        "open_age": open_age,
        "date_from": date_from,
        "date_to": date_to,
        "date_from_display": parsed_from.strftime("%d/%m/%Y") if parsed_from else "",
        "date_to_display": parsed_to.strftime("%d/%m/%Y") if parsed_to else "",
        "total": total,
        "open_count": open_count,
        "progress_count": progress_count,
        "done_count": done_count,
        "canceled_count": canceled_count,
        "resolution_rate": resolution_rate,
        "closed_total": closed_total,
        "avg_sla": avg_sla,
        "med_sla": med_sla,
        "min_sla": min_sla,
        "max_sla": max_sla,
        "avg_open_age": avg_open_age,
        "bucket_rows": bucket_rows,
        "department_rows": department_rows,
        "classification_rows": classification_rows,
        # Painel de operação (backlog = chamados ainda não encerrados no recorte)
        "backlog_total": backlog_total,
        "backlog_unassigned": backlog_unassigned,
        "backlog_high": backlog_high,
        "zabbix_down": zabbix_down,
        "zabbix_normalized": zabbix_normalized,
        "aging_rows": aging_rows,
        "aging_over_4h": aging_over_4h,
        "aging_over_4h_share": _pct(aging_over_4h, backlog_total),
        "workload_rows": workload_rows,
        "top_classifications": top_classifications,
        "timeline": _timeline(tickets, now, parsed_from, parsed_to),
        "generated_at": now,
    }


def build_bulk_closed_report(
    *, department_ids: list[int] | None = None, date_from: str = "", date_to: str = ""
) -> dict:
    """Analítico dos chamados encerrados em lote (identificados pelo evento de encerramento).

    O período filtra a data de encerramento. "Queda" vai do contato à normalização informada pelo
    monitoramento; "até encerrar" vai do contato ao encerramento e inclui a espera pelo lote.
    """
    qs = Ticket.objects.filter(
        is_deleted=False,
        events__event_type=TicketEvent.EventType.CLOSED,
        events__metadata__in_batch=True,
    ).select_related("solver_department", "closure_classification", "closed_by")
    if department_ids:
        qs = qs.filter(solver_department_id__in=department_ids)
    parsed_from = _parse_iso_date(date_from)
    if parsed_from:
        qs = qs.filter(closed_at__date__gte=parsed_from)
    parsed_to = _parse_iso_date(date_to)
    if parsed_to:
        qs = qs.filter(closed_at__date__lte=parsed_to)

    rows = []
    outages: list[float] = []
    departments: dict[str, int] = {}
    classifications: dict[str, int] = {}
    for t in qs.order_by("-closed_at", "-id"):
        outage = max(0.0, (t.normalization_at - t.contact_at).total_seconds())
        outages.append(outage)
        closure = t.closure_classification.name if t.closure_classification else "Não informada"
        departments[t.solver_department.name] = departments.get(t.solver_department.name, 0) + 1
        classifications[closure] = classifications.get(closure, 0) + 1
        rows.append(
            {
                "ticket": t,
                "closure": closure,
                "outage": format_duration_seconds(outage),
                "to_close": format_duration_seconds((t.closed_at - t.contact_at).total_seconds()),
            }
        )

    def _ranked(counts: dict[str, int]) -> list[dict]:
        return [{"name": n, "count": c} for n, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    return {
        "rows": rows,
        "total": len(rows),
        "median_outage": format_duration_seconds(median(outages)) if outages else "—",
        "avg_outage": format_duration_seconds(sum(outages) / len(outages)) if outages else "—",
        "max_outage": format_duration_seconds(max(outages)) if outages else "—",
        "department_rows": _ranked(departments),
        "classification_rows": _ranked(classifications),
        "date_from": date_from,
        "date_to": date_to,
    }
