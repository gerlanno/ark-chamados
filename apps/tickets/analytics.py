from statistics import median

from django.utils import timezone

from .filters import _parse_iso_date
from .models import Department, Ticket, format_duration_seconds


def build_overview_analytics(
    *,
    department_id: int | None = None,
    date_from: str = "",
    date_to: str = "",
) -> dict:
    """Calcula métricas analíticas de volume e SLA (abertura -> encerramento) por departamento."""
    qs = Ticket.objects.filter(is_deleted=False).select_related("solver_department", "assignee")

    selected_department = None
    if department_id:
        selected_department = Department.objects.filter(pk=department_id).first()
        if selected_department:
            qs = qs.filter(solver_department=selected_department)

    parsed_from = _parse_iso_date(date_from)
    if parsed_from:
        qs = qs.filter(contact_at__date__gte=parsed_from)

    parsed_to = _parse_iso_date(date_to)
    if parsed_to:
        qs = qs.filter(contact_at__date__lte=parsed_to)

    tickets = list(qs)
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

    for t in tickets:
        kind = t.status_badge_kind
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
                "closed_durations": [],
            },
        )
        d_entry["total"] += 1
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
                "avg_sla": avg_dept_sla,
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

    return {
        "selected_department": selected_department,
        "date_from": date_from,
        "date_to": date_to,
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
    }
