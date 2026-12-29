from django.urls import path

from . import views

app_name = "tickets"

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("tickets/list/", views.ticket_list_view, name="ticket_list"),
    path("tickets/catalog/classifications/", views.opening_classifications_partial, name="opening_classifications_partial"),
    path("tickets/new/modal/", views.new_ticket_modal_view, name="new_ticket_modal"),
    path("tickets/create/", views.ticket_create_view, name="ticket_create"),
    path("visao-geral/", views.overview_view, name="overview"),
    path("encerrados-em-lote/", views.bulk_closed_view, name="bulk_closed"),
    path("encerrados-em-lote/csv/", views.bulk_closed_csv_view, name="bulk_closed_csv"),
    path("tickets/abertura/", views.ticket_opening_view, name="ticket_opening"),
    path("tickets/zabbix/encerrar-lote/", views.zabbix_bulk_close_view, name="zabbix_bulk_close"),
    path("tickets/export/modal/", views.export_csv_modal_view, name="export_csv_modal"),
    path("tickets/export/csv/", views.export_csv_view, name="export_csv"),
    path("tickets/<int:ticket_id>/", views.ticket_detail_view, name="ticket_detail"),
    path("tickets/<int:ticket_id>/assign/", views.ticket_assign_view, name="ticket_assign"),
    path("tickets/<int:ticket_id>/unassign/", views.ticket_unassign_view, name="ticket_unassign"),
    path("tickets/<int:ticket_id>/status/", views.ticket_status_view, name="ticket_status"),
    path("tickets/<int:ticket_id>/bdesk/", views.ticket_bdesk_view, name="ticket_bdesk"),
    path("tickets/<int:ticket_id>/edit-details/", views.ticket_edit_details_view, name="ticket_edit_details"),
    path("tickets/<int:ticket_id>/notes/", views.ticket_note_create_view, name="ticket_note_create"),
    path("tickets/<int:ticket_id>/transfer/", views.ticket_transfer_view, name="ticket_transfer"),
    path("tickets/<int:ticket_id>/close/", views.ticket_close_view, name="ticket_close"),
    path("tickets/<int:ticket_id>/delete/", views.ticket_delete_view, name="ticket_delete"),
    path("attachments/<int:attachment_id>/", views.attachment_serve_view, name="attachment_serve"),
    path("api/integracoes/zabbix/", views.zabbix_webhook_view, name="zabbix_webhook"),
]
