from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone


def format_duration_seconds(total_seconds: float | int) -> str:
    """Formata duração em segundos para leitura humana compacta (ex.: 2d 4h, 3h 15m, 12m)."""
    secs = max(0, int(total_seconds))
    minutes = secs // 60
    hours, rem_minutes = divmod(minutes, 60)
    days, rem_hours = divmod(hours, 24)
    if days > 0:
        return f"{days}d {rem_hours}h"
    if hours > 0:
        return f"{hours}h {rem_minutes}m"
    if minutes > 0:
        return f"{minutes}m"
    return "< 1m"


class Department(models.Model):
    """Departamento Solucionador oficial do fluxo ARK."""

    name = models.CharField("Nome", max_length=120, unique=True)
    is_active = models.BooleanField("Ativo", default=True)
    display_order = models.PositiveSmallIntegerField("Ordem", default=0)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Departamento Solucionador"
        verbose_name_plural = "Departamentos Solucionadores"
        # Ordem alfabética em todas as listas (abertura, transferência, filtros). O campo
        # display_order ficou da carga da planilha e não define mais a ordem.
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class OpeningClassification(models.Model):
    """Classificação de abertura permitida para cada Departamento Solucionador."""

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="opening_classifications",
        verbose_name="Departamento",
    )
    name = models.CharField("Classificação de abertura", max_length=200)
    is_active = models.BooleanField("Ativa", default=True)
    display_order = models.PositiveSmallIntegerField("Ordem", default=0)

    class Meta:
        verbose_name = "Classificação de Abertura"
        verbose_name_plural = "Classificações de Abertura"
        ordering = ["department", "display_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "name"],
                name="uniq_opening_per_dept",
            )
        ]

    def __str__(self) -> str:
        return f"{self.department.name} — {self.name}"


class DepartmentStatus(models.Model):
    """Opções de status específicas de cada Departamento Solucionador."""

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="department_statuses",
        verbose_name="Departamento",
    )
    name = models.CharField("Status", max_length=120)
    is_active = models.BooleanField("Ativo", default=True)
    display_order = models.PositiveSmallIntegerField("Ordem", default=0)

    class Meta:
        verbose_name = "Status por Departamento"
        verbose_name_plural = "Status por Departamento"
        ordering = ["department", "display_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "name"],
                name="uniq_status_per_dept",
            )
        ]

    def __str__(self) -> str:
        return f"{self.department.name} — {self.name}"


class ClosureClassification(models.Model):
    """Classificação de encerramento permitida para cada Departamento Solucionador."""

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="closure_classifications",
        verbose_name="Departamento",
    )
    name = models.CharField("Classificação de encerramento", max_length=200)
    is_active = models.BooleanField("Ativa", default=True)
    display_order = models.PositiveSmallIntegerField("Ordem", default=0)

    class Meta:
        verbose_name = "Classificação de Encerramento"
        verbose_name_plural = "Classificações de Encerramento"
        ordering = ["department", "display_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "name"],
                name="uniq_closure_per_dept",
            )
        ]

    def __str__(self) -> str:
        return f"{self.department.name} — {self.name}"


class ProtocolSequence(models.Model):
    """Sequência diária atômica (DDMMAAAA) para emissão de protocolos sem colisão."""

    date_key = models.CharField("Data (DDMMAAAA)", max_length=8, primary_key=True)
    last_number = models.PositiveIntegerField("Último sequencial", default=0)

    class Meta:
        verbose_name = "Sequência de Protocolo"
        verbose_name_plural = "Sequências de Protocolo"

    def __str__(self) -> str:
        return f"{self.date_key}-{self.last_number:05d}"


class TicketOpeningSetting(models.Model):
    """Chave única (pk=1): bloqueada, nenhum chamado novo é aberto (tela, serviço, Zabbix e admin).

    Sem registro, a abertura está liberada. Só o Admin altera, pelo menu da barra lateral.
    """

    is_blocked = models.BooleanField("Abertura bloqueada", default=False)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Alterado por",
    )
    changed_at = models.DateTimeField("Alterado em", null=True, blank=True)

    class Meta:
        verbose_name = "Bloqueio de abertura de chamados"
        verbose_name_plural = "Bloqueio de abertura de chamados"

    def __str__(self) -> str:
        return "Abertura bloqueada" if self.is_blocked else "Abertura liberada"


class Ticket(models.Model):
    """Chamado principal com auditoria imutável, soft-delete por Admin e bloqueio após encerramento."""

    class Status(models.TextChoices):
        OPEN = "Aberto", "Aberto"
        IN_PROGRESS = "Em Andamento", "Em Andamento"
        DONE = "Concluído", "Concluído"
        CANCELED = "Cancelado", "Cancelado"

    class Priority(models.TextChoices):
        LOW = "Baixa", "Baixa"
        MEDIUM = "Média", "Média"
        HIGH = "Alta", "Alta"

    class Classification(models.TextChoices):
        INCIDENT = "Incidente", "Incidente"
        REQUEST = "Solicitação", "Solicitação"
        CHANGE = "Mudança", "Mudança"
        QUESTION = "Dúvida", "Dúvida"

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        ZABBIX = "zabbix", "Zabbix"

    UNIVERSAL_STATUSES = (
        Status.OPEN,
        Status.IN_PROGRESS,
        Status.DONE,
        Status.CANCELED,
    )

    protocol = models.CharField("Protocolo", max_length=20, unique=True, db_index=True)
    client_code = models.CharField("Código Cliente", max_length=60, db_index=True)
    designator = models.CharField("Designador", max_length=80, db_index=True)
    bdesk_ticket = models.CharField("Ticket Bdesk", max_length=60, blank=True, default="", db_index=True)
    contact_email = models.EmailField("E-mail")
    contact_info = models.CharField("Contato", max_length=160)

    solver_department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="tickets",
        verbose_name="Departamento Solucionador",
    )
    classification = models.CharField("Classificação", max_length=200, db_index=True)
    priority = models.CharField(
        "Prioridade",
        max_length=20,
        choices=Priority.choices,
        default=Priority.MEDIUM,
    )
    subject = models.CharField("Assunto", max_length=200)
    description = models.TextField("Descrição")

    status = models.CharField(
        "Status",
        max_length=120,
        default=Status.OPEN,
        db_index=True,
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assigned_tickets",
        verbose_name="Responsável",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_tickets",
        verbose_name="Aberto por",
    )
    contact_at = models.DateTimeField(
        "Data/hora do contato",
        db_index=True,
        help_text="Momento real em que o cliente fez contato. Base do tempo em aberto (SLA).",
    )
    created_at = models.DateTimeField("Registrado em", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    is_closed = models.BooleanField("Encerrado", default=False, db_index=True)
    closed_at = models.DateTimeField("Encerrado em", null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="closed_tickets",
        verbose_name="Encerrado por",
    )
    normalization_at = models.DateTimeField("Data de normalização", null=True, blank=True)
    closure_classification = models.ForeignKey(
        ClosureClassification,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="tickets",
        verbose_name="Classificação de encerramento",
    )

    is_deleted = models.BooleanField("Excluído", default=False, db_index=True)
    deleted_at = models.DateTimeField("Excluído em", null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="deleted_tickets",
        verbose_name="Excluído por",
    )

    # Origem do chamado: aberto à mão pela equipe ou criado por integração (ex.: alerta do Zabbix).
    source = models.CharField(
        "Origem",
        max_length=20,
        choices=Source.choices,
        default=Source.MANUAL,
        db_index=True,
    )
    # ID do evento no sistema de origem (eventid do Zabbix). Vazio em chamados manuais.
    external_event_id = models.CharField("ID do evento externo", max_length=64, blank=True, default="")
    # Hora em que o monitoramento (Zabbix) informou a normalização do evento. Não encerra o chamado.
    monitoring_resolved_at = models.DateTimeField("Normalizado no monitoramento em", null=True, blank=True)

    class Meta:
        verbose_name = "Chamado"
        verbose_name_plural = "Chamados"
        ordering = ["-created_at", "-id"]
        constraints = [
            # O mesmo evento externo não pode gerar dois chamados (idempotência da integração).
            models.UniqueConstraint(
                fields=["source", "external_event_id"],
                condition=~models.Q(external_event_id=""),
                name="uniq_ticket_source_external_event",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.protocol} — {self.subject}"

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Registros auditados não podem ser excluídos fisicamente.")

    @property
    def open_duration_seconds(self) -> int:
        end_dt = self.closed_at if (self.is_closed and self.closed_at) else timezone.now()
        start_dt = self.contact_at or self.created_at
        return max(0, int((end_dt - start_dt).total_seconds()))

    @property
    def open_duration_display(self) -> str:
        return format_duration_seconds(self.open_duration_seconds)

    @property
    def status_badge_kind(self) -> str:
        upper = (self.status or "").strip().upper()
        if self.is_closed or upper in {"CONCLUÍDO", "CONCLUIDO"}:
            return "done"
        if upper == "CANCELADO":
            return "canceled"
        if upper == "ABERTO" or upper.startswith("EM ABERTO"):
            return "open"
        return "progress"


class TicketEvent(models.Model):
    """Linha do tempo append-only de auditoria e anotações do chamado."""

    class EventType(models.TextChoices):
        CREATED = "created", "Abertura"
        ASSIGNMENT = "assignment", "Atribuição"
        STATUS = "status", "Status"
        TRANSFER = "transfer", "Transferência"
        BDESK = "bdesk", "Ticket Bdesk"
        UPDATED = "updated", "Edição"
        NOTE = "note", "Anotação"
        CLOSED = "closed", "Encerramento"
        DELETED = "deleted", "Exclusão"

    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.PROTECT,
        related_name="events",
        verbose_name="Chamado",
    )
    event_type = models.CharField(
        "Tipo de Evento",
        max_length=20,
        choices=EventType.choices,
        db_index=True,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="ticket_events",
        verbose_name="Autor",
    )
    actor_name = models.CharField("Nome do autor", max_length=150)
    message = models.TextField("Descrição", blank=True, default="")
    metadata = models.JSONField("Metadados", default=dict, blank=True)
    created_at = models.DateTimeField("Data/Hora", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Evento de Auditoria"
        verbose_name_plural = "Eventos de Auditoria"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["ticket", "created_at"]),
            models.Index(fields=["ticket", "event_type", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"[{self.ticket.protocol}] {self.get_event_type_display()} por {self.actor_name}"

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Eventos de auditoria não podem ser excluídos.")


class TicketAttachment(models.Model):
    """Arquivo (imagem, PDF, documento, etc.) anexado a uma anotação do chamado."""

    event = models.ForeignKey(
        TicketEvent,
        on_delete=models.PROTECT,
        related_name="attachments",
        verbose_name="Anotação",
    )
    file = models.FileField("Arquivo", upload_to="attachments/%Y/%m/")
    original_name = models.CharField("Nome original", max_length=255)
    content_type = models.CharField("Content-Type", max_length=120)
    size_bytes = models.PositiveIntegerField("Tamanho (bytes)")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="uploaded_attachments",
        verbose_name="Enviado por",
    )
    created_at = models.DateTimeField("Enviado em", auto_now_add=True)

    class Meta:
        verbose_name = "Anexo de Anotação"
        verbose_name_plural = "Anexos de Anotações"
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.original_name} ({self.event.ticket.protocol})"

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Anexos auditados não podem ser excluídos.")

    @property
    def is_image(self) -> bool:
        return bool((self.content_type or "").lower().startswith("image/"))

    @property
    def extension_label(self) -> str:
        if "." in (self.original_name or ""):
            return self.original_name.rsplit(".", 1)[-1].upper()[:6]
        return "ARQ"

    @property
    def size_display(self) -> str:
        if self.size_bytes >= 1024 * 1024:
            return f"{self.size_bytes / (1024 * 1024):.1f} MB"
        if self.size_bytes >= 1024:
            return f"{max(1, self.size_bytes // 1024)} KB"
        return f"{self.size_bytes} B"
