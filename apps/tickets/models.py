from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import models


class Department(models.Model):
    """Departamento Solucionador oficial do fluxo ARK."""

    name = models.CharField("Nome", max_length=120, unique=True)
    is_active = models.BooleanField("Ativo", default=True)
    display_order = models.PositiveSmallIntegerField("Ordem", default=0)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Departamento Solucionador"
        verbose_name_plural = "Departamentos Solucionadores"
        ordering = ["display_order", "name"]

    def __str__(self) -> str:
        return self.name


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


class Ticket(models.Model):
    """Chamado principal com auditoria imutável e bloqueio após encerramento."""

    class Status(models.TextChoices):
        OPEN = "Aberto", "Aberto"
        IN_PROGRESS = "Em Andamento", "Em Andamento"
        DONE = "Concluído", "Concluído"

    class Priority(models.TextChoices):
        LOW = "Baixa", "Baixa"
        MEDIUM = "Média", "Média"
        HIGH = "Alta", "Alta"

    class Classification(models.TextChoices):
        INCIDENT = "Incidente", "Incidente"
        REQUEST = "Solicitação", "Solicitação"
        CHANGE = "Mudança", "Mudança"
        QUESTION = "Dúvida", "Dúvida"

    protocol = models.CharField("Protocolo", max_length=14, unique=True, db_index=True)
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
    classification = models.CharField(
        "Classificação",
        max_length=20,
        choices=Classification.choices,
        default=Classification.INCIDENT,
    )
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
        max_length=20,
        choices=Status.choices,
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
    created_at = models.DateTimeField("Abertura", auto_now_add=True, db_index=True)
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

    class Meta:
        verbose_name = "Chamado"
        verbose_name_plural = "Chamados"
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.protocol} — {self.subject}"

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Registros auditados não podem ser excluídos.")


class TicketEvent(models.Model):
    """Linha do tempo append-only de auditoria e anotações do chamado."""

    class EventType(models.TextChoices):
        CREATED = "created", "Abertura"
        ASSIGNMENT = "assignment", "Atribuição"
        STATUS = "status", "Status"
        TRANSFER = "transfer", "Transferência"
        BDESK = "bdesk", "Ticket Bdesk"
        NOTE = "note", "Anotação"
        CLOSED = "closed", "Encerramento"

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
    """Imagem anexada a uma anotação do chamado."""

    event = models.ForeignKey(
        TicketEvent,
        on_delete=models.PROTECT,
        related_name="attachments",
        verbose_name="Anotação",
    )
    file = models.ImageField("Arquivo", upload_to="attachments/%Y/%m/")
    original_name = models.CharField("Nome original", max_length=255)
    content_type = models.CharField("Content-Type", max_length=60)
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
