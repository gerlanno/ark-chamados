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
    ProtocolSequence,
    Ticket,
    TicketAttachment,
    TicketEvent,
)

MAX_NOTE_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DIMENSION = 1600


class TicketRuleError(Exception):
    """Erro de validação de regra de negócio do chamado."""


class TicketPermissionError(TicketRuleError):
    """Erro de permissão para executar uma ação no chamado."""


def _format_dt_br(dt) -> str:
    if not dt:
        return ""
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M")


def generate_next_protocol() -> str:
    """Gera o próximo protocolo diário DDMMAAAA-XXXXX de forma atômica."""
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
        return f"{date_key}-{seq.last_number:05d}"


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
) -> Ticket:
    """Abre um novo chamado com status Aberto, sem responsável e protocolo único."""
    protocol = generate_next_protocol()
    clean_bdesk = (bdesk_ticket or "").strip()

    ticket = Ticket.objects.create(
        protocol=protocol,
        client_code=client_code.strip(),
        designator=designator.strip(),
        bdesk_ticket=clean_bdesk,
        contact_email=contact_email.strip().lower(),
        contact_info=contact_info.strip(),
        solver_department=solver_department,
        classification=classification,
        priority=priority,
        subject=subject.strip(),
        description=description.strip(),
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
            "classification": classification,
            "priority": priority,
            "bdesk_ticket": clean_bdesk,
        },
    )
    return ticket


@transaction.atomic
def assign_ticket_to_user(*, ticket: Ticket, actor: User) -> Ticket:
    """Atribui ou assume o chamado para o usuário logado mantendo o status intacto."""
    ticket = Ticket.objects.select_related("assignee").get(pk=ticket.pk)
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
def change_ticket_status(*, ticket: Ticket, actor: User, new_status: str) -> Ticket:
    """Altera o status apenas se o chamado não estiver encerrado e pertencer ao ator."""
    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado: o status não pode mais ser alterado.")
    if ticket.assignee_id != actor.id:
        raise TicketPermissionError("Apenas o responsável atribuído pode alterar o status.")

    valid_statuses = {choice[0] for choice in Ticket.Status.choices}
    if new_status not in valid_statuses:
        raise TicketRuleError("Status informado é inválido.")

    old_status = ticket.status
    if old_status == new_status:
        return ticket

    ticket.status = new_status
    ticket.save(update_fields=["status", "updated_at"])

    TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.STATUS,
        actor=actor,
        actor_name=actor.name,
        message=f'Status alterado de "{old_status}" para "{new_status}".',
        metadata={"from_status": old_status, "to_status": new_status},
    )
    return ticket


@transaction.atomic
def update_bdesk_ticket(*, ticket: Ticket, actor: User, bdesk_ticket: str) -> tuple[Ticket, bool]:
    """Atualiza o Ticket Bdesk enquanto o chamado não estiver encerrado."""
    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_closed:
        raise TicketRuleError("Chamado encerrado: o Ticket Bdesk não pode mais ser editado.")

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


def _process_uploaded_image(uploaded_file) -> tuple[ContentFile, str, str, int]:
    """Valida e redimensiona/otimiza imagem com Pillow antes de gravar em disco."""
    if uploaded_file.size and uploaded_file.size > MAX_IMAGE_BYTES:
        raise TicketRuleError(
            f'A imagem "{uploaded_file.name}" excede o limite de 5 MB.'
        )

    raw_bytes = uploaded_file.read()
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise TicketRuleError(
            f'A imagem "{uploaded_file.name}" excede o limite de 5 MB.'
        )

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
                ext = ".png"
                content_type = "image/png"
            else:
                if img.mode != "RGB":
                    img = img.convert("RGB")
                img.save(out_buffer, format="JPEG", quality=85, optimize=True)
                ext = ".jpg"
                content_type = "image/jpeg"
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise TicketRuleError(
            f'O arquivo "{uploaded_file.name}" não é uma imagem válida (PNG, JPG, WEBP ou GIF).'
        ) from exc

    optimized_bytes = out_buffer.getvalue()
    original_name = Path(uploaded_file.name or f"anexo{ext}").name[:255]
    storage_name = f"{uuid4().hex}{ext}"
    return ContentFile(optimized_bytes, name=storage_name), original_name, content_type, len(optimized_bytes)


@transaction.atomic
def add_ticket_note(
    *,
    ticket: Ticket,
    actor: User,
    text: str,
    uploaded_files: list | None = None,
) -> TicketEvent:
    """Inclui anotação com até 4 imagens apenas pelo responsável atribuído e chamado aberto."""
    ticket = Ticket.objects.get(pk=ticket.pk)
    if ticket.is_closed:
        raise TicketRuleError("Este chamado já foi encerrado e não aceita novas anotações.")
    if ticket.assignee_id != actor.id:
        raise TicketPermissionError("Apenas o responsável atribuído a este chamado pode incluir anotações.")

    clean_text = (text or "").strip()
    files = [f for f in (uploaded_files or []) if f]

    if not clean_text and not files:
        raise TicketRuleError("Escreva uma anotação ou anexe pelo menos uma imagem antes de salvar.")
    if len(files) > MAX_NOTE_IMAGES:
        raise TicketRuleError(f"Limite máximo de {MAX_NOTE_IMAGES} imagens por anotação.")

    processed_images = [_process_uploaded_image(f) for f in files]

    event = TicketEvent.objects.create(
        ticket=ticket,
        event_type=TicketEvent.EventType.NOTE,
        actor=actor,
        actor_name=actor.name,
        message=clean_text,
        metadata={"attachments_count": len(processed_images)},
    )

    for content_file, original_name, content_type, size_bytes in processed_images:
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
) -> Ticket:
    """Encerra permanentemente o chamado exigindo responsável, data de normalização e classificação válida."""
    ticket = Ticket.objects.select_related("solver_department", "assignee").get(pk=ticket.pk)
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
        ),
        metadata={
            "previous_status": previous_status,
            "final_status": Ticket.Status.DONE,
            "normalization_at": norm_str,
            "closure_classification": closure_classification.name,
        },
    )
    return ticket
