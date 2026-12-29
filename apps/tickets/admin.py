from django.contrib import admin

from .services import is_ticket_opening_blocked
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


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "created_at")
    list_editable = ("is_active",)
    search_fields = ("name",)
    exclude = ("display_order",)


@admin.register(OpeningClassification)
class OpeningClassificationAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "display_order", "is_active")
    list_filter = ("department", "is_active")
    list_editable = ("display_order", "is_active")
    search_fields = ("name", "department__name")


@admin.register(DepartmentStatus)
class DepartmentStatusAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "display_order", "is_active")
    list_filter = ("department", "is_active")
    list_editable = ("display_order", "is_active")
    search_fields = ("name", "department__name")


@admin.register(ClosureClassification)
class ClosureClassificationAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "display_order", "is_active")
    list_filter = ("department", "is_active")
    list_editable = ("display_order", "is_active")
    search_fields = ("name", "department__name")


@admin.register(ProtocolSequence)
class ProtocolSequenceAdmin(admin.ModelAdmin):
    list_display = ("date_key", "last_number")
    readonly_fields = ("date_key", "last_number")


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = (
        "protocol",
        "bdesk_ticket",
        "client_code",
        "subject",
        "solver_department",
        "assignee",
        "priority",
        "status",
        "is_closed",
        "is_deleted",
        "contact_at",
        "created_at",
    )
    list_filter = ("status", "priority", "is_closed", "is_deleted", "solver_department", "classification")
    search_fields = ("protocol", "bdesk_ticket", "client_code", "designator", "subject")
    readonly_fields = ("protocol", "created_at", "updated_at", "closed_at", "deleted_at")

    def has_add_permission(self, request):
        return not is_ticket_opening_blocked()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TicketEvent)
class TicketEventAdmin(admin.ModelAdmin):
    list_display = ("ticket", "event_type", "actor_name", "created_at")
    list_filter = ("event_type", "created_at")
    search_fields = ("ticket__protocol", "actor_name", "message")
    readonly_fields = ("ticket", "event_type", "actor", "actor_name", "message", "metadata", "created_at")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TicketAttachment)
class TicketAttachmentAdmin(admin.ModelAdmin):
    list_display = ("original_name", "event", "content_type", "size_bytes", "uploaded_by", "created_at")
    readonly_fields = ("event", "file", "original_name", "content_type", "size_bytes", "uploaded_by", "created_at")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TicketOpeningSetting)
class TicketOpeningSettingAdmin(admin.ModelAdmin):
    list_display = ("__str__", "changed_by", "changed_at")
    readonly_fields = ("is_blocked", "changed_by", "changed_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
