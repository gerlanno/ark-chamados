"""Regras da integração Zabbix → ARK.

O Zabbix envia o mesmo payload (parâmetros da mídia webhook) no alerta de problema e na
recuperação; ``event_value`` distingue os dois. O problema abre um chamado no SUPORTE GRC e a
recuperação do mesmo evento só acrescenta uma nota de sistema — nunca encerra o chamado.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User

from .models import Department, Ticket, TicketEvent
from .services import add_system_note, create_ticket, is_ticket_opening_blocked

ZABBIX_USER_EMAIL = "zabbix@ark.local"
ZABBIX_DEPARTMENT_NAME = "SUPORTE GRC"
ZABBIX_CLASSIFICATION = "INDISPONIBILIDADE"
PLACEHOLDER = "A IDENTIFICAR"
SUBJECT_MAX_LENGTH = Ticket._meta.get_field("subject").max_length
EVENT_ID_MAX_LENGTH = Ticket._meta.get_field("external_event_id").max_length

# Chaves que nunca devem ir para a auditoria, caso a mídia as repasse no corpo.
SECRET_KEYS = {"ark_token", "token"}

SEVERITY_TO_PRIORITY = {
    "5": Ticket.Priority.HIGH,  # Disaster
    "4": Ticket.Priority.HIGH,  # High
    "3": Ticket.Priority.MEDIUM,  # Average
    "2": Ticket.Priority.LOW,  # Warning
    "1": Ticket.Priority.LOW,  # Information
    "0": Ticket.Priority.LOW,  # Not classified
}

# Macro do Zabbix não expandida (ex.: ``{EVENT.RECOVERY.DATE}``, ``{$ZABBIX.URL}``). Mesmo padrão
# de ``cleanValue`` em docs/zabbix/ark_media_type.js — manter os dois alinhados.
UNEXPANDED_MACRO_RE = re.compile(r"^\{[A-Z0-9_.$#]+\}$")

RESULT_CREATED = "created"
RESULT_DUPLICATE = "duplicate"
RESULT_NOTE_ADDED = "note_added"
RESULT_IGNORED = "ignored"


class ZabbixPayloadError(ValueError):
    """Payload do Zabbix inválido (sem ID do evento ou com ``event_value`` inesperado)."""


@dataclass
class ZabbixResult:
    result: str
    ticket: Ticket | None = None
    reason: str = ""


def _clean(value) -> str:
    """Normaliza um valor do payload; macro não expandida (``{EVENT.X}``) vira vazio.

    Só o formato de macro é esvaziado: textos livres entre chaves (ex.: um JSON na mensagem)
    são preservados.
    """
    if value is None:
        return ""
    text = str(value).strip()
    if UNEXPANDED_MACRO_RE.match(text):
        return ""
    return text


def get_zabbix_user() -> User:
    return User.objects.get(email=ZABBIX_USER_EMAIL)


def priority_from_severity(raw) -> str:
    """Converte ``event_nseverity`` na prioridade do chamado (desconhecida → Média)."""
    return SEVERITY_TO_PRIORITY.get(_clean(raw), Ticket.Priority.MEDIUM)


def parse_zabbix_datetime(date_str: str, time_str: str) -> datetime | None:
    """Interpreta ``AAAA.MM.DD`` + ``HH:MM:SS`` no fuso do ARK; ``None`` se vazio, macro ou inválido."""
    date_clean, time_clean = _clean(date_str), _clean(time_str)
    if not date_clean or not time_clean:
        return None
    try:
        naive = datetime.strptime(f"{date_clean} {time_clean}", "%Y.%m.%d %H:%M:%S")
    except ValueError:
        return None
    return timezone.make_aware(naive, timezone.get_default_timezone())


def _format_dt(dt: datetime) -> str:
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M:%S")


def _find_event_ticket(event_id: str) -> Ticket | None:
    # Sem filtro de exclusão/encerramento: a correlação vale para qualquer chamado do evento.
    return Ticket.objects.filter(source=Ticket.Source.ZABBIX, external_event_id=event_id).first()


def _build_subject(data: dict) -> str:
    subject = data.get("alert_subject", "")
    if not subject:
        host_name = data.get("host_name", "")
        # O nome do host no Zabbix normalmente já começa com "CLI | "; não duplica o prefixo.
        host_part = host_name if host_name.upper().startswith("CLI |") else f"CLI | {host_name}"
        subject = f"{host_part} | {data.get('host_ip', '')} - {data.get('event_name', '')}"
    return subject.strip()[:SUBJECT_MAX_LENGTH]


def _build_description(data: dict, event_at: datetime | None) -> str:
    started = _format_dt(event_at) if event_at else f"{data.get('event_date', '')} {data.get('event_time', '')}".strip()
    link = ""
    zabbix_url, trigger_id = data.get("zabbix_url", ""), data.get("trigger_id", "")
    if zabbix_url and trigger_id:
        link = f"{zabbix_url.rstrip('/')}/tr_events.php?triggerid={trigger_id}&eventid={data['event_id']}"

    fields = [
        ("Host", data.get("host_name", "")),
        ("IP", data.get("host_ip", "")),
        ("Problema", data.get("event_name", "")),
        ("Descrição do trigger", data.get("trigger_description", "")),
        ("Gravidade", data.get("event_severity", "")),
        ("Início", started),
        ("Dados", data.get("event_opdata", "")),
        ("Tags", data.get("event_tags", "")),
        ("ID do evento", data.get("event_id", "")),
        ("Link", link),
    ]
    block = "\n".join(["--- Zabbix ---", *(f"{label}: {value}" for label, value in fields if value)])
    body = data.get("alert_message", "") or data.get("event_name", "")
    return f"{body}\n\n{block}" if body else block


def _audit_payload(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if str(key).lower() not in SECRET_KEYS}


def _handle_problem(data: dict, payload: dict) -> ZabbixResult:
    event_id = data["event_id"]
    existing = _find_event_ticket(event_id)
    if existing:
        return ZabbixResult(RESULT_DUPLICATE, existing)
    if is_ticket_opening_blocked():
        return ZabbixResult(RESULT_IGNORED, reason="abertura de chamados bloqueada")

    event_at = parse_zabbix_datetime(data.get("event_date", ""), data.get("event_time", ""))
    now = timezone.now()
    contact_at_fallback = event_at is None or event_at > now
    contact_at = now if contact_at_fallback else event_at

    try:
        # Savepoint: se outro POST do mesmo evento gravar antes, o IntegrityError desfaz só
        # este bloco e a transação externa continua utilizável para a nova busca.
        with transaction.atomic():
            ticket = create_ticket(
                actor=get_zabbix_user(),
                client_code=PLACEHOLDER,
                designator=PLACEHOLDER,
                bdesk_ticket="",
                contact_email="",
                contact_info=PLACEHOLDER,
                solver_department=Department.objects.get(name=ZABBIX_DEPARTMENT_NAME),
                classification=ZABBIX_CLASSIFICATION,
                priority=priority_from_severity(data.get("event_nseverity")),
                subject=_build_subject(data),
                description=_build_description(data, event_at),
                contact_at=contact_at,
            )
            Ticket.objects.filter(pk=ticket.pk).update(source=Ticket.Source.ZABBIX, external_event_id=event_id)

            created_event = TicketEvent.objects.filter(
                ticket=ticket, event_type=TicketEvent.EventType.CREATED
            ).first()
            if created_event:
                metadata = {**created_event.metadata, "source": Ticket.Source.ZABBIX, "zabbix": _audit_payload(payload)}
                if contact_at_fallback:
                    metadata["zabbix_contact_at_fallback"] = True
                TicketEvent.objects.filter(pk=created_event.pk).update(metadata=metadata)
    except IntegrityError:
        existing = _find_event_ticket(event_id)
        if existing is None:
            raise
        return ZabbixResult(RESULT_DUPLICATE, existing)

    ticket.refresh_from_db()
    return ZabbixResult(RESULT_CREATED, ticket)


def _handle_recovery(data: dict) -> ZabbixResult:
    event_id = data["event_id"]
    ticket = _find_event_ticket(event_id)
    if ticket is None:
        return ZabbixResult(RESULT_IGNORED, reason="evento sem chamado no ARK")

    with transaction.atomic():
        # Trava a linha do chamado antes da verificação: duas recuperações simultâneas do
        # mesmo evento ficam serializadas e só a primeira grava a nota (SQLite ignora o lock).
        ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
        already_noted = TicketEvent.objects.filter(
            ticket=ticket,
            event_type=TicketEvent.EventType.NOTE,
            metadata__zabbix_recovery=True,
        ).exists()
        if already_noted:
            return ZabbixResult(RESULT_DUPLICATE, ticket)

        resolved_at = (
            parse_zabbix_datetime(data.get("event_recovery_date", ""), data.get("event_recovery_time", ""))
            or timezone.now()
        )
        add_system_note(
            ticket=ticket,
            actor=get_zabbix_user(),
            text=f"Problema resolvido pelo monitoramento em {_format_dt(resolved_at)}.",
            metadata={"zabbix_recovery": True, "event_id": event_id},
        )
        # Selo verde "normalizado" na fila e no detalhe; o status do chamado não muda.
        ticket.monitoring_resolved_at = resolved_at
        ticket.save(update_fields=["monitoring_resolved_at"])
    return ZabbixResult(RESULT_NOTE_ADDED, ticket)


def handle_zabbix_event(payload: dict) -> ZabbixResult:
    """Processa um evento do Zabbix: ``event_value`` 1 abre chamado, 0 registra a resolução."""
    if not isinstance(payload, dict):
        raise ZabbixPayloadError("O corpo deve ser um objeto JSON.")
    data = {str(key): _clean(value) for key, value in payload.items()}

    event_id = data.get("event_id", "")
    if not event_id:
        raise ZabbixPayloadError("Informe o event_id.")
    if len(event_id) > EVENT_ID_MAX_LENGTH:
        raise ZabbixPayloadError(f"event_id excede {EVENT_ID_MAX_LENGTH} caracteres.")

    event_value = data.get("event_value", "")
    if event_value not in {"0", "1"}:
        raise ZabbixPayloadError("event_value deve ser 1 (problema) ou 0 (recuperação).")

    if event_value == "1":
        return _handle_problem(data, payload)
    return _handle_recovery(data)
