import logging
import mimetypes
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.accounts.models import User

from .models import (
    ClosureClassification,
    Department,
    DepartmentStatus,
    OpeningClassification,
    ProtocolSequence,
    Ticket,
    TicketAttachment,
    TicketEvent,
    TicketOpeningSetting,
)

logger = logging.getLogger(__name__)

PROTOCOL_PREFIX = "ARK-"
# Tolerância para diferença de relógio entre a estação do atendente e o servidor.
CONTACT_AT_FUTURE_TOLERANCE = timedelta(minutes=1)

MAX_NOTE_FILES = 4
MAX_NOTE_IMAGES = MAX_NOTE_FILES
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMAGE_DIMENSION = 1600
SAFE_INLINE_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
BLOCKED_EXTENSIONS = {
    ".exe",
    ".bat",
    ".cmd",
    ".sh",
    ".msi",
    ".ps1",
    ".vbs",
    ".scr",
    ".com",
    ".dll",
    ".pif",
}


class TicketRuleError(Exception):
    """Erro de validação de regra de negócio do chamado."""


class TicketPermissionError(TicketRuleError):
    """Erro de permissão para executar uma ação no chamado."""


def validate_contact_at(contact_at: datetime | None, *, registered_at: datetime | None = None) -> datetime:
    """Valida a data/hora do contato: obrigatória, nunca no futuro e nunca depois do registro."""
    if not contact_at:
        raise TicketRuleError("Informe a Data/hora do contato.")
    if timezone.is_naive(contact_at):
        contact_at = timezone.make_aware(contact_at, timezone.get_current_timezone())
    if contact_at > timezone.now() + CONTACT_AT_FUTURE_TOLERANCE:
        raise TicketRuleError("A Data/hora do contato não pode estar no futuro.")
    if registered_at and contact_at > registered_at + CONTACT_AT_FUTURE_TOLERANCE:
        raise TicketRuleError(
            "A Data/hora do contato não pode ser posterior ao registro do chamado "
            f"({_format_dt_br(registered_at)})."
        )
    return contact_at


def _format_dt_br(dt) -> str:
    if not dt:
        return ""
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M")


def get_allowed_opening_classifications(department: Department) -> list[str]:
    """Retorna as classificações de abertura configuradas para o departamento."""
    items = list(
        OpeningClassification.objects.filter(department=department, is_active=True)
        .order_by("display_order", "name")
        .values_list("name", flat=True)
    )
    if items:
        return items
    return [choice[0] for choice in Ticket.Classification.choices]


def get_allowed_statuses_for_department(department: Department) -> list[str]:
    """Retorna os status específicos do departamento seguidos pelos status universais."""
    dept_statuses = list(
        DepartmentStatus.objects.filter(department=department, is_active=True)
        .order_by("display_order", "name")
        .values_list("name", flat=True)
    )
    ordered: list[str] = []
    seen: set[str] = set()
    for item in [*Ticket.UNIVERSAL_STATUSES[:3], *dept_statuses, Ticket.Status.CANCELED]:
        clean = (item or "").strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            ordered.append(clean)
    return ordered


def generate_next_protocol() -> str:
    """Gera o próximo protocolo diário ARK-DDMMAAAA-XXXXX de forma atômica."""
    date_key = timezone.localtime().strftime("%d%m%Y")
    with transaction.atomic():
        ProtocolSequence.objects.get_or_create(
            date_key=date_key,
            defaults={"last_number": 0},
        )
        ProtocolSequence.objects.filter(date_key=date_key).update(
            last_number=F("last_number") + 1
        )
        seq = ProtocolSequence.objects.get(date_key=date_key)
        return f"{PROTOCOL_PREFIX}{date_key}-{seq.last_number:05d}"


TICKET_OPENING_BLOCKED_MESSAGE = (
    "A abertura de chamados está bloqueada: o ARK está disponível apenas para consulta."
)


def is_ticket_opening_blocked() -> bool:
    return TicketOpeningSetting.objects.filter(pk=1, is_blocked=True).exists()


def set_ticket_opening_blocked(*, actor: User, blocked: bool) -> TicketOpeningSetting:
    """Bloqueia ou libera a abertura de chamados (somente Admin); guarda quem e quando."""
    if not actor.is_admin:
        raise TicketPermissionError("Apenas administradores podem alterar o bloqueio de abertura.")
    setting, _ = TicketOpeningSetting.objects.get_or_create(pk=1)
    setting.is_blocked = blocked
    setting.changed_by = actor
    setting.changed_at = timezone.now()
    setting.save()
    logger.info("Abertura de chamados %s por %s.", "bloqueada" if blocked else "liberada", actor.email)
    return setting


@transaction.atomic
def create_ticket(
    *,
    actor: User,
    client_code: str,
    designator: str,
    bdesk_ticket: str,
    contact_email: str,
    contact_info: str,
    solver_department: Department,
    classification: str,
    priority: str,
    subject: str,
    description: str,
    contact_at: datetime | None = None,
) -> Ticket:
    """Abre um novo chamado com status Aberto, sem responsável e protocolo único.

    ``contact_at`` é a hora real do contato do cliente (padrão: agora). Na contingência o
    registro pode acontecer depois do contato; ``created_at`` segue sendo a hora do registro.
    """
    if is_ticket_opening_blocked():
        raise TicketRuleError(TICKET_OPENING_BLOCKED_MESSAGE)
    contact_at = validate_contact_at(contact_at or timezone.now())
    protocol = generate_next_protocol()
    clean_bdesk = (bdesk_ticket or "").strip()
    clean_classification = (classification or "").strip()

    ticket = Ticket.objects.create(
        protocol=protocol,
        client_code=client_code.strip(),
        designator=designator.strip(),
        bdesk_ticket=clean_bdesk,
        contact_email=contact_email.strip().lower(),
        contact_info=contact_info.strip(),
        solver_department=solver_department,
        classification=clean_classification,
        priority=priority,
        subject=subject.strip(),
        description=description.strip(),
        contact_at=contact_at,
        status=Ticket.Status.OPEN,
        assignee=None,
        created_by=actor,
        is_closed=False,
    )

    bdesk_suffix = f" (Ticket Bdesk: {clean_bdesk})" if clean_bdesk else ""
    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.CREATED,
        actor=actor,
        actor_name=actor.name,
        message=f"Chamado aberto com protocolo {protocol}{bdesk_suffix}.",
        metadata={
            "protocol": protocol,
            "solver_department": solver_department.name,
            "classification": clean_classification,
            "priority": priority,
            "bdesk_ticket": clean_bdesk,
            "contact_at": _format_dt_br(contact_at),
        },
    )
    return ticket


@transaction.atomic
def assign_ticket_to_user(*, ticket: Ticket, actor: User) -> Ticket:
    """Atribui ou assume o chamado para o usuário logado mantendo o status intacto."""
    ticket = Ticket.objects.select_related("assignee").get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado — atribuição bloqueada.")
    if ticket.assignee_id == actor.id:
        raise TicketRuleError("Este chamado já está atribuído a você.")

    previous_name = ticket.assignee.name if ticket.assignee else "Não atribuído"
    previous_id = ticket.assignee_id

    ticket.assignee = actor
    ticket.save(update_fields=["assignee", "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.ASSIGNMENT,
        actor=actor,
        actor_name=actor.name,
        message=f"Chamado atribuído a {actor.name} (anterior: {previous_name}).",
        metadata={
            "from_user_id": previous_id,
            "from_user_name": previous_name,
            "to_user_id": actor.id,
            "to_user_name": actor.name,
        },
    )
    return ticket


@transaction.atomic
def unassign_ticket(*, ticket: Ticket, actor: User) -> Ticket:
    """O responsável se desatribui do chamado; o status fica como está e tudo vai para a auditoria."""
    ticket = Ticket.objects.select_related("assignee").get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado — atribuição bloqueada.")
    if ticket.assignee_id is None:
        raise TicketRuleError("Este chamado não está atribuído a ninguém.")
    if ticket.assignee_id != actor.id:
        raise TicketPermissionError("Só o responsável atribuído pode se desatribuir do chamado.")

    ticket.assignee = None
    ticket.save(update_fields=["assignee", "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.ASSIGNMENT,
        actor=actor,
        actor_name=actor.name,
        message=f"{actor.name} se desatribuiu do chamado (agora: Não atribuído).",
        metadata={
            "from_user_id": actor.id,
            "from_user_name": actor.name,
            "to_user_id": None,
            "to_user_name": "Não atribuído",
            "unassigned": True,
        },
    )
    return ticket


@transaction.atomic
def change_ticket_status(*, ticket: Ticket, actor: User, new_status: str) -> Ticket:
    """Altera o status apenas se o chamado não estiver encerrado e pertencer ao ator."""
    ticket = Ticket.objects.select_related("solver_department").get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado: o status não pode mais ser alterado.")
    if ticket.assignee_id != actor.id:
        raise TicketPermissionError("Apenas o responsável atribuído pode alterar o status.")

    clean_status = (new_status or "").strip()
    allowed_statuses = get_allowed_statuses_for_department(ticket.solver_department)
    if clean_status not in allowed_statuses:
        raise TicketRuleError("Status informado não é permitido para o departamento atual.")

    old_status = ticket.status
    if old_status == clean_status:
        return ticket

    ticket.status = clean_status
    ticket.save(update_fields=["status", "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.STATUS,
        actor=actor,
        actor_name=actor.name,
        message=f'Status alterado de "{old_status}" para "{clean_status}".',
        metadata={"from_status": old_status, "to_status": clean_status},
    )
    return ticket


@transaction.atomic
def _ensure_can_edit_data(ticket: Ticket, actor: User, what: str) -> None:
    """Dados e Bdesk só mudam pelo responsável atribuído ou por um Administrador."""
    if ticket.assignee_id != actor.id and not actor.is_admin:
        raise TicketPermissionError(
            f"Atribua o chamado a você antes de alterar {what}."
        )


def update_bdesk_ticket(*, ticket: Ticket, actor: User, bdesk_ticket: str) -> tuple[Ticket, bool]:
    """Atualiza o Ticket Bdesk (responsável atribuído ou Admin) enquanto o chamado não estiver encerrado."""
    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado: o Ticket Bdesk não pode mais ser editado.")
    _ensure_can_edit_data(ticket, actor, "o Ticket Bdesk")

    old_bdesk = (ticket.bdesk_ticket or "").strip()
    new_bdesk = (bdesk_ticket or "").strip()
    if old_bdesk == new_bdesk:
        return ticket, False

    ticket.bdesk_ticket = new_bdesk
    ticket.save(update_fields=["bdesk_ticket", "updated_at"])

    if not old_bdesk and new_bdesk:
        msg = f'Ticket Bdesk "{new_bdesk}" vinculado ao chamado.'
    elif old_bdesk and not new_bdesk:
        msg = f'Ticket Bdesk "{old_bdesk}" removido do chamado.'
    else:
        msg = f'Ticket Bdesk alterado de "{old_bdesk}" para "{new_bdesk}".'

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.BDESK,
        actor=actor,
        actor_name=actor.name,
        message=msg,
        metadata={"from_bdesk": old_bdesk, "to_bdesk": new_bdesk},
    )
    return ticket, True


@transaction.atomic
def update_ticket_details(
    *,
    ticket: Ticket,
    actor: User,
    client_code: str,
    designator: str,
    contact_email: str,
    contact_info: str,
    classification: str,
    contact_at: datetime | None = None,
) -> tuple[Ticket, bool]:
    """Edita dados cadastrais do chamado após abertura enquanto não estiver encerrado.

    ``contact_at`` é opcional: ``None`` mantém o valor atual. Toda alteração entra na auditoria.
    """
    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado: os dados do chamado não podem mais ser editados.")
    _ensure_can_edit_data(ticket, actor, "os dados do chamado")

    new_values = {
        "client_code": (client_code or "").strip(),
        "designator": (designator or "").strip(),
        "contact_email": (contact_email or "").strip().lower(),
        "contact_info": (contact_info or "").strip(),
        "classification": (classification or "").strip(),
    }

    labels = {
        "client_code": "Código Cliente",
        "designator": "Designador",
        "contact_email": "E-mail",
        "contact_info": "Contato",
        "classification": "Classificação",
    }

    changes: dict[str, dict[str, str]] = {}
    diff_lines: list[str] = []

    for field, new_val in new_values.items():
        if not new_val:
            raise TicketRuleError(f'O campo "{labels[field]}" não pode ficar vazio.')
        old_val = (getattr(ticket, field) or "").strip()
        if old_val != new_val:
            changes[field] = {"from": old_val, "to": new_val}
            diff_lines.append(f'{labels[field]}: "{old_val}" → "{new_val}"')
            setattr(ticket, field, new_val)

    if contact_at is not None:
        new_contact_at = validate_contact_at(contact_at, registered_at=ticket.created_at)
        old_contact_at = ticket.contact_at
        old_str, new_str = _format_dt_br(old_contact_at), _format_dt_br(new_contact_at)
        # Compara na precisão de minuto, que é a precisão do campo na tela.
        if old_str != new_str:
            changes["contact_at"] = {"from": old_str, "to": new_str}
            diff_lines.append(f'Data/hora do contato: "{old_str}" → "{new_str}"')
            ticket.contact_at = new_contact_at

    if not changes:
        return ticket, False

    ticket.save(update_fields=[*changes.keys(), "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.UPDATED,
        actor=actor,
        actor_name=actor.name,
        message="Dados do chamado editados: " + "; ".join(diff_lines) + ".",
        metadata={"changes": changes},
    )
    return ticket, True


def _process_uploaded_file(uploaded_file) -> tuple[ContentFile, str, str, int]:
    """Valida qualquer arquivo (até 10 MB); otimiza imagens raster com Pillow."""
    original_name = Path(uploaded_file.name or "anexo").name[:255]
    ext = Path(original_name).suffix.lower()

    if ext in BLOCKED_EXTENSIONS:
        raise TicketRuleError(
            f'O tipo de arquivo "{ext}" não é permitido por motivos de segurança.'
        )

    if uploaded_file.size and uploaded_file.size > MAX_FILE_BYTES:
        raise TicketRuleError(
            f'O arquivo "{original_name}" excede o limite de 10 MB.'
        )

    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise TicketRuleError(f'O arquivo "{original_name}" está vazio.')
    if len(raw_bytes) > MAX_FILE_BYTES:
        raise TicketRuleError(
            f'O arquivo "{original_name}" excede o limite de 10 MB.'
        )

    raw_content_type = (getattr(uploaded_file, "content_type", "") or "").lower().split(";")[0].strip()
    guessed_type, _ = mimetypes.guess_type(original_name)
    detected_type = raw_content_type or (guessed_type or "application/octet-stream").lower()

    # Imagens raster (PNG/JPG/WEBP/GIF/BMP) são validadas e otimizadas pelo Pillow
    if detected_type in SAFE_INLINE_IMAGE_TYPES or ext in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}:
        try:
            with Image.open(BytesIO(raw_bytes)) as img:
                img.verify()
            with Image.open(BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                width, height = img.size
                if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
                    img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)

                has_alpha = img.mode in ("RGBA", "LA") or (
                    img.mode == "P" and "transparency" in img.info
                )
                out_buffer = BytesIO()
                if has_alpha:
                    if img.mode != "RGBA":
                        img = img.convert("RGBA")
                    img.save(out_buffer, format="PNG", optimize=True)
                    out_ext = ".png"
                    out_ct = "image/png"
                else:
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    img.save(out_buffer, format="JPEG", quality=85, optimize=True)
                    out_ext = ".jpg"
                    out_ct = "image/jpeg"

            optimized_bytes = out_buffer.getvalue()
            storage_name = f"{uuid4().hex}{out_ext}"
            return ContentFile(optimized_bytes, name=storage_name), original_name, out_ct, len(optimized_bytes)
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise TicketRuleError(
                f'O arquivo "{original_name}" parece ser uma imagem corrompida ou inválida.'
            ) from exc

    # Documentos e demais arquivos (PDF, DOC, DOCX, XLS, XLSX, TXT, CSV, ZIP, etc.)
    safe_ext = ext if (ext and len(ext) <= 10 and ext[1:].isalnum()) else ".bin"
    storage_name = f"{uuid4().hex}{safe_ext}"
    return ContentFile(raw_bytes, name=storage_name), original_name, detected_type[:120], len(raw_bytes)


def add_system_note(
    *,
    ticket: Ticket,
    actor: User,
    text: str,
    metadata: dict | None = None,
) -> TicketEvent:
    """Inclui anotação de sistema (ex.: integração Zabbix) no histórico do chamado.

    Diferente de ``add_ticket_note``, não exige responsável e vale também para chamados
    encerrados ou excluídos: serve apenas para registrar o fato na auditoria.
    """
    return TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.NOTE,
        actor=actor,
        actor_name=actor.name,
        message=(text or "").strip(),
        metadata={**(metadata or {}), "system": True},
    )


@transaction.atomic
def add_ticket_note(
    *,
    ticket: Ticket,
    actor: User,
    text: str,
    uploaded_files: list | None = None,
) -> TicketEvent:
    """Inclui anotação com até 4 arquivos de qualquer tipo permitido pelo responsável atribuído."""
    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Este chamado já foi encerrado e não aceita novas anotações.")
    if ticket.assignee_id != actor.id:
        raise TicketPermissionError("Apenas o responsável atribuído a este chamado pode incluir anotações.")

    clean_text = (text or "").strip()
    files = [f for f in (uploaded_files or []) if f]

    if not clean_text and not files:
        raise TicketRuleError("Escreva uma anotação ou anexe pelo menos um arquivo antes de salvar.")
    if len(files) > MAX_NOTE_FILES:
        raise TicketRuleError(f"Limite máximo de {MAX_NOTE_FILES} arquivos por anotação.")

    processed_files = [_process_uploaded_file(f) for f in files]

    event = TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.NOTE,
        actor=actor,
        actor_name=actor.name,
        message=clean_text,
        metadata={"attachments_count": len(processed_files)},
    )

    for content_file, original_name, content_type, size_bytes in processed_files:
        TicketAttachment.objects.create(
            event=event,
            file=content_file,
            original_name=original_name,
            content_type=content_type,
            size_bytes=size_bytes,
            uploaded_by=actor,
        )

    return event


@transaction.atomic
def transfer_ticket_department(
    *,
    ticket: Ticket,
    actor: User,
    target_department: Department,
) -> Ticket:
    """Transfere departamento (exige responsável atual e permissão do responsável ou admin)."""
    ticket = Ticket.objects.select_related("solver_department", "assignee").get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Este chamado está encerrado e não pode ser transferido.")
    if not ticket.assignee_id:
        raise TicketRuleError("O chamado precisa estar atribuído a alguém antes de ser transferido.")
    if ticket.assignee_id != actor.id and not actor.is_admin:
        raise TicketPermissionError(
            "Apenas o responsável atribuído ou um administrador pode transferir o chamado."
        )
    if not target_department.is_active:
        raise TicketRuleError("O departamento de destino está inativo.")
    if target_department.id == ticket.solver_department_id:
        raise TicketRuleError("Escolha um departamento diferente do departamento atual.")

    old_dept_name = ticket.solver_department.name
    prev_assignee_name = ticket.assignee.name
    prev_assignee_id = ticket.assignee_id

    ticket.solver_department = target_department
    ticket.assignee = None
    ticket.save(update_fields=["solver_department", "assignee", "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.TRANSFER,
        actor=actor,
        actor_name=actor.name,
        message=(
            f'Chamado transferido de "{old_dept_name}" para "{target_department.name}". '
            f'Responsável "{prev_assignee_name}" desassociado.'
        ),
        metadata={
            "from_department": old_dept_name,
            "to_department": target_department.name,
            "previous_assignee_id": prev_assignee_id,
            "previous_assignee_name": prev_assignee_name,
        },
    )
    return ticket


@transaction.atomic
def close_ticket(
    *,
    ticket: Ticket,
    actor: User,
    normalization_at,
    closure_classification: ClosureClassification,
    in_batch: bool = False,
) -> Ticket:
    """Encerra permanentemente o chamado exigindo responsável, data de normalização e classificação válida."""
    ticket = Ticket.objects.select_related("solver_department", "assignee").get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado foi excluído.")
    if ticket.is_closed:
        raise TicketRuleError("Este chamado já foi encerrado.")
    if not ticket.assignee_id:
        raise TicketRuleError("O chamado precisa estar atribuído a alguém antes de ser encerrado.")
    if ticket.assignee_id != actor.id and not actor.is_admin:
        raise TicketPermissionError(
            "Apenas o responsável atribuído ou um administrador pode encerrar o chamado."
        )
    if not normalization_at:
        raise TicketRuleError("Informe a Data de normalização antes de encerrar o chamado.")
    if not closure_classification or not closure_classification.is_active:
        raise TicketRuleError("Selecione uma Classificação de encerramento válida.")
    if closure_classification.department_id != ticket.solver_department_id:
        raise TicketRuleError(
            "A Classificação de encerramento selecionada não pertence ao departamento atual do chamado."
        )

    previous_status = ticket.status
    now = timezone.now()

    ticket.is_closed = True
    ticket.closed_at = now
    ticket.closed_by = actor
    ticket.status = Ticket.Status.DONE
    ticket.normalization_at = normalization_at
    ticket.closure_classification = closure_classification
    ticket.save(
        update_fields=[
            "is_closed",
            "closed_at",
            "closed_by",
            "status",
            "normalization_at",
            "closure_classification",
            "updated_at",
        ]
    )

    norm_str = _format_dt_br(normalization_at)
    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.CLOSED,
        actor=actor,
        actor_name=actor.name,
        message=(
            f'Chamado encerrado (status anterior: "{previous_status}", '
            f'status final: "{Ticket.Status.DONE}", '
            f'data de normalização: "{norm_str}", '
            f'classificação de encerramento: "{closure_classification.name}").'
            + (" Encerramento em lote." if in_batch else "")
        ),
        metadata={
            "previous_status": previous_status,
            "final_status": Ticket.Status.DONE,
            "normalization_at": norm_str,
            "closure_classification": closure_classification.name,
            **({"in_batch": True} if in_batch else {}),
        },
    )
    return ticket


def zabbix_normalized_open_tickets():
    """Chamados do Zabbix ainda abertos que o monitoramento já informou como normalizados."""
    return (
        Ticket.objects.filter(
            is_deleted=False,
            is_closed=False,
            source=Ticket.Source.ZABBIX,
            monitoring_resolved_at__isnull=False,
        )
        .select_related("solver_department", "assignee")
        .order_by("monitoring_resolved_at", "id")
    )


def bulk_close_zabbix_tickets(
    *,
    actor: User,
    ticket_ids: list[int],
    classifications: dict[int, ClosureClassification],
) -> tuple[list[Ticket], list[str]]:
    """Encerra em lote chamados normalizados do Zabbix (somente Admin).

    A data de normalização é a informada pelo monitoramento; a classificação é escolhida por
    departamento. Chamado sem responsável é atribuído a quem encerra. Cada chamado é uma
    transação: o que falhar não desfaz os outros e volta na lista de avisos.
    """
    if not actor.is_admin:
        raise TicketPermissionError("Apenas administradores podem encerrar chamados em lote.")

    closed: list[Ticket] = []
    skipped: list[str] = []
    for ticket_id in dict.fromkeys(ticket_ids):
        try:
            with transaction.atomic():
                ticket = zabbix_normalized_open_tickets().filter(pk=ticket_id).first()
                if ticket is None:
                    skipped.append(f"Chamado {ticket_id}: não está mais aberto e normalizado.")
                    continue
                if ticket.assignee_id is None:
                    ticket = assign_ticket_to_user(ticket=ticket, actor=actor)
                closed.append(
                    close_ticket(
                        ticket=ticket,
                        actor=actor,
                        normalization_at=ticket.monitoring_resolved_at,
                        closure_classification=classifications.get(ticket.solver_department_id),
                        in_batch=True,
                    )
                )
        except TicketRuleError as exc:
            skipped.append(f"{ticket.protocol}: {exc}")
    return closed, skipped


@transaction.atomic
def soft_delete_ticket(*, ticket: Ticket, actor: User) -> Ticket:
    """Exclui logicamente (soft-delete) um chamado — permitido exclusivamente para Administrador."""
    if not actor.is_admin:
        raise TicketPermissionError("Apenas administradores podem excluir chamados.")

    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_deleted:
        raise TicketRuleError("Este chamado já foi excluído.")

    ticket.is_deleted = True
    ticket.deleted_at = timezone.now()
    ticket.deleted_by = actor
    ticket.save(update_fields=["is_deleted", "deleted_at", "deleted_by", "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.DELETED,
        actor=actor,
        actor_name=actor.name,
        message=f"Chamado {ticket.protocol} excluído da fila por {actor.name}.",
        metadata={"protocol": ticket.protocol},
    )
    return ticket
