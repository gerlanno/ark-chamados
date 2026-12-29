import json
import re
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from pathlib import Path

from datetime import timedelta
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User

from .analytics import build_overview_analytics
from .models import (
    ClosureClassification,
    Department,
    DepartmentStatus,
    OpeningClassification,
    Ticket,
    TicketAttachment,
    TicketEvent,
    TicketOpeningSetting,
)
from .services import (
    TicketPermissionError,
    TicketRuleError,
    add_system_note,
    add_ticket_note,
    assign_ticket_to_user,
    bulk_close_zabbix_tickets,
    change_ticket_status,
    close_ticket,
    create_ticket,
    get_allowed_opening_classifications,
    get_allowed_statuses_for_department,
    is_ticket_opening_blocked,
    set_ticket_opening_blocked,
    soft_delete_ticket,
    transfer_ticket_department,
    unassign_ticket,
    update_bdesk_ticket,
    update_ticket_details,
)
from . import zabbix
from .zabbix import (
    ZabbixPayloadError,
    get_zabbix_user,
    handle_zabbix_event,
    parse_zabbix_datetime,
    priority_from_severity,
)


def _make_test_image(name: str = "print.png", color: str = "navy", size=(200, 120)) -> SimpleUploadedFile:
    buf = BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class SeedAndTicketWorkflowTests(TestCase):
    def setUp(self):
        self._media_tmp = tempfile.TemporaryDirectory()
        self._media_override = override_settings(MEDIA_ROOT=self._media_tmp.name)
        self._media_override.enable()

        self.admin = User.objects.create_superuser(
            email="admin@ark.com",
            name="Administrador",
            password="admin123",
        )
        self.user_a = User.objects.create_user(
            email="ana@ark.com",
            name="Ana Paula",
            password="user123",
        )
        self.user_b = User.objects.create_user(
            email="bruno@ark.com",
            name="Bruno Costa",
            password="user123",
        )
        self.manager = User.objects.create_user(
            email="gestor@ark.com",
            name="Darlan Gestor",
            password="user123",
            role=User.Role.MANAGER,
        )
        self.dept_n1 = Department.objects.get(name="SUPORTE N1")
        self.dept_n2 = Department.objects.get(name="SUPORTE N2")

    def tearDown(self):
        self._media_override.disable()
        self._media_tmp.cleanup()
        super().tearDown()

    def _create_sample_ticket(self, actor=None, dept=None, bdesk=""):
        return create_ticket(
            actor=actor or self.user_a,
            client_code="CLI-1001",
            designator="DES-88410",
            bdesk_ticket=bdesk,
            contact_email="cliente@empresa.com.br",
            contact_info="Juliana - (11) 99999-0000",
            solver_department=dept or self.dept_n1,
            classification=Ticket.Classification.INCIDENT,
            priority=Ticket.Priority.HIGH,
            subject="Queda de enlace",
            description="Perda de pacotes no link dedicado.",
        )

    def test_seed_migration_loaded_all_official_departments_and_closures(self):
        self.assertEqual(Department.objects.count(), 58)
        self.assertEqual(OpeningClassification.objects.count(), 482)
        self.assertEqual(ClosureClassification.objects.count(), 427)
        self.assertEqual(DepartmentStatus.objects.count(), 279)

    def test_ticket_creation_protocol_format_and_audit_immutability(self):
        t1 = self._create_sample_ticket()
        t2 = self._create_sample_ticket()

        today_prefix = "ARK-" + timezone.localtime().strftime("%d%m%Y")
        self.assertRegex(t1.protocol, rf"^{today_prefix}-\d{{5}}$")
        self.assertEqual(t1.protocol, f"{today_prefix}-00001")
        self.assertEqual(t2.protocol, f"{today_prefix}-00002")
        self.assertEqual(t1.status, Ticket.Status.OPEN)
        self.assertIsNone(t1.assignee)

        created_event = t1.events.get(event_type=TicketEvent.EventType.CREATED)
        self.assertEqual(created_event.actor_name, self.user_a.name)

        with self.assertRaises(PermissionDenied):
            t1.delete()
        with self.assertRaises(PermissionDenied):
            created_event.delete()

    def test_assignment_does_not_change_status_and_enforces_work_permissions(self):
        ticket = self._create_sample_ticket(actor=self.user_a)

        # Sem responsável: ninguém pode alterar status ou incluir anotação
        with self.assertRaises(TicketPermissionError):
            change_ticket_status(ticket=ticket, actor=self.user_a, new_status=Ticket.Status.IN_PROGRESS)
        with self.assertRaises(TicketPermissionError):
            add_ticket_note(ticket=ticket, actor=self.user_a, text="Tentativa sem atribuição")

        # Atribuição para user_a mantém status Aberto
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)
        self.assertEqual(ticket.assignee_id, self.user_a.id)
        self.assertEqual(ticket.status, Ticket.Status.OPEN)

        # Outro usuário comum (user_b) não pode alterar status nem anotar
        with self.assertRaises(TicketPermissionError):
            change_ticket_status(ticket=ticket, actor=self.user_b, new_status=Ticket.Status.IN_PROGRESS)
        with self.assertRaises(TicketPermissionError):
            add_ticket_note(ticket=ticket, actor=self.user_b, text="Nota indevida")

        # Responsável atribuído (user_a) consegue alterar status e anotar
        ticket = change_ticket_status(ticket=ticket, actor=self.user_a, new_status=Ticket.Status.IN_PROGRESS)
        self.assertEqual(ticket.status, Ticket.Status.IN_PROGRESS)

        note = add_ticket_note(ticket=ticket, actor=self.user_a, text="Diagnóstico iniciado.")
        self.assertEqual(note.event_type, TicketEvent.EventType.NOTE)

    def test_transfer_requires_assignee_and_clears_assignee_on_success(self):
        ticket = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)

        # Sem responsável não pode transferir
        with self.assertRaises(TicketRuleError):
            transfer_ticket_department(ticket=ticket, actor=self.admin, target_department=self.dept_n2)

        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)

        # Outro usuário comum não pode transferir
        with self.assertRaises(TicketPermissionError):
            transfer_ticket_department(ticket=ticket, actor=self.user_b, target_department=self.dept_n2)

        # Responsável atribuído transfere e desassocia responsável
        ticket = transfer_ticket_department(ticket=ticket, actor=self.user_a, target_department=self.dept_n2)
        self.assertEqual(ticket.solver_department_id, self.dept_n2.id)
        self.assertIsNone(ticket.assignee)
        self.assertTrue(
            ticket.events.filter(event_type=TicketEvent.EventType.TRANSFER).exists()
        )

        # Admin também pode transferir quando o chamado está atribuído a outro usuário
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_b)
        ticket = transfer_ticket_department(ticket=ticket, actor=self.admin, target_department=self.dept_n1)
        self.assertEqual(ticket.solver_department_id, self.dept_n1.id)
        self.assertIsNone(ticket.assignee)

    def test_close_ticket_validates_department_classification_and_locks_everything(self):
        ticket = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)
        closure_n1 = ClosureClassification.objects.filter(department=self.dept_n1).first()
        closure_n2 = ClosureClassification.objects.filter(department=self.dept_n2).first()
        norm_dt = timezone.now()

        # Sem responsável não pode encerrar
        with self.assertRaises(TicketRuleError):
            close_ticket(
                ticket=ticket,
                actor=self.admin,
                normalization_at=norm_dt,
                closure_classification=closure_n1,
            )

        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)

        # Outro usuário comum não pode encerrar
        with self.assertRaises(TicketPermissionError):
            close_ticket(
                ticket=ticket,
                actor=self.user_b,
                normalization_at=norm_dt,
                closure_classification=closure_n1,
            )

        # Classificação de outro departamento é recusada
        with self.assertRaises(TicketRuleError):
            close_ticket(
                ticket=ticket,
                actor=self.user_a,
                normalization_at=norm_dt,
                closure_classification=closure_n2,
            )

        # Encerramento válido
        ticket = close_ticket(
            ticket=ticket,
            actor=self.user_a,
            normalization_at=norm_dt,
            closure_classification=closure_n1,
        )
        self.assertTrue(ticket.is_closed)
        self.assertEqual(ticket.status, Ticket.Status.DONE)
        self.assertEqual(ticket.closure_classification_id, closure_n1.id)

        # Bloqueio permanente após encerrado
        with self.assertRaises(TicketRuleError):
            change_ticket_status(ticket=ticket, actor=self.user_a, new_status=Ticket.Status.OPEN)
        with self.assertRaises(TicketRuleError):
            add_ticket_note(ticket=ticket, actor=self.user_a, text="Após encerrado")
        with self.assertRaises(TicketRuleError):
            update_bdesk_ticket(ticket=ticket, actor=self.user_a, bdesk_ticket="BDK-999")
        with self.assertRaises(TicketRuleError):
            assign_ticket_to_user(ticket=ticket, actor=self.user_b)
        with self.assertRaises(TicketRuleError):
            transfer_ticket_department(ticket=ticket, actor=self.admin, target_department=self.dept_n2)

    def test_note_attachments_upload_validation_and_authenticated_access(self):
        ticket = self._create_sample_ticket(actor=self.user_a)
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)

        # Limite de 4 arquivos por anotação
        too_many = [_make_test_image(f"img{i}.png") for i in range(5)]
        with self.assertRaises(TicketRuleError):
            add_ticket_note(ticket=ticket, actor=self.user_a, text="Teste", uploaded_files=too_many)

        # Arquivo executável perigoso é rejeitado
        blocked_file = SimpleUploadedFile(
            "instalador.exe",
            b"MZ-fake-binary",
            content_type="application/x-msdownload",
        )
        with self.assertRaises(TicketRuleError):
            add_ticket_note(ticket=ticket, actor=self.user_a, text="Teste", uploaded_files=[blocked_file])

        # Upload válido de imagem + PDF
        pdf_file = SimpleUploadedFile(
            "relatorio.pdf",
            b"%PDF-1.4\n%fake-pdf-content\n",
            content_type="application/pdf",
        )
        event = add_ticket_note(
            ticket=ticket,
            actor=self.user_a,
            text="Evidência anexada",
            uploaded_files=[_make_test_image("print1.png"), pdf_file],
        )
        attachments = list(event.attachments.order_by("id"))
        self.assertEqual(len(attachments), 2)
        self.assertTrue(attachments[0].is_image)
        self.assertFalse(attachments[1].is_image)

        img_url = reverse("tickets:attachment_serve", args=[attachments[0].id])
        pdf_url = reverse("tickets:attachment_serve", args=[attachments[1].id])

        # Usuário anônimo é redirecionado para login
        anon_resp = self.client.get(img_url)
        self.assertEqual(anon_resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), anon_resp.url)

        # Usuário autenticado acessa imagem inline e PDF como download attachment
        self.client.force_login(self.user_b)
        auth_img = self.client.get(img_url)
        self.assertEqual(auth_img.status_code, 200)
        self.assertTrue(auth_img["Content-Disposition"].startswith("inline;"))
        for closer in list(getattr(auth_img, "_resource_closers", [])):
            closer()

        auth_pdf = self.client.get(pdf_url)
        self.assertEqual(auth_pdf.status_code, 200)
        self.assertTrue(auth_pdf["Content-Disposition"].startswith("attachment;"))
        for closer in list(getattr(auth_pdf, "_resource_closers", [])):
            closer()

    def test_filters_and_custom_csv_export(self):
        t1 = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1, bdesk="BDK-100")
        t1 = assign_ticket_to_user(ticket=t1, actor=self.user_a)
        t2 = self._create_sample_ticket(actor=self.user_b, dept=self.dept_n2, bdesk="")

        # Atualiza subject para validar sanitização de CSV injection
        Ticket.objects.filter(pk=t1.pk).update(subject="=SUM(A1:A2) Queda crítica")

        # Usuário comum não vê o botão e recebe 403 nos endpoints de exportação
        self.client.force_login(self.user_a)
        dash_user_resp = self.client.get(reverse("tickets:dashboard"))
        self.assertNotContains(dash_user_resp, 'id="openExportCsvBtn"')
        self.assertEqual(self.client.get(reverse("tickets:export_csv_modal")).status_code, 403)
        self.assertEqual(self.client.get(reverse("tickets:export_csv")).status_code, 403)

        # Administrador vê o botão e exporta normalmente
        self.client.force_login(self.admin)
        dash_admin_resp = self.client.get(reverse("tickets:dashboard"))
        self.assertContains(dash_admin_resp, 'id="openExportCsvBtn"')

        # Modal de exportação mostra contagem filtrada
        modal_resp = self.client.get(
            reverse("tickets:export_csv_modal"),
            {"bdesk": "__WITH_BDESK__"},
        )
        self.assertEqual(modal_resp.status_code, 200)
        self.assertContains(modal_resp, "1</strong> chamado(s)")

        # Exporta CSV com filtros e colunas selecionadas
        csv_resp = self.client.get(
            reverse("tickets:export_csv"),
            {
                "bdesk": "__WITH_BDESK__",
                "delimiter": ";",
                "columns": ["protocol", "bdesk_ticket", "subject"],
            },
        )
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        body = csv_resp.content.decode("utf-8-sig")
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "Protocolo;Ticket Bdesk;Assunto")
        self.assertIn(t1.protocol, lines[1])
        self.assertIn("BDK-100", lines[1])
        self.assertIn("'=SUM(A1:A2) Queda crítica", lines[1])
        self.assertNotIn(t2.protocol, body)

    def test_healthz_endpoint(self):
        resp = self.client.get(reverse("healthz"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_htmx_full_ticket_lifecycle_views(self):
        self.client.force_login(self.user_a)

        # Dashboard carrega sem erros
        dash_resp = self.client.get(reverse("tickets:dashboard"))
        self.assertEqual(dash_resp.status_code, 200)

        # Modal de novo chamado carrega
        new_modal_resp = self.client.get(reverse("tickets:new_ticket_modal"))
        self.assertEqual(new_modal_resp.status_code, 200)

        # Cria chamado inválido retorna retarget para o modal de novo chamado
        invalid_resp = self.client.post(
            reverse("tickets:ticket_create"),
            {"client_code": "CLI-ERR"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(invalid_resp.status_code, 200)
        self.assertEqual(invalid_resp["HX-Retarget"], "#newTicketModalContainer")
        self.assertContains(invalid_resp, "Verifique os campos obrigatórios abaixo")

        # Cria chamado via POST HTMX
        create_resp = self.client.post(
            reverse("tickets:ticket_create"),
            {
                "client_code": "CLI-9000",
                "designator": "DES-9000",
                "bdesk_ticket": "",
                "contact_email": "noc@cliente.com.br",
                "contact_info": "Carlos",
                "solver_department": self.dept_n1.id,
                "classification": Ticket.Classification.INCIDENT,
                "priority": Ticket.Priority.HIGH,
                "subject": "Teste HTMX completo",
                "description": "Fluxo completo pelas views HTMX.",
                "contact_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(create_resp.status_code, 200)
        triggers = json.loads(create_resp["HX-Trigger-After-Settle"])
        self.assertTrue(triggers.get("closeNewTicketModal"))
        self.assertTrue(triggers.get("arkTicketsChanged"))
        ticket = Ticket.objects.get(client_code="CLI-9000")
        self.assertContains(create_resp, ticket.protocol)

        # Lista com include_kpis=1 atualiza fila, KPIs e selects dinâmicos
        list_resp = self.client.get(
            reverse("tickets:ticket_list"),
            {"include_kpis": "1"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, ticket.protocol)
        self.assertContains(list_resp, 'id="kpisContainer"')
        self.assertContains(list_resp, 'hx-swap-oob="outerHTML:#kpisContainer"')

        # Atribui chamado
        assign_resp = self.client.post(
            reverse("tickets:ticket_assign", args=[ticket.id]),
            {"active_tab": "notes"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(assign_resp.status_code, 200)
        self.assertEqual(json.loads(assign_resp["HX-Trigger-After-Settle"]), {"arkTicketsChanged": True})
        ticket.refresh_from_db()
        self.assertEqual(ticket.assignee_id, self.user_a.id)

        # Outro usuário comum (user_b) pode assumir chamado já atribuído (Opção A), mantendo o status
        self.client.force_login(self.user_b)
        takeover_resp = self.client.post(
            reverse("tickets:ticket_assign", args=[ticket.id]),
            {"active_tab": "logs"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(takeover_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.assignee_id, self.user_b.id)
        self.assertEqual(ticket.status, Ticket.Status.OPEN)
        self.assertContains(takeover_resp, "anterior: Ana Paula")

        # Volta para user_a assumir e seguir o atendimento
        self.client.force_login(self.user_a)
        self.client.post(
            reverse("tickets:ticket_assign", args=[ticket.id]),
            {"active_tab": "notes"},
            HTTP_HX_REQUEST="true",
        )

        # Altera status
        status_resp = self.client.post(
            reverse("tickets:ticket_status", args=[ticket.id]),
            {"status": Ticket.Status.IN_PROGRESS, "active_tab": "notes"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(status_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.IN_PROGRESS)

        # Salva Ticket Bdesk (e valida que outro usuário comum pode vincular o mesmo Bdesk em outro chamado - Opção B)
        bdesk_resp = self.client.post(
            reverse("tickets:ticket_bdesk", args=[ticket.id]),
            {"bdesk_ticket": "BDK-7777", "active_tab": "notes"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(bdesk_resp.status_code, 200)
        self.assertContains(bdesk_resp, "Ticket Bdesk salvo com sucesso.")

        other_ticket = self._create_sample_ticket(actor=self.user_b)
        other_ticket = assign_ticket_to_user(ticket=other_ticket, actor=self.user_b)
        self.client.force_login(self.user_b)
        dup_bdesk_resp = self.client.post(
            reverse("tickets:ticket_bdesk", args=[other_ticket.id]),
            {"bdesk_ticket": "BDK-7777", "active_tab": "notes"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(dup_bdesk_resp.status_code, 200)
        self.assertContains(dup_bdesk_resp, "Também vinculado a 1 outro(s) chamado(s).")

        # user_a inclui anotação com imagem
        self.client.force_login(self.user_a)
        note_resp = self.client.post(
            reverse("tickets:ticket_note_create", args=[ticket.id]),
            {"note_text": "Print anexado", "images": [_make_test_image("htmx.png")]},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(note_resp.status_code, 200)
        self.assertContains(note_resp, "Print anexado")

        # Transfere para N2 e reatribui para user_b
        transfer_resp = self.client.post(
            reverse("tickets:ticket_transfer", args=[ticket.id]),
            {"target_department": self.dept_n2.id, "active_tab": "logs"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(transfer_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.solver_department_id, self.dept_n2.id)
        self.assertIsNone(ticket.assignee)

        self.client.force_login(self.user_b)
        self.client.post(
            reverse("tickets:ticket_assign", args=[ticket.id]),
            {"active_tab": "notes"},
            HTTP_HX_REQUEST="true",
        )

        # Encerra chamado no N2
        closure_n2 = ClosureClassification.objects.filter(department=self.dept_n2).first()
        close_resp = self.client.post(
            reverse("tickets:ticket_close", args=[ticket.id]),
            {
                "normalization_at": "2026-12-01T11:30",
                "closure_classification": closure_n2.id,
                "active_tab": "logs",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(close_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertTrue(ticket.is_closed)
        self.assertEqual(ticket.status, Ticket.Status.DONE)

    def test_backup_sqlite_command(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            db_file = tmp_path / "test_src.sqlite3"
            backups_dir = tmp_path / "backups"

            conn = sqlite3.connect(str(db_file))
            conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, name TEXT);")
            conn.execute("INSERT INTO demo (name) VALUES ('ark');")
            conn.commit()
            conn.close()

            with override_settings(BACKUPS_DIR=backups_dir):
                out = StringIO()
                call_command("backup_sqlite", db_path=str(db_file), keep=2, stdout=out)

            generated = list(backups_dir.glob("ark-*.sqlite3"))
            self.assertEqual(len(generated), 1)
            bkp_conn = sqlite3.connect(str(generated[0]))
            rows = bkp_conn.execute("SELECT name FROM demo;").fetchall()
            bkp_conn.close()
            self.assertEqual(rows, [("ark",)])

    def test_dynamic_opening_classifications_and_department_statuses(self):
        self.client.force_login(self.user_a)

        dept_with_statuses = (
            Department.objects.filter(department_statuses__is_active=True)
            .distinct()
            .first()
        )
        self.assertIsNotNone(dept_with_statuses)

        allowed_open = get_allowed_opening_classifications(dept_with_statuses)
        self.assertTrue(len(allowed_open) >= 1)

        resp = self.client.get(
            reverse("tickets:opening_classifications_partial"),
            {"solver_department": dept_with_statuses.id},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, allowed_open[0])

        dept_specific_status = (
            DepartmentStatus.objects.filter(department=dept_with_statuses, is_active=True)
            .exclude(name__in=Ticket.UNIVERSAL_STATUSES)
            .first()
        )
        self.assertIsNotNone(dept_specific_status)
        self.assertIn(dept_specific_status.name, get_allowed_statuses_for_department(dept_with_statuses))

        ticket = self._create_sample_ticket(actor=self.user_a, dept=dept_with_statuses)
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)
        ticket = change_ticket_status(
            ticket=ticket,
            actor=self.user_a,
            new_status=dept_specific_status.name,
        )
        self.assertEqual(ticket.status, dept_specific_status.name)

        # Status exclusivo de outro departamento não permitido é recusado
        with self.assertRaises(TicketRuleError):
            change_ticket_status(
                ticket=ticket,
                actor=self.user_a,
                new_status="__STATUS_INEXISTENTE_DEPARTAMENTO__",
            )

    def test_edit_ticket_details_after_opening_and_lock_when_closed(self):
        self.client.force_login(self.user_b)
        ticket = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)

        allowed_open = get_allowed_opening_classifications(self.dept_n1)
        new_classification = allowed_open[-1] if allowed_open else "OUTROS"
        payload = {
            "client_code": "CLI-9999",
            "designator": "DES-99999",
            "contact_email": "novo.contato@alloha.com",
            "contact_info": "Mariana - (11) 98888-7777",
            "classification": new_classification,
            "active_tab": "logs",
        }

        # Sem estar atribuído, a edição é recusada ao salvar e nada muda
        refused = self.client.post(
            reverse("tickets:ticket_edit_details", args=[ticket.id]), payload, HTTP_HX_REQUEST="true"
        )
        self.assertEqual(refused.status_code, 200)
        self.assertContains(refused, "Atribua o chamado a você antes de alterar os dados do chamado.")
        ticket.refresh_from_db()
        self.assertNotEqual(ticket.client_code, "CLI-9999")
        self.assertFalse(ticket.events.filter(event_type=TicketEvent.EventType.UPDATED).exists())

        # Depois de se atribuir, a edição passa
        assign_ticket_to_user(ticket=ticket, actor=self.user_b)
        edit_resp = self.client.post(
            reverse("tickets:ticket_edit_details", args=[ticket.id]), payload, HTTP_HX_REQUEST="true"
        )
        self.assertEqual(edit_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.client_code, "CLI-9999")
        self.assertEqual(ticket.designator, "DES-99999")
        self.assertEqual(ticket.contact_email, "novo.contato@alloha.com")
        self.assertEqual(ticket.contact_info, "Mariana - (11) 98888-7777")
        self.assertEqual(ticket.classification, new_classification)
        self.assertTrue(
            ticket.events.filter(event_type=TicketEvent.EventType.UPDATED).exists()
        )

        # Após encerrar o chamado, edição de detalhes é bloqueada
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)
        closure_n1 = ClosureClassification.objects.filter(department=self.dept_n1).first()
        ticket = close_ticket(
            ticket=ticket,
            actor=self.user_a,
            normalization_at=timezone.now(),
            closure_classification=closure_n1,
        )
        with self.assertRaises(TicketRuleError):
            update_ticket_details(
                ticket=ticket,
                actor=self.admin,
                client_code="CLI-0000",
                designator="DES-00000",
                contact_email="bloqueado@alloha.com",
                contact_info="Bloqueado",
                classification=new_classification,
            )

    def test_bdesk_and_details_require_assignee_or_admin(self):
        ticket = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)
        common = dict(
            client_code="CLI-1234",
            designator=ticket.designator,
            contact_email=ticket.contact_email,
            contact_info=ticket.contact_info,
            classification=ticket.classification,
        )

        # Chamado sem responsável: usuário comum não altera Bdesk nem dados
        with self.assertRaises(TicketPermissionError):
            update_bdesk_ticket(ticket=ticket, actor=self.user_b, bdesk_ticket="BDK-1")
        with self.assertRaises(TicketPermissionError):
            update_ticket_details(ticket=ticket, actor=self.user_b, **common)

        # Atribuído a outro: continua recusado para quem não é o responsável
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)
        with self.assertRaises(TicketPermissionError):
            update_bdesk_ticket(ticket=ticket, actor=self.user_b, bdesk_ticket="BDK-1")

        # Tela: quem não é o responsável não vê o botão de edição e o Bdesk fica desabilitado
        self.client.force_login(self.user_b)
        detail = self.client.get(reverse("tickets:ticket_detail", args=[ticket.id]), HTTP_HX_REQUEST="true")
        self.assertNotContains(detail, 'id="toggleEditDetailsBtn"')
        self.assertContains(detail, 'id="editDetailsLockedHint"')

        # Admin altera mesmo sem ser o responsável
        ticket, changed = update_bdesk_ticket(ticket=ticket, actor=self.admin, bdesk_ticket="BDK-2")
        self.assertTrue(changed)
        ticket, changed = update_ticket_details(ticket=ticket, actor=self.admin, **common)
        self.assertTrue(changed)

        # O responsável altera normalmente
        ticket, changed = update_bdesk_ticket(ticket=ticket, actor=self.user_a, bdesk_ticket="BDK-3")
        self.assertTrue(changed)

    def test_soft_delete_ticket_admin_only(self):
        ticket = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)

        # Usuário comum e Gestor não podem excluir chamados
        with self.assertRaises(TicketPermissionError):
            soft_delete_ticket(ticket=ticket, actor=self.user_a)
        with self.assertRaises(TicketPermissionError):
            soft_delete_ticket(ticket=ticket, actor=self.manager)

        self.client.force_login(self.user_a)
        self.assertEqual(
            self.client.post(reverse("tickets:ticket_delete", args=[ticket.id])).status_code,
            403,
        )
        self.client.force_login(self.manager)
        self.assertEqual(
            self.client.post(reverse("tickets:ticket_delete", args=[ticket.id])).status_code,
            403,
        )

        # Administrador exclui com sucesso (soft delete)
        self.client.force_login(self.admin)
        del_resp = self.client.post(
            reverse("tickets:ticket_delete", args=[ticket.id]),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(del_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertTrue(ticket.is_deleted)
        self.assertEqual(ticket.deleted_by_id, self.admin.id)
        self.assertIsNotNone(ticket.deleted_at)
        self.assertTrue(ticket.events.filter(event_type=TicketEvent.EventType.DELETED).exists())

        # Chamado excluído some da listagem, detalhe (404) e exportação CSV
        list_resp = self.client.get(reverse("tickets:ticket_list"))
        self.assertNotContains(list_resp, ticket.protocol)
        self.assertEqual(
            self.client.get(reverse("tickets:ticket_detail", args=[ticket.id])).status_code,
            404,
        )
        csv_resp = self.client.get(
            reverse("tickets:export_csv"),
            {"delimiter": ";", "columns": ["protocol", "subject"]},
        )
        self.assertNotIn(ticket.protocol, csv_resp.content.decode("utf-8-sig"))

    def test_date_range_filter_sorting_and_open_duration(self):
        t_old = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)
        t_new = self._create_sample_ticket(actor=self.user_b, dept=self.dept_n2)

        old_dt = timezone.now() - timedelta(days=5, hours=3)
        new_dt = timezone.now() - timedelta(hours=2)
        Ticket.objects.filter(pk=t_old.pk).update(created_at=old_dt, contact_at=old_dt)
        Ticket.objects.filter(pk=t_new.pk).update(created_at=new_dt, contact_at=new_dt)

        t_old.refresh_from_db()
        self.assertIn("5d", t_old.open_duration_display)

        self.client.force_login(self.admin)

        # Filtro por data inicial / final
        only_old_date = timezone.localtime(old_dt).strftime("%Y-%m-%d")
        filtered_resp = self.client.get(
            reverse("tickets:ticket_list"),
            {"date_from": only_old_date, "date_to": only_old_date},
        )
        self.assertEqual(filtered_resp.status_code, 200)
        self.assertContains(filtered_resp, t_old.protocol)
        self.assertNotContains(filtered_resp, t_new.protocol)

        # Ordenação mais antigos primeiro vs mais recentes primeiro
        oldest_resp = self.client.get(reverse("tickets:ticket_list"), {"sort": "oldest"})
        oldest_html = oldest_resp.content.decode("utf-8")
        self.assertLess(oldest_html.index(t_old.protocol), oldest_html.index(t_new.protocol))

        newest_resp = self.client.get(reverse("tickets:ticket_list"), {"sort": "newest"})
        newest_html = newest_resp.content.decode("utf-8")
        self.assertLess(newest_html.index(t_new.protocol), newest_html.index(t_old.protocol))

        # Coluna Tempo Aberto exportada no CSV
        csv_resp = self.client.get(
            reverse("tickets:export_csv"),
            {"delimiter": ";", "columns": ["protocol", "open_duration"]},
        )
        body = csv_resp.content.decode("utf-8-sig")
        self.assertIn("Protocolo;Tempo Aberto", body)
        self.assertIn(t_old.open_duration_display, body)

    def test_overview_page_permissions_and_sla_metrics(self):
        t1 = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1)
        t1 = assign_ticket_to_user(ticket=t1, actor=self.user_a)
        closure_n1 = ClosureClassification.objects.filter(department=self.dept_n1).first()
        t1 = close_ticket(
            ticket=t1,
            actor=self.user_a,
            normalization_at=timezone.now(),
            closure_classification=closure_n1,
        )
        # Garante SLA positivo mensurável (4 horas)
        Ticket.objects.filter(pk=t1.pk).update(
            created_at=timezone.now() - timedelta(hours=4),
            contact_at=timezone.now() - timedelta(hours=4),
            closed_at=timezone.now(),
        )
        self._create_sample_ticket(actor=self.user_b, dept=self.dept_n2)

        # Usuário comum não vê botão e recebe 403
        self.client.force_login(self.user_a)
        dash_user = self.client.get(reverse("tickets:dashboard"))
        self.assertNotContains(dash_user, 'id="openOverviewBtn"')
        self.assertEqual(self.client.get(reverse("tickets:overview")).status_code, 403)

        # Gestor vê botão e acessa Visão Geral com SLA
        self.client.force_login(self.manager)
        dash_mgr = self.client.get(reverse("tickets:dashboard"))
        self.assertContains(dash_mgr, 'id="openOverviewBtn"')
        overview_mgr = self.client.get(reverse("tickets:overview"))
        self.assertEqual(overview_mgr.status_code, 200)
        self.assertContains(overview_mgr, "Visão Geral")
        self.assertContains(overview_mgr, "SUPORTE N1")

        # Administrador também acessa Visão Geral filtrando por departamento
        self.client.force_login(self.admin)
        overview_adm = self.client.get(
            reverse("tickets:overview"),
            {"department": self.dept_n1.id},
        )
        self.assertEqual(overview_adm.status_code, 200)
        self.assertContains(overview_adm, "SUPORTE N1")


class ProtocolConcurrencyTests(TransactionTestCase):
    """Testa geração concorrente de protocolo com múltiplas threads em SQLite real."""

    def test_concurrent_ticket_creation_generates_unique_sequential_protocols(self):
        user = User.objects.create_user(
            email="concorrencia@ark.com",
            name="Operador Concorrente",
            password="user123",
        )
        dept, _ = Department.objects.get_or_create(name="SUPORTE N1", defaults={"display_order": 1})

        def worker(idx: int):
            connections.close_all()
            ticket = create_ticket(
                actor=user,
                client_code=f"CLI-{idx}",
                designator=f"DES-{idx}",
                bdesk_ticket="",
                contact_email="contato@teste.com",
                contact_info="Contato",
                solver_department=dept,
                classification=Ticket.Classification.INCIDENT,
                priority=Ticket.Priority.MEDIUM,
                subject=f"Chamado concorrente {idx}",
                description="Teste de concorrência",
            )
            connections.close_all()
            return ticket.protocol

        total_threads = 10
        with ThreadPoolExecutor(max_workers=total_threads) as pool:
            protocols = list(pool.map(worker, range(total_threads)))

        self.assertEqual(len(protocols), total_threads)
        self.assertEqual(len(set(protocols)), total_threads)
        for p in protocols:
            self.assertTrue(re.match(r"^ARK-\d{8}-\d{5}$", p))


class ContingencyProtocolAndContactAtTests(TestCase):
    """Contingência GMUD: protocolo com prefixo ARK-, hora real do contato e SLA a partir dela."""

    def setUp(self):
        self.user = User.objects.create_user(email="atendente@ark.com", name="Atendente A", password="user123")
        self.other = User.objects.create_user(email="atendente.b@ark.com", name="Atendente B", password="user123")
        self.dept = Department.objects.get(name="SUPORTE N1")
        self.classification = get_allowed_opening_classifications(self.dept)[0]

    def _create(self, **kwargs):
        params = dict(
            actor=self.user,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=self.dept,
            classification=self.classification,
            priority=Ticket.Priority.MEDIUM,
            subject="Sem sinal",
            description="Cliente sem sinal.",
        )
        params.update(kwargs)
        return create_ticket(**params)

    def _form_post_data(self, contact_at):
        data = {
            "client_code": "CLI-77",
            "designator": "DES-77",
            "bdesk_ticket": "",
            "contact_email": "noc@cliente.com",
            "contact_info": "Fulano",
            "solver_department": self.dept.id,
            "classification": self.classification,
            "priority": Ticket.Priority.HIGH,
            "subject": "Queda",
            "description": "Queda total.",
        }
        if contact_at is not None:
            data["contact_at"] = contact_at
        return data

    @staticmethod
    def _local_input(dt):
        return timezone.localtime(dt).strftime("%Y-%m-%dT%H:%M")

    # ---- Prefixo do protocolo ----

    def test_protocol_has_ark_prefix_and_fits_field(self):
        t1 = self._create()
        t2 = self._create()
        date_key = timezone.localtime().strftime("%d%m%Y")
        self.assertEqual(t1.protocol, f"ARK-{date_key}-00001")
        self.assertEqual(t2.protocol, f"ARK-{date_key}-00002")
        self.assertLessEqual(len(t1.protocol), Ticket._meta.get_field("protocol").max_length)
        self.assertIn(t1.protocol, t1.events.get(event_type=TicketEvent.EventType.CREATED).message)

    def test_search_finds_ticket_by_prefixed_protocol(self):
        ticket = self._create()
        self.client.force_login(self.other)
        resp = self.client.get(reverse("tickets:ticket_list"), {"q": ticket.protocol})
        self.assertContains(resp, ticket.protocol)

    # ---- Validação do contact_at ----

    def test_contact_at_is_required_on_create_form(self):
        self.client.force_login(self.user)
        resp = self.client.post(reverse("tickets:ticket_create"), self._form_post_data(None), HTTP_HX_REQUEST="true")
        self.assertEqual(resp["HX-Retarget"], "#newTicketModalContainer")
        self.assertContains(resp, "Informe a Data/hora do contato.")
        self.assertFalse(Ticket.objects.exists())

    def test_contact_at_in_future_is_rejected_by_form_and_service(self):
        future = timezone.now() + timedelta(hours=2)
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("tickets:ticket_create"),
            self._form_post_data(self._local_input(future)),
            HTTP_HX_REQUEST="true",
        )
        self.assertContains(resp, "não pode estar no futuro")
        self.assertFalse(Ticket.objects.exists())

        with self.assertRaises(TicketRuleError):
            self._create(contact_at=future)

    def test_past_contact_at_is_saved_separately_from_registration_time(self):
        contact = (timezone.now() - timedelta(hours=3)).replace(second=0, microsecond=0)
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("tickets:ticket_create"),
            self._form_post_data(self._local_input(contact)),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        ticket = Ticket.objects.get()
        self.assertEqual(ticket.contact_at, contact)
        self.assertGreater(ticket.created_at, ticket.contact_at)
        # Protocolo destacado para o atendente repassar ao cliente
        self.assertContains(resp, 'id="justCreatedBanner"')
        self.assertContains(resp, ticket.protocol)
        # Atualização da fila vem antes de fechar o modal de abertura
        self.assertEqual(
            list(json.loads(resp["HX-Trigger-After-Settle"]).keys()),
            ["arkTicketsChanged", "closeNewTicketModal"],
        )

    def test_contact_at_defaults_to_now_when_omitted_in_service(self):
        before = timezone.now()
        ticket = self._create()
        self.assertGreaterEqual(ticket.contact_at, before)
        self.assertLessEqual(ticket.contact_at, timezone.now())

    def test_editing_contact_at_is_audited_and_cannot_pass_registration(self):
        ticket = assign_ticket_to_user(ticket=self._create(), actor=self.other)
        common = dict(
            ticket=ticket,
            actor=self.other,
            client_code=ticket.client_code,
            designator=ticket.designator,
            contact_email=ticket.contact_email,
            contact_info=ticket.contact_info,
            classification=ticket.classification,
        )
        earlier = timezone.now() - timedelta(hours=5)
        ticket, changed = update_ticket_details(**common, contact_at=earlier)
        self.assertTrue(changed)
        event = ticket.events.get(event_type=TicketEvent.EventType.UPDATED)
        self.assertIn("Data/hora do contato", event.message)
        self.assertIn("contact_at", event.metadata["changes"])
        self.assertEqual(event.actor, self.other)

        # Depois do registro (mesmo que no passado em relação a agora) é recusado
        Ticket.objects.filter(pk=ticket.pk).update(created_at=timezone.now() - timedelta(hours=2))
        ticket.refresh_from_db()
        common["ticket"] = ticket
        with self.assertRaises(TicketRuleError):
            update_ticket_details(**common, contact_at=timezone.now() - timedelta(hours=1))

        # Sem contact_at a hora atual é mantida
        _, changed = update_ticket_details(**common)
        self.assertFalse(changed)

    # ---- Cálculo de duração (SLA) ----

    def test_open_duration_counts_from_contact_at_not_registration(self):
        contact = timezone.now() - timedelta(hours=3, minutes=10)
        ticket = self._create(contact_at=contact)
        self.assertAlmostEqual(ticket.open_duration_seconds, 3 * 3600 + 600, delta=5)
        self.assertEqual(ticket.open_duration_display, "3h 10m")

    def test_closed_duration_is_contact_to_closure(self):
        contact = timezone.now() - timedelta(days=1, hours=2)
        ticket = self._create(contact_at=contact)
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user)
        closure = ClosureClassification.objects.filter(department=self.dept).first()
        ticket = close_ticket(
            ticket=ticket, actor=self.user, normalization_at=timezone.now(), closure_classification=closure
        )
        self.assertEqual(ticket.open_duration_display, "1d 2h")

    def test_date_filter_and_csv_use_contact_at(self):
        old_contact = timezone.now() - timedelta(days=3)
        t_old = self._create(contact_at=old_contact)
        t_new = self._create()
        admin = User.objects.create_superuser(email="adm@ark.com", name="Adm", password="admin123")
        self.client.force_login(admin)

        day = timezone.localtime(old_contact).strftime("%Y-%m-%d")
        resp = self.client.get(reverse("tickets:ticket_list"), {"date_from": day, "date_to": day})
        self.assertContains(resp, t_old.protocol)
        self.assertNotContains(resp, t_new.protocol)

        csv_resp = self.client.get(
            reverse("tickets:export_csv"),
            {"delimiter": ";", "columns": ["protocol", "contact_at", "created_at"]},
        )
        body = csv_resp.content.decode("utf-8-sig")
        self.assertIn("Protocolo;Data/Hora do Contato;Registrado em", body)
        self.assertIn(timezone.localtime(old_contact).strftime("%d/%m/%Y %H:%M"), body)

    # ---- Fila compartilhada ----

    def test_ticket_opened_by_one_user_appears_in_other_users_refresh(self):
        self.client.force_login(self.user)
        self.client.post(
            reverse("tickets:ticket_create"),
            self._form_post_data(self._local_input(timezone.now())),
            HTTP_HX_REQUEST="true",
        )
        ticket = Ticket.objects.get()
        self.client.force_login(self.other)
        resp = self.client.get(reverse("tickets:ticket_list"), {"include_kpis": "1", "page": "1"})
        self.assertContains(resp, ticket.protocol)
        self.assertContains(resp, 'id="kpisContainer"')
        self.assertContains(resp, 'data-page="1"')


class ZabbixIntegrationTests(TestCase):
    """Integração Zabbix: origem do chamado, ID do evento externo e usuário de sistema."""

    def setUp(self):
        self.user = User.objects.create_user(email="atendente@ark.com", name="Atendente A", password="user123")
        self.dept = Department.objects.get(name="SUPORTE N1")
        self.classification = get_allowed_opening_classifications(self.dept)[0]

    def _create(self, **kwargs):
        params = dict(
            actor=self.user,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=self.dept,
            classification=self.classification,
            priority=Ticket.Priority.MEDIUM,
            subject="Sem sinal",
            description="Cliente sem sinal.",
        )
        params.update(kwargs)
        return create_ticket(**params)

    def test_zabbix_system_user_exists_and_cannot_login(self):
        u = User.objects.get(email="zabbix@ark.local")
        self.assertEqual(u.name, "Zabbix (monitoramento)")
        self.assertFalse(u.is_active)
        self.assertFalse(u.has_usable_password())

    def test_existing_tickets_default_to_manual_source(self):
        t = self._create()
        t.refresh_from_db()
        self.assertEqual(t.source, Ticket.Source.MANUAL)
        self.assertEqual(t.external_event_id, "")

    def test_same_zabbix_event_cannot_have_two_tickets(self):
        t1 = self._create()
        t1.source = Ticket.Source.ZABBIX
        t1.external_event_id = "123"
        t1.save()
        t2 = self._create()
        t2.source = Ticket.Source.ZABBIX
        t2.external_event_id = "123"
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                t2.save()

    def test_manual_tickets_without_event_id_do_not_conflict(self):
        # A constraint só vale quando há ID de evento externo.
        t1 = self._create()
        t2 = self._create()
        self.assertEqual(t1.external_event_id, t2.external_event_id)
        self.assertEqual(t1.source, t2.source)

    # ---- Regras da integração (handle_zabbix_event) ----

    def _payload(self, **overrides):
        payload = {
            "event_id": "9001",
            "event_value": "1",
            "alert_subject": "CLI | TELEBRAS.PGU.IPD.61979.693 | 10.168.228.198 - FALHA",
            "alert_message": "Problema iniciado às 07:16:31 em 2026.12.03",
            "host_name": "CLI | TELEBRAS.PGU.IPD.61979.693",
            "host_ip": "10.168.228.198",
            "event_name": "FALHA",
            "trigger_description": "",
            "event_opdata": "",
            "event_nseverity": "4",
            "event_severity": "High",
            "event_date": "2026.12.03",
            "event_time": "07:16:31",
            "event_recovery_date": "{EVENT.RECOVERY.DATE}",
            "event_recovery_time": "{EVENT.RECOVERY.TIME}",
            "trigger_id": "555",
            "event_tags": "cliente:telebras",
            "zabbix_url": "https://zabbix.exemplo.com",
        }
        payload.update(overrides)
        return payload

    def _recovery_payload(self, **overrides):
        params = dict(
            event_value="0",
            event_recovery_date="2026.12.03",
            event_recovery_time="08:02:10",
        )
        params.update(overrides)
        return self._payload(**params)

    def _last_note(self, ticket):
        return (
            TicketEvent.objects.filter(ticket=ticket, event_type=TicketEvent.EventType.NOTE)
            .order_by("-id")
            .first()
        )

    def test_problem_creates_ticket_in_suporte_grc(self):
        r = handle_zabbix_event(self._payload())
        self.assertEqual(r.result, "created")
        t = r.ticket
        t.refresh_from_db()
        self.assertEqual(t.solver_department.name, "SUPORTE GRC")
        self.assertEqual(t.classification, "INDISPONIBILIDADE")
        self.assertEqual(t.priority, Ticket.Priority.HIGH)
        self.assertEqual(
            (t.client_code, t.designator, t.contact_info, t.contact_email),
            ("A IDENTIFICAR",) * 3 + ("",),
        )
        self.assertEqual((t.source, t.external_event_id), (Ticket.Source.ZABBIX, "9001"))
        self.assertEqual(timezone.localtime(t.contact_at).strftime("%d/%m/%Y %H:%M:%S"), "03/12/2026 07:16:31")
        self.assertEqual(t.created_by.email, "zabbix@ark.local")
        self.assertEqual(t.subject, "CLI | TELEBRAS.PGU.IPD.61979.693 | 10.168.228.198 - FALHA")
        self.assertIn("10.168.228.198", t.description)
        self.assertNotIn("{EVENT.", t.description)
        self.assertIn("--- Zabbix ---", t.description)
        self.assertIn(
            "https://zabbix.exemplo.com/tr_events.php?triggerid=555&eventid=9001", t.description
        )
        created = TicketEvent.objects.get(ticket=t, event_type=TicketEvent.EventType.CREATED)
        self.assertEqual(created.actor.email, "zabbix@ark.local")
        self.assertEqual(created.metadata["zabbix"]["event_id"], "9001")
        self.assertEqual(created.metadata["protocol"], t.protocol)

    def test_description_without_link_when_url_or_trigger_missing(self):
        r = handle_zabbix_event(self._payload(zabbix_url="", alert_message=""))
        self.assertNotIn("tr_events.php", r.ticket.description)
        # Sem alert_message, a descrição começa pelo nome do evento.
        self.assertTrue(r.ticket.description.startswith("FALHA"))

    def test_description_includes_trigger_description_when_present(self):
        r = handle_zabbix_event(self._payload(trigger_description="Perda de ICMP por 3 minutos"))
        self.assertIn("Descrição do trigger: Perda de ICMP por 3 minutos", r.ticket.description)
        r2 = handle_zabbix_event(self._payload(event_id="9002"))
        self.assertNotIn("Descrição do trigger", r2.ticket.description)

    def test_clean_empties_only_unexpanded_macros(self):
        self.assertEqual(zabbix._clean("{EVENT.RECOVERY.DATE}"), "")
        self.assertEqual(zabbix._clean("{$ZABBIX.URL}"), "")
        self.assertEqual(zabbix._clean("  {EVENT.ID}  "), "")
        # Texto livre entre chaves (ex.: JSON na mensagem) é preservado.
        self.assertEqual(zabbix._clean('{"status": "down"}'), '{"status": "down"}')
        self.assertEqual(zabbix._clean("{json qualquer}"), "{json qualquer}")

    def test_alert_message_with_braces_is_kept_in_description(self):
        r = handle_zabbix_event(self._payload(alert_message='{"porta": "ge-0/0/1", "status": "down"}'))
        self.assertTrue(r.ticket.description.startswith('{"porta": "ge-0/0/1", "status": "down"}'))

    def test_severity_mapping(self):
        cases = {
            "5": Ticket.Priority.HIGH,
            "4": Ticket.Priority.HIGH,
            "3": Ticket.Priority.MEDIUM,
            "2": Ticket.Priority.LOW,
            "1": Ticket.Priority.LOW,
            "0": Ticket.Priority.LOW,
            "": Ticket.Priority.MEDIUM,
            "x": Ticket.Priority.MEDIUM,
            None: Ticket.Priority.MEDIUM,
            "{EVENT.NSEVERITY}": Ticket.Priority.MEDIUM,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(priority_from_severity(raw), expected)

    def test_subject_falls_back_and_is_truncated(self):
        r = handle_zabbix_event(self._payload(alert_subject=""))
        # host_name real já traz o prefixo "CLI | ": não duplica.
        self.assertEqual(r.ticket.subject, "CLI | TELEBRAS.PGU.IPD.61979.693 | 10.168.228.198 - FALHA")
        r_lower = handle_zabbix_event(
            self._payload(event_id="9003", alert_subject="", host_name="  cli | HOST.MINUSCULO")
        )
        self.assertEqual(r_lower.ticket.subject, "cli | HOST.MINUSCULO | 10.168.228.198 - FALHA")
        r_plain = handle_zabbix_event(self._payload(event_id="9004", alert_subject="", host_name="HOST.SEM.PREFIXO"))
        self.assertEqual(r_plain.ticket.subject, "CLI | HOST.SEM.PREFIXO | 10.168.228.198 - FALHA")
        r2 = handle_zabbix_event(self._payload(event_id="9002", alert_subject="A" * 300))
        r2.ticket.refresh_from_db()
        self.assertEqual(len(r2.ticket.subject), 200)

    def test_future_or_unparseable_event_time_uses_now(self):
        future = timezone.localtime() + timedelta(days=2)
        cases = [
            ("9101", future.strftime("%Y.%m.%d"), future.strftime("%H:%M:%S")),
            ("9102", "{EVENT.DATE}", "{EVENT.TIME}"),
            ("9103", "03/12/2026", "lixo"),
            ("9104", "", ""),
        ]
        for event_id, date_str, time_str in cases:
            with self.subTest(event_id=event_id):
                before = timezone.now()
                r = handle_zabbix_event(self._payload(event_id=event_id, event_date=date_str, event_time=time_str))
                after = timezone.now()
                self.assertEqual(r.result, "created")
                self.assertGreaterEqual(r.ticket.contact_at, before)
                self.assertLessEqual(r.ticket.contact_at, after)

    def test_parse_zabbix_datetime(self):
        dt = parse_zabbix_datetime("2026.12.03", "07:16:31")
        self.assertTrue(timezone.is_aware(dt))
        self.assertEqual(timezone.localtime(dt).strftime("%d/%m/%Y %H:%M:%S"), "03/12/2026 07:16:31")
        self.assertIsNone(parse_zabbix_datetime("{EVENT.DATE}", "07:16:31"))
        self.assertIsNone(parse_zabbix_datetime("", ""))
        self.assertIsNone(parse_zabbix_datetime("2026.13.40", "07:16:31"))

    def test_repeated_problem_returns_duplicate(self):
        first = handle_zabbix_event(self._payload())
        second = handle_zabbix_event(self._payload())
        self.assertEqual(second.result, "duplicate")
        self.assertEqual(second.ticket.pk, first.ticket.pk)
        self.assertEqual(Ticket.objects.count(), 1)

    def test_concurrent_duplicate_integrity_error_returns_duplicate(self):
        # Simula a corrida: a busca inicial não acha o evento, mas outro POST já gravou
        # o chamado. A constraint única dispara de verdade no UPDATE; o savepoint desfaz
        # o chamado recém-criado e o handler devolve o chamado concorrente.
        competitor = self._create()
        Ticket.objects.filter(pk=competitor.pk).update(source=Ticket.Source.ZABBIX, external_event_id="9001")
        with mock.patch.object(zabbix, "_find_event_ticket", side_effect=[None, competitor]) as find:
            r = handle_zabbix_event(self._payload())
        self.assertEqual(r.result, "duplicate")
        self.assertEqual(r.ticket.pk, competitor.pk)
        self.assertEqual(find.call_count, 2)
        self.assertEqual(Ticket.objects.count(), 1)

    def test_integrity_error_from_create_ticket_returns_duplicate(self):
        competitor = self._create()
        Ticket.objects.filter(pk=competitor.pk).update(source=Ticket.Source.ZABBIX, external_event_id="9001")
        with mock.patch.object(zabbix, "_find_event_ticket", side_effect=[None, competitor]), mock.patch(
            "apps.tickets.zabbix.create_ticket", side_effect=IntegrityError("unique")
        ):
            r = handle_zabbix_event(self._payload())
        self.assertEqual(r.result, "duplicate")
        self.assertEqual(r.ticket.pk, competitor.pk)

    def test_recovery_adds_note_even_without_assignee(self):
        created = handle_zabbix_event(self._payload())
        self.assertIsNone(created.ticket.assignee_id)
        r = handle_zabbix_event(self._recovery_payload())
        self.assertEqual(r.result, "note_added")
        self.assertEqual(r.ticket.pk, created.ticket.pk)
        note = self._last_note(created.ticket)
        self.assertEqual(note.actor.email, "zabbix@ark.local")
        self.assertEqual(note.actor_name, "Zabbix (monitoramento)")
        self.assertEqual(note.message, "Problema resolvido pelo monitoramento em 03/12/2026 08:02:10.")
        self.assertTrue(note.metadata["zabbix_recovery"])
        self.assertTrue(note.metadata["system"])
        self.assertEqual(note.metadata["event_id"], "9001")

    def test_recovery_sets_monitoring_resolved_at_without_changing_status(self):
        created = handle_zabbix_event(self._payload())
        self.assertIsNone(created.ticket.monitoring_resolved_at)
        r = handle_zabbix_event(self._recovery_payload())
        r.ticket.refresh_from_db()
        local = timezone.localtime(r.ticket.monitoring_resolved_at)
        self.assertEqual(local.strftime("%d/%m/%Y %H:%M:%S"), "03/12/2026 08:02:10")
        self.assertEqual(r.ticket.status, created.ticket.status)
        self.assertFalse(r.ticket.is_closed)

        # Reenvio da recuperação (outro horário) não altera a hora já gravada
        handle_zabbix_event(self._recovery_payload(event_recovery_time="09:30:00"))
        r.ticket.refresh_from_db()
        self.assertEqual(timezone.localtime(r.ticket.monitoring_resolved_at), local)

    def test_migration_backfills_monitoring_resolved_at_from_note(self):
        import importlib

        from django.apps import apps as django_apps

        created = handle_zabbix_event(self._payload())
        handle_zabbix_event(self._recovery_payload())
        Ticket.objects.filter(pk=created.ticket.pk).update(monitoring_resolved_at=None)
        manual = self._create()

        migration = importlib.import_module("apps.tickets.migrations.0007_ticket_monitoring_resolved_at")
        migration.backfill_monitoring_resolved_at(django_apps, None)

        created.ticket.refresh_from_db()
        manual.refresh_from_db()
        self.assertEqual(
            timezone.localtime(created.ticket.monitoring_resolved_at).strftime("%d/%m/%Y %H:%M:%S"),
            "03/12/2026 08:02:10",
        )
        self.assertIsNone(manual.monitoring_resolved_at)

    def test_recovery_on_closed_ticket_still_adds_note(self):
        created = handle_zabbix_event(self._payload())
        Ticket.objects.filter(pk=created.ticket.pk).update(is_closed=True, status=Ticket.Status.DONE)
        r = handle_zabbix_event(self._recovery_payload())
        self.assertEqual(r.result, "note_added")
        self.assertIsNotNone(self._last_note(created.ticket))

    def test_recovery_on_deleted_ticket_still_adds_note(self):
        created = handle_zabbix_event(self._payload())
        Ticket.objects.filter(pk=created.ticket.pk).update(is_deleted=True, deleted_at=timezone.now())
        r = handle_zabbix_event(self._recovery_payload())
        self.assertEqual(r.result, "note_added")

    def test_recovery_without_recovery_time_uses_now(self):
        handle_zabbix_event(self._payload())
        r = handle_zabbix_event(
            self._recovery_payload(event_recovery_date="{EVENT.RECOVERY.DATE}", event_recovery_time="")
        )
        self.assertEqual(r.result, "note_added")
        self.assertTrue(self._last_note(r.ticket).message.startswith("Problema resolvido pelo monitoramento em "))

    def test_repeated_recovery_returns_duplicate(self):
        created = handle_zabbix_event(self._payload())
        handle_zabbix_event(self._recovery_payload())
        r = handle_zabbix_event(self._recovery_payload())
        self.assertEqual(r.result, "duplicate")
        self.assertEqual(
            TicketEvent.objects.filter(ticket=created.ticket, event_type=TicketEvent.EventType.NOTE).count(), 1
        )

    def test_recovery_locks_ticket_row_before_checking_note(self):
        created = handle_zabbix_event(self._payload())
        with mock.patch.object(
            zabbix.Ticket.objects, "select_for_update", wraps=zabbix.Ticket.objects.select_for_update
        ) as sfu:
            r = handle_zabbix_event(self._recovery_payload())
        self.assertEqual(r.result, "note_added")
        self.assertEqual(r.ticket.pk, created.ticket.pk)
        sfu.assert_called()

    def test_recovery_without_ticket_is_ignored(self):
        r = handle_zabbix_event(self._recovery_payload(event_id="404"))
        self.assertEqual(r.result, "ignored")
        self.assertIsNone(r.ticket)
        self.assertEqual(r.reason, "evento sem chamado no ARK")

    def test_invalid_payload_raises(self):
        for bad in (
            self._payload(event_id=""),
            self._payload(event_id="{EVENT.ID}"),
            {k: v for k, v in self._payload().items() if k != "event_id"},
            self._payload(event_value="7"),
            self._payload(event_value=""),
        ):
            with self.subTest(bad=bad.get("event_id"), value=bad.get("event_value")):
                with self.assertRaises(ZabbixPayloadError):
                    handle_zabbix_event(bad)
        self.assertEqual(Ticket.objects.count(), 0)

    def test_add_system_note_ignores_assignee_and_closed_rules(self):
        t = self._create()
        Ticket.objects.filter(pk=t.pk).update(is_closed=True)
        zabbix_user = get_zabbix_user()
        event = add_system_note(ticket=t, actor=zabbix_user, text="Nota de sistema.", metadata={"x": 1})
        self.assertEqual(event.event_type, TicketEvent.EventType.NOTE)
        self.assertEqual(event.actor_name, "Zabbix (monitoramento)")
        self.assertEqual(event.message, "Nota de sistema.")
        self.assertEqual(event.metadata, {"x": 1, "system": True})


@override_settings(ARK_ZABBIX_TOKEN="tok")
class ZabbixWebhookViewTests(TestCase):
    """Rota HTTP POST /api/integracoes/zabbix/."""

    def setUp(self):
        self.url = reverse("tickets:zabbix_webhook")

    def _payload(self, **overrides):
        payload = {
            "event_id": "7001",
            "event_value": "1",
            "alert_subject": "CLI | TELEBRAS.PGU.IPD.61979.693 | 10.168.228.198 - FALHA",
            "alert_message": "Problema iniciado",
            "host_name": "CLI | TELEBRAS.PGU.IPD.61979.693",
            "host_ip": "10.168.228.198",
            "event_name": "FALHA",
            "event_nseverity": "4",
            "event_date": "2026.12.03",
            "event_time": "07:16:31",
        }
        payload.update(overrides)
        return payload

    def _post(self, payload=None, token="tok", raw=None):
        extra = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token is not None else {}
        data = raw if raw is not None else json.dumps(payload if payload is not None else self._payload())
        return self.client.post(self.url, data=data, content_type="application/json", **extra)

    def test_url(self):
        self.assertEqual(self.url, "/api/integracoes/zabbix/")

    @override_settings(ARK_ZABBIX_TOKEN="")
    def test_disabled_when_token_not_configured(self):
        resp = self._post(token="")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json(), {"error": "integração Zabbix desativada"})
        self.assertEqual(Ticket.objects.count(), 0)

    def test_rejects_missing_or_wrong_token(self):
        # assertLogs também mantém a saída dos testes limpa (o aviso de token é esperado).
        with self.assertLogs("apps.tickets.views", level="WARNING") as logs:
            for token in (None, "x", ""):
                with self.subTest(token=token):
                    resp = self._post(token=token)
                    self.assertEqual(resp.status_code, 401)
                    self.assertIn("error", resp.json())
            resp = self.client.post(
                self.url, data=json.dumps(self._payload()), content_type="application/json", HTTP_AUTHORIZATION="tok"
            )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(len(logs.output), 4)
        self.assertEqual(Ticket.objects.count(), 0)

    def test_rejects_get(self):
        resp = self.client.get(self.url, HTTP_AUTHORIZATION="Bearer tok")
        self.assertEqual(resp.status_code, 405)

    def test_bad_json_returns_400(self):
        for raw in ("não é json", "[1, 2]", '"texto"'):
            with self.subTest(raw=raw):
                resp = self._post(raw=raw)
                self.assertEqual(resp.status_code, 400)
                self.assertIn("error", resp.json())
        self.assertEqual(Ticket.objects.count(), 0)

    def test_invalid_payload_returns_400_with_message(self):
        resp = self._post(self._payload(event_value="7"))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "event_value deve ser 1 (problema) ou 0 (recuperação).")

    def test_problem_returns_201_with_protocol(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["result"], "created")
        self.assertTrue(body["protocol"].startswith("ARK-"))
        ticket = Ticket.objects.get()
        self.assertEqual(body["protocol"], ticket.protocol)
        self.assertEqual(body["ticket_id"], ticket.pk)

    def test_duplicate_and_recovery_return_200(self):
        first = self._post().json()
        resp = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["result"], "duplicate")
        self.assertEqual(resp.json()["protocol"], first["protocol"])
        resp = self._post(self._payload(event_value="0"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["result"], "note_added")
        resp = self._post(self._payload(event_value="0"))
        self.assertEqual(resp.json()["result"], "duplicate")
        self.assertEqual(Ticket.objects.count(), 1)

    def test_recovery_without_ticket_returns_200_ignored(self):
        resp = self._post(self._payload(event_id="404", event_value="0"))
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["result"], "ignored")
        self.assertIsNone(body["protocol"])
        self.assertEqual(body["reason"], "evento sem chamado no ARK")

    def test_missing_integration_config_returns_500_json(self):
        Department.objects.filter(name="SUPORTE GRC").update(name="SUPORTE GRC (renomeado)")
        with self.assertLogs("apps.tickets.views", level="ERROR"):
            resp = self._post()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json(), {"error": "configuração da integração ausente"})
        self.assertEqual(Ticket.objects.count(), 0)

    def test_missing_zabbix_user_returns_500_json(self):
        User.objects.filter(email="zabbix@ark.local").delete()
        with self.assertLogs("apps.tickets.views", level="ERROR"):
            resp = self._post()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json(), {"error": "configuração da integração ausente"})

    @override_settings(ARK_ZABBIX_TOKEN="segredo-zbx-123")
    def test_logs_result_without_token(self):
        with self.assertLogs("apps.tickets.views", level="INFO") as logs:
            self._post(self._payload(token="segredo-zbx-123"), token="segredo-zbx-123")
            self._post(token="errado")
        joined = "\n".join(logs.output)
        self.assertIn("7001", joined)
        self.assertIn("created", joined)
        self.assertNotIn("segredo-zbx-123", joined)
        self.assertNotIn("errado", joined)

    def test_log_strips_control_chars_from_event_id(self):
        with self.assertLogs("apps.tickets.views", level="INFO") as logs:
            resp = self._post(self._payload(event_id="77\r\nWebhook Zabbix: FALSO\x1b[31m"))
        self.assertEqual(resp.status_code, 201)
        line = next(m for m in logs.output if "result=" in m)
        self.assertNotIn("\r", line)
        self.assertNotIn("\n", line)
        self.assertNotIn("\x1b", line)
        self.assertIn("event_id=77", line)

    def test_log_truncates_event_id_to_64_chars(self):
        with self.assertLogs("apps.tickets.views", level="INFO") as logs:
            self._post(self._payload(event_id="9" * 64))
        line = next(m for m in logs.output if "result=" in m)
        self.assertIn("event_id=" + "9" * 64 + " ", line)

    def test_zabbix_badge_in_list_and_detail(self):
        zabbix_id = self._post().json()["ticket_id"]
        admin = User.objects.create_superuser(email="adm@ark.com", name="Admin", password="admin123")
        dept = Department.objects.get(name="SUPORTE N1")
        manual = create_ticket(
            actor=admin,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=dept,
            classification=get_allowed_opening_classifications(dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject="Sem sinal",
            description="Cliente sem sinal.",
        )
        self.client.force_login(admin)
        resp = self.client.get(reverse("tickets:ticket_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, manual.protocol)
        self.assertContains(resp, 'data-source-badge="zabbix"', count=1)
        resp = self.client.get(reverse("tickets:ticket_detail", args=[zabbix_id]))
        self.assertContains(resp, 'data-source-badge="zabbix"')
        resp = self.client.get(reverse("tickets:ticket_detail", args=[manual.pk]))
        self.assertNotContains(resp, 'data-source-badge="zabbix"')

    def test_zabbix_badge_turns_green_after_recovery(self):
        zabbix_id = self._post().json()["ticket_id"]
        admin = User.objects.create_superuser(email="adm@ark.com", name="Admin", password="admin123")
        self.client.force_login(admin)

        # Queda: selo vermelho com seta para baixo
        resp = self.client.get(reverse("tickets:ticket_list"))
        self.assertContains(resp, 'data-zabbix-state="problem"', count=1)
        self.assertContains(resp, "Ainda sem normalização no monitoramento")
        self.assertNotContains(resp, 'data-zabbix-state="resolved"')

        # Recuperação: selo verde com seta para cima e hora no tooltip, na fila e no detalhe
        self._post(self._payload(event_value="0", event_recovery_date="2026.12.03", event_recovery_time="08:02:10"))
        resp = self.client.get(reverse("tickets:ticket_list"))
        self.assertContains(resp, 'data-zabbix-state="resolved"', count=1)
        self.assertContains(resp, "Normalizado no Zabbix em 03/12/2026 08:02")
        self.assertNotContains(resp, 'data-zabbix-state="problem"')
        resp = self.client.get(reverse("tickets:ticket_detail", args=[zabbix_id]))
        self.assertContains(resp, 'data-zabbix-state="resolved"')

    def test_created_ticket_shows_in_queue_for_logged_user(self):
        protocol = self._post().json()["protocol"]
        User.objects.create_user(email="comum@ark.com", name="Usuário Comum", password="user123")
        self.client.login(email="comum@ark.com", password="user123")
        resp = self.client.get(reverse("tickets:ticket_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, protocol)


class MultiValueFilterTests(TestCase):
    """Filtros de seleção múltipla: OU dentro da chave, E entre chaves."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            email="admin.multi@ark.com", name="Admin Multi", password="admin123"
        )
        self.other = User.objects.create_user(
            email="outro.multi@ark.com", name="Outro Multi", password="user123"
        )
        self.dept_a = Department.objects.get(name="SUPORTE N1")
        self.dept_b = Department.objects.get(name="SUPORTE GRC")
        self.dept_c = Department.objects.get(name="SUPORTE GRC ISP")
        self.client.force_login(self.admin)

    def _create(self, dept, priority=Ticket.Priority.MEDIUM, subject="Chamado"):
        return create_ticket(
            actor=self.admin,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=dept,
            classification=Ticket.Classification.INCIDENT,
            priority=priority,
            subject=subject,
            description="Descrição.",
        )

    def _list(self, params):
        resp = self.client.get(reverse("tickets:ticket_list"), params)
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_two_departments_are_ored(self):
        ta = self._create(self.dept_a)
        tb = self._create(self.dept_b)
        tc = self._create(self.dept_c)
        resp = self._list({"solver_department": [str(self.dept_a.id), str(self.dept_b.id)]})
        self.assertContains(resp, ta.protocol)
        self.assertContains(resp, tb.protocol)
        self.assertNotContains(resp, tc.protocol)

    def test_filters_are_anded_across_keys(self):
        ta_high = self._create(self.dept_a, priority=Ticket.Priority.HIGH)
        ta_low = self._create(self.dept_a, priority=Ticket.Priority.LOW)
        tb_high = self._create(self.dept_b, priority=Ticket.Priority.HIGH)
        tc_high = self._create(self.dept_c, priority=Ticket.Priority.HIGH)
        resp = self._list(
            {
                "solver_department": [str(self.dept_a.id), str(self.dept_b.id)],
                "priority": Ticket.Priority.HIGH,
            }
        )
        self.assertContains(resp, ta_high.protocol)
        self.assertContains(resp, tb_high.protocol)
        self.assertNotContains(resp, ta_low.protocol)
        self.assertNotContains(resp, tc_high.protocol)

    def test_status_group_combined_with_specific(self):
        t_open = self._create(self.dept_a)
        t_wait = self._create(self.dept_a)
        t_prog = self._create(self.dept_a)
        Ticket.objects.filter(pk=t_wait.pk).update(status="EM ESPERA |PENDENTE CLIENTE")
        Ticket.objects.filter(pk=t_prog.pk).update(status=Ticket.Status.IN_PROGRESS)
        resp = self._list({"status": ["__GROUP_OPEN__", "EM ESPERA |PENDENTE CLIENTE"]})
        self.assertContains(resp, t_open.protocol)
        self.assertContains(resp, t_wait.protocol)
        self.assertNotContains(resp, t_prog.protocol)

    def test_assignee_me_and_unassigned_together(self):
        t_mine = self._create(self.dept_a)
        t_free = self._create(self.dept_a)
        t_other = self._create(self.dept_a)
        Ticket.objects.filter(pk=t_mine.pk).update(assignee=self.admin)
        Ticket.objects.filter(pk=t_other.pk).update(assignee=self.other)
        resp = self._list({"assignee": ["__ME__", "__UNASSIGNED__"]})
        self.assertContains(resp, t_mine.protocol)
        self.assertContains(resp, t_free.protocol)
        self.assertNotContains(resp, t_other.protocol)

    def test_legacy_single_value_and_ALL_still_work(self):
        t_open = self._create(self.dept_a)
        t_done = self._create(self.dept_a)
        Ticket.objects.filter(pk=t_done.pk).update(status=Ticket.Status.DONE)
        resp = self._list({"status": Ticket.Status.OPEN})
        self.assertContains(resp, t_open.protocol)
        self.assertNotContains(resp, t_done.protocol)
        resp = self._list({"status": "ALL"})
        self.assertContains(resp, t_open.protocol)
        self.assertContains(resp, t_done.protocol)
        self.assertEqual(resp.context["filter_state"]["status"], [])

    def test_pagination_querystring_keeps_all_values(self):
        from .views import PAGE_SIZE

        for i in range(PAGE_SIZE + 1):
            self._create(self.dept_a if i % 2 else self.dept_b)
        resp = self._list({"solver_department": [str(self.dept_a.id), str(self.dept_b.id)]})
        qs = resp.context["filter_querystring"]
        self.assertIn(f"solver_department={self.dept_a.id}", qs)
        self.assertIn(f"solver_department={self.dept_b.id}", qs)
        self.assertNotIn("ALL", qs)
        self.assertTrue(resp.context["page_obj"].has_next())
        self.assertEqual(
            resp.context["filter_state"]["solver_department"],
            [str(self.dept_a.id), str(self.dept_b.id)],
        )

    def test_csv_export_respects_multi_department(self):
        ta = self._create(self.dept_a)
        tb = self._create(self.dept_b)
        tc = self._create(self.dept_c)
        resp = self.client.get(
            reverse("tickets:export_csv"),
            {
                "delimiter": ";",
                "columns": ["protocol"],
                "solver_department": [str(self.dept_a.id), str(self.dept_b.id)],
            },
        )
        body = resp.content.decode("utf-8-sig")
        self.assertIn(ta.protocol, body)
        self.assertIn(tb.protocol, body)
        self.assertNotIn(tc.protocol, body)

        modal = self.client.get(
            reverse("tickets:export_csv_modal"),
            {"solver_department": [str(self.dept_a.id), str(self.dept_b.id)]},
        )
        html = modal.content.decode("utf-8")
        self.assertIn(f'name="solver_department" value="{self.dept_a.id}"', html)
        self.assertIn(f'name="solver_department" value="{self.dept_b.id}"', html)
        self.assertNotIn('name="status" value=', html)

    def test_oob_assignee_select_keeps_checked_values(self):
        t = self._create(self.dept_a)
        Ticket.objects.filter(pk=t.pk).update(assignee=self.admin)
        resp = self._list(
            {"include_kpis": "1", "assignee": ["__ME__", "__UNASSIGNED__"]}
        )
        html = resp.content.decode("utf-8")
        self.assertIn('hx-swap-oob="outerHTML:#assigneeFilter"', html)
        self.assertEqual(
            self._checked_values(html, "assignee"), {"__ME__", "__UNASSIGNED__"}
        )
        self.assertIn("2 selecionados", html)

    # --- Componente de seleção múltipla (multi_select_filter.html) ---

    def _checkboxes(self, html, name):
        """Lista (valor, marcado) dos checkboxes de um campo, na ordem do HTML."""
        result = []
        for tag in re.findall(r"<input\b[^>]*>", html, re.S):
            if f'name="{name}"' in tag and 'type="checkbox"' in tag:
                value = re.search(r'value="([^"]*)"', tag).group(1)
                result.append((value, bool(re.search(r"\schecked\b", tag))))
        return result

    def _checked_values(self, html, name):
        """Valores dos checkboxes marcados de um campo no HTML renderizado."""
        return {value for value, checked in self._checkboxes(html, name) if checked}

    def _multi_label(self, html, field_id):
        m = re.search(
            r'id="%s".*?<span class="ark-multi-label[^"]*">(.*?)</span>' % field_id, html, re.S
        )
        self.assertIsNotNone(m, field_id)
        return m.group(1).strip()

    def _dashboard(self, params=None):
        resp = self.client.get(reverse("tickets:dashboard"), params or {})
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode("utf-8")

    def test_dashboard_renders_multi_select_components(self):
        html = self._dashboard()
        for field_id, name in (
            ("statusFilter", "status"),
            ("priorityFilter", "priority"),
            ("solverDeptFilter", "solver_department"),
            ("classificationFilter", "classification"),
            ("assigneeFilter", "assignee"),
        ):
            self.assertRegex(html, r'id="%s"\s+class="ark-multi' % field_id)
            self.assertTrue(self._checkboxes(html, name), name)
            self.assertEqual(self._checked_values(html, name), set())
        # Sem filtro: o botão mostra o rótulo "todos"
        self.assertEqual(self._multi_label(html, "statusFilter"), "Todos os status")
        self.assertEqual(self._multi_label(html, "solverDeptFilter"), "Todos os departamentos")
        self.assertEqual(self._multi_label(html, "assigneeFilter"), "Todos os responsáveis")
        # Nenhum <select> antigo para esses filtros e nenhuma opção "ALL"
        self.assertNotRegex(html, r'<select[^>]*id="(statusFilter|priorityFilter|solverDeptFilter|classificationFilter|assigneeFilter)"')
        # Status: os três grupos primeiro, depois os status específicos; sem "ALL"
        status_values = [v for v, _ in self._checkboxes(html, "status")]
        self.assertEqual(
            status_values[:3], ["__GROUP_OPEN__", "__GROUP_PROGRESS__", "__GROUP_DONE__"]
        )
        self.assertIn(Ticket.Status.OPEN, status_values[3:])
        self.assertNotIn("ALL", status_values)
        # Responsável: "a mim" e "não atribuídos" antes dos usuários
        assignee_values = [v for v, _ in self._checkboxes(html, "assignee")]
        self.assertEqual(assignee_values[:2], ["__ME__", "__UNASSIGNED__"])
        # Departamentos por id
        dept_values = [v for v, _ in self._checkboxes(html, "solver_department")]
        self.assertIn(str(self.dept_a.id), dept_values)

    def test_dashboard_multi_select_two_checked_shows_count(self):
        html = self._dashboard({"status": ["__GROUP_OPEN__", Ticket.Status.DONE]})
        self.assertEqual(
            self._checked_values(html, "status"), {"__GROUP_OPEN__", Ticket.Status.DONE}
        )
        self.assertEqual(self._multi_label(html, "statusFilter"), "2 selecionados")

    def test_dashboard_multi_select_single_checked_shows_its_label(self):
        html = self._dashboard({"status": "__GROUP_PROGRESS__"})
        self.assertEqual(self._checked_values(html, "status"), {"__GROUP_PROGRESS__"})
        self.assertEqual(self._multi_label(html, "statusFilter"), "Em Andamento (todos)")

        html = self._dashboard({"solver_department": str(self.dept_b.id)})
        self.assertEqual(self._checked_values(html, "solver_department"), {str(self.dept_b.id)})
        self.assertEqual(self._multi_label(html, "solverDeptFilter"), self.dept_b.name)

    def test_dashboard_multi_select_ALL_means_no_checkbox(self):
        html = self._dashboard({"priority": "ALL"})
        self.assertEqual(self._checked_values(html, "priority"), set())
        self.assertEqual(self._multi_label(html, "priorityFilter"), "Todas as prioridades")

    def test_kpi_cards_have_no_own_request(self):
        # Os cartões de KPI só sincronizam o filtro de Status (ark.js) e consultam pelo form.
        html = self._dashboard()
        kpis = html[html.index('id="kpisContainer"'):]
        kpis = kpis[: kpis.index("</section>")]
        self.assertIn('data-filter-status="__GROUP_OPEN__"', kpis)
        self.assertNotIn("hx-get=", kpis)


class OverviewFilterTests(TestCase):
    """Visão Geral: vários departamentos, status e tempo em aberto."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            email="admin.overview@ark.com", name="Admin Overview", password="admin123"
        )
        self.manager = User.objects.create_user(
            email="gestor.overview@ark.com",
            name="Gestor Overview",
            password="user123",
            role=User.Role.MANAGER,
        )
        self.dept_a = Department.objects.get(name="SUPORTE N1")
        self.dept_b = Department.objects.get(name="SUPORTE GRC")
        self.dept_c = Department.objects.get(name="SUPORTE GRC ISP")

    def _create(self, dept, *, contact_ago=None, closed_after=None):
        """Cria um chamado; contact_ago ajusta o contato; closed_after encerra após esse intervalo."""
        ticket = create_ticket(
            actor=self.admin,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=dept,
            classification=Ticket.Classification.INCIDENT,
            priority=Ticket.Priority.MEDIUM,
            subject="Chamado",
            description="Descrição.",
        )
        updates = {}
        now = timezone.now()
        if contact_ago is not None:
            updates["contact_at"] = now - contact_ago
            updates["created_at"] = now - contact_ago
        if closed_after is not None:
            updates["is_closed"] = True
            updates["status"] = Ticket.Status.DONE
            updates["closed_at"] = updates.get("contact_at", ticket.contact_at) + closed_after
        if updates:
            Ticket.objects.filter(pk=ticket.pk).update(**updates)
            ticket.refresh_from_db()
        return ticket

    def test_two_departments_breakdown_by_department(self):
        self._create(self.dept_a)
        self._create(self.dept_b)
        self._create(self.dept_c)
        data = build_overview_analytics(department_ids=[self.dept_a.id, self.dept_b.id])
        names = {row["name"] for row in data["department_rows"]}
        self.assertEqual(names, {self.dept_a.name, self.dept_b.name})
        self.assertIsNone(data["single_department"])
        self.assertEqual(
            {d.id for d in data["selected_departments"]}, {self.dept_a.id, self.dept_b.id}
        )
        self.assertEqual(data["total"], 2)

    def test_one_department_breakdown_by_classification(self):
        self._create(self.dept_a)
        self._create(self.dept_b)
        data = build_overview_analytics(department_ids=[self.dept_a.id])
        self.assertEqual(data["single_department"], self.dept_a)
        self.assertEqual(data["total"], 1)
        self.assertEqual(len(data["classification_rows"]), 1)

    def test_status_filter(self):
        self._create(self.dept_a)
        self._create(self.dept_a, contact_ago=timedelta(hours=2), closed_after=timedelta(hours=1))
        self._create(self.dept_b, contact_ago=timedelta(hours=3), closed_after=timedelta(hours=1))
        data = build_overview_analytics(statuses=["__GROUP_DONE__"])
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["total"], data["closed_total"])
        self.assertEqual(data["statuses"], ["__GROUP_DONE__"])

    def test_open_age_over_2h(self):
        old_open = self._create(self.dept_a, contact_ago=timedelta(hours=3))
        self._create(self.dept_a, contact_ago=timedelta(hours=1))
        long_closed = self._create(
            self.dept_a, contact_ago=timedelta(hours=10), closed_after=timedelta(hours=5)
        )
        self._create(self.dept_a, contact_ago=timedelta(hours=10), closed_after=timedelta(minutes=30))
        data = build_overview_analytics(open_age="2h")
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["open_count"], 1)
        self.assertEqual(data["closed_total"], 1)
        self.assertEqual(data["open_age"], "2h")
        self.assertTrue(old_open.open_duration_seconds > 7200)
        self.assertTrue(long_closed.open_duration_seconds > 7200)

    def test_open_age_45m_boundary(self):
        # Contato→encerramento de exatamente 45 min não entra (comparação estrita).
        self._create(self.dept_a, contact_ago=timedelta(hours=2), closed_after=timedelta(minutes=45))
        self._create(
            self.dept_a, contact_ago=timedelta(hours=2), closed_after=timedelta(minutes=45, seconds=1)
        )
        data = build_overview_analytics(open_age="45m")
        self.assertEqual(data["total"], 1)

    def test_unknown_open_age_is_ignored(self):
        self._create(self.dept_a, contact_ago=timedelta(minutes=5))
        self._create(self.dept_a, contact_ago=timedelta(hours=5))
        data = build_overview_analytics(open_age="xyz")
        self.assertEqual(data["total"], 2)

    def test_overview_page_renders_filters(self):
        self._create(self.dept_a)
        self._create(self.dept_b)
        self._create(self.dept_c)
        self.client.force_login(self.manager)
        resp = self.client.get(
            reverse("tickets:overview"),
            {
                "department": [str(self.dept_a.id), str(self.dept_b.id), "abc"],
                "status": ["__GROUP_OPEN__"],
                "open_age": "2h",
            },
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("2 departamentos", html)
        self.assertIn('class="ark-multi', html)
        self.assertRegex(html, r'name="department"\s+value="%d"\s+class="[^"]*"\s+checked' % self.dept_a.id)
        self.assertIn('name="open_age"', html)
        self.assertRegex(html, r'<option value="2h"\s+selected')
        self.assertRegex(html, r'name="status"\s+value="__GROUP_OPEN__"\s+class="[^"]*"\s+checked')

    def test_overview_page_does_not_build_full_filter_options(self):
        # A Visão Geral só precisa de departamentos e status; não monta as opções da fila inteira.
        self._create(self.dept_a)
        self.client.force_login(self.manager)
        with mock.patch("apps.tickets.views._build_filter_options", side_effect=AssertionError):
            resp = self.client.get(reverse("tickets:overview"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertRegex(html, r'name="department"\s+value="%d"' % self.dept_a.id)
        self.assertRegex(html, r'name="status"\s+value="__GROUP_DONE__"')

    def test_overview_single_department_header(self):
        self._create(self.dept_a)
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("tickets:overview"), {"department": str(self.dept_a.id)})
        self.assertRegex(resp.content.decode(), r"Recorte:\s*<strong[^>]*>SUPORTE N1</strong>")
        resp = self.client.get(reverse("tickets:overview"))
        self.assertRegex(resp.content.decode(), r"Recorte:\s*<strong[^>]*>todos os departamentos</strong>")

    def test_overview_is_a_page_and_htmx_gets_only_the_content(self):
        self._create(self.dept_a)
        self.client.force_login(self.manager)
        page = self.client.get(reverse("tickets:overview"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="appSidebar"')
        self.assertContains(page, 'id="overviewFilters"')
        self.assertRegex(page.content.decode(), r'id="openOverviewBtn"[^>]*href="/visao-geral/"[^>]*aria-current="page"')
        self.assertEqual(page["Cache-Control"], "no-store, no-cache, must-revalidate")

        partial = self.client.get(reverse("tickets:overview"), HTTP_HX_REQUEST="true")
        self.assertEqual(partial.status_code, 200)
        self.assertNotContains(partial, 'id="appSidebar"')
        self.assertNotContains(partial, 'id="overviewFilters"')
        self.assertContains(partial, "Em aberto agora")

        # Na fila, o item ativo do menu é a fila, e a Visão Geral é um link (não abre modal)
        dash = self.client.get(reverse("tickets:dashboard"))
        self.assertRegex(dash.content.decode(), r'href="/"[^>]*aria-current="page"')
        self.assertNotContains(dash, "overviewModalContainer")

    def test_overview_bar_widths_use_dot_decimal(self):
        # Em pt-BR o Django localizaria 33.3 como "33,3"; o CSS precisa do ponto.
        for _ in range(3):
            self._create(self.dept_a)
        self._create(self.dept_b)
        self._create(self.dept_b)
        self.client.force_login(self.manager)
        html = self.client.get(reverse("tickets:overview"), HTTP_HX_REQUEST="true").content.decode()
        self.assertIn("width:66.7%", html)
        self.assertNotRegex(html, r"(width|height|bottom):\d+,\d")

    def test_overview_period_presets(self):
        self.client.force_login(self.manager)
        today = timezone.localdate().isoformat()
        resp = self.client.get(reverse("tickets:overview"), {"date_from": today, "date_to": today})
        self.assertRegex(resp.content.decode(), r'data-period-from="%s"\s+data-period-to="%s"\s+aria-pressed="true"' % (today, today))
        resp = self.client.get(reverse("tickets:overview"))
        self.assertRegex(resp.content.decode(), r'data-period-from=""\s+data-period-to=""\s+aria-pressed="true"')

    def test_operational_metrics(self):
        from apps.tickets.analytics import AGING_BUCKETS

        # Backlog: 1 recente sem responsável, 1 antigo (10 h) atribuído e de alta prioridade
        recent = self._create(self.dept_a, contact_ago=timedelta(minutes=10))
        old = self._create(self.dept_a, contact_ago=timedelta(hours=10))
        Ticket.objects.filter(pk=old.pk).update(assignee=self.manager, priority=Ticket.Priority.HIGH)
        # Zabbix: um em queda e um já normalizado, ambos sem encerrar
        z_down = self._create(self.dept_b, contact_ago=timedelta(minutes=30))
        z_ok = self._create(self.dept_b, contact_ago=timedelta(hours=1))
        Ticket.objects.filter(pk=z_down.pk).update(source=Ticket.Source.ZABBIX, external_event_id="1")
        Ticket.objects.filter(pk=z_ok.pk).update(
            source=Ticket.Source.ZABBIX, external_event_id="2", monitoring_resolved_at=timezone.now()
        )
        # Encerrado não entra no backlog
        self._create(self.dept_a, contact_ago=timedelta(hours=3), closed_after=timedelta(hours=2))

        data = build_overview_analytics()
        self.assertEqual(data["total"], 5)
        self.assertEqual(data["backlog_total"], 4)
        self.assertEqual(data["backlog_unassigned"], 3)
        self.assertEqual(data["backlog_high"], 1)
        self.assertEqual(data["zabbix_down"], 1)
        self.assertEqual(data["zabbix_normalized"], 1)

        aging = {r["label"]: r["count"] for r in data["aging_rows"]}
        self.assertEqual(len(data["aging_rows"]), len(AGING_BUCKETS))
        self.assertEqual(aging["Até 45 min"], 2)       # recent (10 min) e z_down (30 min)
        self.assertEqual(aging["45 min a 2 h"], 1)     # z_ok (1 h)
        self.assertEqual(aging["8 h a 24 h"], 1)       # old (10 h)
        self.assertEqual(data["aging_over_4h"], 1)
        levels = {r["label"]: r["level"] for r in data["aging_rows"]}
        self.assertEqual(levels["Até 45 min"], "ok")
        self.assertEqual(levels["8 h a 24 h"], "warn")
        self.assertEqual(levels["Acima de 72 h"], "crit")

        workload = [(r["name"], r["count"], r["unassigned"]) for r in data["workload_rows"]]
        self.assertEqual(workload[0], ("Sem responsável", 3, True))
        self.assertIn(("Gestor Overview", 1, False), workload)

        timeline = data["timeline"]
        self.assertEqual(timeline["unit"], "hour")  # tudo nas últimas horas
        self.assertEqual(timeline["opened_total"], 5)
        self.assertEqual(timeline["closed_total"], 1)
        self.assertGreaterEqual(timeline["axis_max"], timeline["peak"])
        self.assertEqual([t["pct"] for t in timeline["ticks"]], [100, 75, 50, 25, 0])

    def test_timeline_granularity_follows_period(self):
        self._create(self.dept_a, contact_ago=timedelta(days=3))
        self._create(self.dept_a, contact_ago=timedelta(days=1))
        data = build_overview_analytics()
        self.assertEqual(data["timeline"]["unit"], "day")
        self.assertEqual(data["timeline"]["opened_total"], 2)
        today = timezone.localdate()
        data = build_overview_analytics(
            date_from=(today - timedelta(days=90)).isoformat(), date_to=today.isoformat()
        )
        self.assertEqual(data["timeline"]["unit"], "week")
        self.assertEqual(data["timeline"]["opened_total"], 2)


class UnassignTicketTests(TestCase):
    """O responsável pode se desatribuir; o botão alterna e tudo vai para a auditoria."""

    def setUp(self):
        self.admin = User.objects.create_superuser(email="adm.desatrib@ark.com", name="Admin Desatrib", password="admin123")
        self.user_a = User.objects.create_user(email="a.desatrib@ark.com", name="Ana Desatrib", password="user123")
        self.user_b = User.objects.create_user(email="b.desatrib@ark.com", name="Bruno Desatrib", password="user123")
        dept = Department.objects.get(name="SUPORTE N1")
        self.ticket = create_ticket(
            actor=self.user_a,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=dept,
            classification=get_allowed_opening_classifications(dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject="Desatribuir",
            description="Teste.",
        )

    def test_assignee_unassigns_and_it_is_logged(self):
        ticket = assign_ticket_to_user(ticket=self.ticket, actor=self.user_a)
        ticket = change_ticket_status(ticket=ticket, actor=self.user_a, new_status=Ticket.Status.IN_PROGRESS)
        ticket = unassign_ticket(ticket=ticket, actor=self.user_a)
        self.assertIsNone(ticket.assignee_id)
        self.assertEqual(ticket.status, Ticket.Status.IN_PROGRESS)
        event = ticket.events.filter(event_type=TicketEvent.EventType.ASSIGNMENT).order_by("-id").first()
        self.assertEqual(event.message, "Ana Desatrib se desatribuiu do chamado (agora: Não atribuído).")
        self.assertEqual(event.actor, self.user_a)
        self.assertTrue(event.metadata["unassigned"])
        self.assertEqual(event.metadata["from_user_id"], self.user_a.id)
        self.assertIsNone(event.metadata["to_user_id"])

        # Depois de sair, pode se atribuir de novo (e isso também fica no log)
        ticket = assign_ticket_to_user(ticket=ticket, actor=self.user_a)
        self.assertEqual(ticket.assignee_id, self.user_a.id)
        self.assertEqual(ticket.events.filter(event_type=TicketEvent.EventType.ASSIGNMENT).count(), 3)

    def test_only_the_assignee_can_unassign(self):
        with self.assertRaises(TicketRuleError):
            unassign_ticket(ticket=self.ticket, actor=self.user_a)  # ninguém atribuído
        ticket = assign_ticket_to_user(ticket=self.ticket, actor=self.user_a)
        for other in (self.user_b, self.admin):
            with self.assertRaises(TicketPermissionError):
                unassign_ticket(ticket=ticket, actor=other)
        ticket.refresh_from_db()
        self.assertEqual(ticket.assignee_id, self.user_a.id)

    def test_closed_ticket_cannot_be_unassigned(self):
        ticket = assign_ticket_to_user(ticket=self.ticket, actor=self.user_a)
        closure = ClosureClassification.objects.filter(department=ticket.solver_department).first()
        ticket = close_ticket(
            ticket=ticket, actor=self.user_a, normalization_at=timezone.now(), closure_classification=closure
        )
        with self.assertRaises(TicketRuleError):
            unassign_ticket(ticket=ticket, actor=self.user_a)

    def test_button_toggles_and_endpoint_works(self):
        url = reverse("tickets:ticket_detail", args=[self.ticket.id])
        self.client.force_login(self.user_a)
        html = self.client.get(url, HTTP_HX_REQUEST="true").content.decode()
        self.assertIn('id="assignToMeForm"', html)
        self.assertNotIn('id="unassignForm"', html)
        self.assertIn("Atribuir a mim", html)

        self.client.post(reverse("tickets:ticket_assign", args=[self.ticket.id]), {"active_tab": "notes"}, HTTP_HX_REQUEST="true")
        html = self.client.get(url, HTTP_HX_REQUEST="true").content.decode()
        self.assertIn('id="unassignForm"', html)
        self.assertNotIn('id="assignToMeForm"', html)
        self.assertIn("Desatribuir", html)

        # Outro usuário continua vendo "Assumir chamado", não "Desatribuir"
        self.client.force_login(self.user_b)
        html = self.client.get(url, HTTP_HX_REQUEST="true").content.decode()
        self.assertIn('id="assignToMeForm"', html)
        self.assertNotIn('id="unassignForm"', html)
        resp = self.client.post(reverse("tickets:ticket_unassign", args=[self.ticket.id]), {"active_tab": "notes"}, HTTP_HX_REQUEST="true")
        self.assertContains(resp, "Só o responsável atribuído pode se desatribuir do chamado.")

        self.client.force_login(self.user_a)
        resp = self.client.post(reverse("tickets:ticket_unassign", args=[self.ticket.id]), {"active_tab": "logs"}, HTTP_HX_REQUEST="true")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="assignToMeForm"')
        self.assertContains(resp, "se desatribuiu do chamado")
        self.ticket.refresh_from_db()
        self.assertIsNone(self.ticket.assignee_id)


class DepartmentOrderingTests(TestCase):
    """Listas de departamento em ordem alfabética (a ordem da planilha não vale mais)."""

    def test_department_lists_are_alphabetical(self):
        admin = User.objects.create_superuser(email="adm.ordem@ark.com", name="Admin", password="admin123")
        # Departamento com ordem de planilha "no começo" continua no lugar alfabético
        Department.objects.create(name="ZZZ ULTIMO", display_order=0, is_active=True)
        names = list(Department.objects.filter(is_active=True).values_list("name", flat=True))
        self.assertEqual(names, sorted(names))
        self.assertEqual(names[-1], "ZZZ ULTIMO")

        dept = Department.objects.get(name="SUPORTE N1")
        ticket = create_ticket(
            actor=admin,
            client_code="CLI-1",
            designator="DES-1",
            bdesk_ticket="",
            contact_email="c@cliente.com",
            contact_info="Contato",
            solver_department=dept,
            classification=get_allowed_opening_classifications(dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject="Ordem",
            description="Teste.",
        )
        assign_ticket_to_user(ticket=ticket, actor=admin)
        self.client.force_login(admin)
        html = self.client.get(reverse("tickets:ticket_detail", args=[ticket.id]), HTTP_HX_REQUEST="true").content.decode()
        block = html[html.index('id="transferDeptSelect"'):]
        block = block[: block.index("</select>")]
        options = re.findall(r'<option value="\d+"[^>]*>\s*(.*?)\s*</option>', block)
        self.assertGreater(len(options), 10)
        self.assertEqual(options, sorted(options))
        self.assertNotIn("SUPORTE N1", options)

        html = self.client.get(reverse("tickets:new_ticket_modal")).content.decode()
        block = html[html.index('name="solver_department"'):]
        block = block[: block.index("</select>")]
        options = re.findall(r'<option value="\d+"[^>]*>\s*(.*?)\s*</option>', block)
        self.assertEqual(options, sorted(options))


class ImportCatalogCommandTests(TestCase):
    """Comando import_catalog: simula por padrão, só acrescenta, sem duplicar."""

    def _write(self, data) -> str:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        with tmp:
            json.dump(data, tmp, ensure_ascii=False)
        self.addCleanup(Path(tmp.name).unlink)
        return tmp.name

    def _run(self, path, *args) -> str:
        out = StringIO()
        call_command("import_catalog", path, *args, stdout=out)
        return out.getvalue()

    def test_dry_run_writes_nothing(self):
        path = self._write({"departments": {"DEPTO TESTE": {"closure": ["CONCLUIDO"], "statuses": ["EM PROGRESSO | X"]}}})
        out = self._run(path)
        self.assertIn("SIMULAÇÃO", out)
        self.assertIn("[novo] DEPTO TESTE", out)
        self.assertFalse(Department.objects.filter(name="DEPTO TESTE").exists())

    def test_apply_creates_and_is_idempotent(self):
        from apps.tickets.models import ClosureClassification, DepartmentStatus

        path = self._write(
            {
                "departments": {
                    "DEPTO TESTE": {
                        "opening": ["ABERTURA A"],
                        "closure": ["CONCLUIDO", "OUTROS"],
                        "statuses": ["EM PROGRESSO | X", "  em progresso |  x  "],
                    }
                }
            }
        )
        before = Department.objects.count()
        out = self._run(path, "--apply")
        self.assertIn("Aplicado.", out)
        dept = Department.objects.get(name="DEPTO TESTE")
        self.assertTrue(dept.is_active)
        self.assertEqual(dept.display_order, max(Department.objects.exclude(pk=dept.pk).values_list("display_order", flat=True)) + 1)
        self.assertEqual(list(DepartmentStatus.objects.filter(department=dept).values_list("name", flat=True)), ["EM PROGRESSO | X"])
        self.assertEqual(
            list(ClosureClassification.objects.filter(department=dept).order_by("display_order").values_list("name", flat=True)),
            ["CONCLUIDO", "OUTROS"],
        )
        self.assertEqual(get_allowed_opening_classifications(dept), ["ABERTURA A"])

        out = self._run(path, "--apply")
        self.assertIn("Departamentos novos: 0 · abertura: 0 · encerramento: 0 · status: 0", out)
        self.assertEqual(Department.objects.count(), before + 1)

    def test_existing_department_only_gets_missing_items(self):
        from apps.tickets.models import ClosureClassification

        dept = Department.objects.get(name="SUPORTE N1")
        existing = ClosureClassification.objects.filter(department=dept).first()
        path = self._write(
            {"departments": {"suporte n1": {"closure": [existing.name.lower(), "NOVA CLASSIFICACAO TESTE"]}}}
        )
        count = ClosureClassification.objects.filter(department=dept).count()
        out = self._run(path, "--apply")
        self.assertIn("[existe] SUPORTE N1", out)
        self.assertEqual(ClosureClassification.objects.filter(department=dept).count(), count + 1)
        self.assertTrue(ClosureClassification.objects.filter(department=dept, name="NOVA CLASSIFICACAO TESTE").exists())

    def test_accent_variant_is_not_created(self):
        path = self._write({"departments": {"PÓS VENDAS TECNICO": {"statuses": ["EM PROGRESSO | Y"]}}})
        before = Department.objects.count()
        out = self._run(path, "--apply")
        self.assertIn('parece ser "POS VENDAS TECNICO"', out)
        self.assertEqual(Department.objects.count(), before)

    def test_inactive_department_is_not_reactivated(self):
        dept = Department.objects.get(name="SUPORTE N1")
        Department.objects.filter(pk=dept.pk).update(is_active=False)
        path = self._write({"departments": {"SUPORTE N1": {"statuses": ["EM PROGRESSO | Z"]}}})
        out = self._run(path, "--apply")
        self.assertIn("não foi reativado", out)
        dept.refresh_from_db()
        self.assertFalse(dept.is_active)

    def test_invalid_files_are_rejected(self):
        for data in ({}, {"departments": {"X": {"abertura": []}}}, {"departments": {"X": {"statuses": "texto"}}}):
            with self.assertRaises(CommandError):
                self._run(self._write(data))
        bad = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        with bad:
            bad.write("{nao e json")
        self.addCleanup(Path(bad.name).unlink)
        with self.assertRaises(CommandError):
            self._run(bad.name)

    def test_shipped_catalog_file_imports_the_11_departments(self):
        from django.conf import settings as dj_settings

        path = str(Path(dj_settings.BASE_DIR) / "apps" / "tickets" / "data" / "catalogo_2026-12-04.json")
        before = Department.objects.count()
        out = self._run(path, "--apply")
        self.assertIn("Departamentos novos: 11", out)
        self.assertEqual(Department.objects.count(), before + 11)
        self.assertNotIn("[ignorado]", out)

        from apps.tickets.models import ClosureClassification

        # Onde o Atrix tem encerramento, o provisório CONCLUIDO não entra; onde não tem, entra.
        noc = Department.objects.get(name="NOC - TELEFONIA REPARO")
        noc_closure = set(ClosureClassification.objects.filter(department=noc).values_list("name", flat=True))
        self.assertIn("OUTROS", noc_closure)
        self.assertNotIn("CONCLUIDO", noc_closure)
        compras = Department.objects.get(name="COMPRAS")
        self.assertEqual(
            set(ClosureClassification.objects.filter(department=compras).values_list("name", flat=True)),
            {"CONCLUIDO", "OUTROS"},
        )
        # Valores de teste do histórico do Atrix ficaram de fora
        self.assertFalse(ClosureClassification.objects.filter(name__in=["TESTE TI", "TICKETS"]).exists())

        # Segunda execução não cria nada
        out = self._run(path, "--apply")
        self.assertIn("Departamentos novos: 0 · abertura: 0 · encerramento: 0 · status: 0", out)


class LoggingSettingsTests(TestCase):
    """LOGGING de produção: INFO de ``apps`` vai para o stdout; nos testes fica o padrão do Django."""

    def _load_settings(self, argv):
        import importlib.util

        from django.conf import settings as dj_settings

        path = Path(dj_settings.BASE_DIR) / "config" / "settings.py"
        spec = importlib.util.spec_from_file_location("_ark_settings_probe", path)
        module = importlib.util.module_from_spec(spec)
        with tempfile.TemporaryDirectory() as tmp, mock.patch("sys.argv", argv), mock.patch.dict(
            "os.environ", {"ARK_DATA_DIR": tmp, "DJANGO_DEBUG": "True"}
        ):
            spec.loader.exec_module(module)
        return module

    def test_production_logging_sends_apps_info_to_stdout(self):
        module = self._load_settings(["manage.py", "runserver"])
        self.assertFalse(module.TESTING)
        logging_cfg = module.LOGGING
        self.assertEqual(logging_cfg["loggers"]["apps"]["level"], "INFO")
        self.assertIn("console", logging_cfg["loggers"]["apps"]["handlers"])
        self.assertEqual(logging_cfg["handlers"]["console"]["stream"], "ext://sys.stdout")
        self.assertEqual(logging_cfg["root"]["level"], "WARNING")

    def test_logging_not_customized_when_testing(self):
        module = self._load_settings(["manage.py", "test"])
        self.assertTrue(module.TESTING)
        self.assertFalse(hasattr(module, "LOGGING"))


class ZerarChamadosCommandTests(TestCase):
    """Comando único para limpar a fila: apaga chamados, histórico e imagens; mantém o resto."""

    def setUp(self):
        self._media_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._media_tmp.cleanup)
        media_override = override_settings(MEDIA_ROOT=self._media_tmp.name)
        media_override.enable()
        self.addCleanup(media_override.disable)

        self.user = User.objects.create_user(email="zerar@ark.com", name="Zerar Teste", password="user123")
        self.dept = Department.objects.get(name="SUPORTE N1")
        self.ticket = self._create("Primeiro")
        self._create("Segundo")
        assign_ticket_to_user(ticket=self.ticket, actor=self.user)
        note = add_ticket_note(
            ticket=self.ticket, actor=self.user, text="Com imagem", uploaded_files=[_make_test_image()]
        )
        self.image_path = Path(note.attachments.get().file.path)
        self.assertTrue(self.image_path.exists())

    def _create(self, subject):
        return create_ticket(
            actor=self.user,
            client_code="CLI-Z",
            designator="DES-Z",
            bdesk_ticket="",
            contact_email="z@cliente.com",
            contact_info="Contato",
            solver_department=self.dept,
            classification=get_allowed_opening_classifications(self.dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject=subject,
            description="Teste.",
        )

    def _run(self, *args):
        out = StringIO()
        call_command("zerar_chamados", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_deletes_nothing(self):
        output = self._run()
        self.assertIn("SIMULAÇÃO", output)
        self.assertEqual(Ticket.objects.count(), 2)
        self.assertTrue(self.image_path.exists())

    def test_apply_deletes_tickets_events_and_images_but_keeps_catalog_and_users(self):
        depts_before = Department.objects.count()
        self._run("--apply", "--noinput", "--sem-backup")
        self.assertEqual(Ticket.objects.count(), 0)
        self.assertEqual(TicketEvent.objects.count(), 0)
        self.assertEqual(TicketAttachment.objects.count(), 0)
        self.assertFalse(self.image_path.exists())
        self.assertEqual(Department.objects.count(), depts_before)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_protocol_continues_unless_reset(self):
        self._run("--apply", "--noinput", "--sem-backup")
        self.assertTrue(self._create("Depois").protocol.endswith("-00003"))
        self._run("--apply", "--noinput", "--sem-backup", "--zerar-protocolo")
        self.assertTrue(self._create("Recomeço").protocol.endswith("-00001"))

    def test_wrong_confirmation_cancels(self):
        with mock.patch("builtins.input", return_value="sim"):
            with self.assertRaises(CommandError):
                self._run("--apply", "--sem-backup")
        self.assertEqual(Ticket.objects.count(), 2)

    def test_apply_runs_backup_first(self):
        with mock.patch("apps.tickets.management.commands.zerar_chamados.call_command") as backup:
            self._run("--apply", "--noinput")
        backup.assert_called_once()
        self.assertEqual(backup.call_args.args[0], "backup_sqlite")
        self.assertEqual(Ticket.objects.count(), 0)


class ZabbixBulkCloseTests(TestCase):
    """Encerramento em lote: só Admin, só chamados do Zabbix já normalizados, com auditoria."""

    def setUp(self):
        self.admin = User.objects.create_superuser(email="adm.lote@ark.com", name="Admin Lote", password="admin123")
        self.other = User.objects.create_user(email="outro.lote@ark.com", name="Outro Lote", password="user123")
        self.dept = Department.objects.get(name="SUPORTE GRC")
        self.closure = ClosureClassification.objects.filter(department=self.dept, name="NORMALIZADO SEM INTERVENCAO").get()
        self.resolved_at = timezone.now() - timedelta(hours=1)
        self.normalized = self._create(self.resolved_at)
        self.down = self._create(None)
        self.manual = self._create(self.resolved_at, source=Ticket.Source.MANUAL)
        self.url = reverse("tickets:zabbix_bulk_close")

    def _create(self, resolved_at, source=Ticket.Source.ZABBIX):
        ticket = create_ticket(
            actor=self.other,
            client_code="CLI-L",
            designator="DES-L",
            bdesk_ticket="",
            contact_email="l@cliente.com",
            contact_info="Contato",
            solver_department=self.dept,
            classification=get_allowed_opening_classifications(self.dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject="Lote",
            description="Teste.",
        )
        Ticket.objects.filter(pk=ticket.pk).update(source=source, monitoring_resolved_at=resolved_at)
        ticket.refresh_from_db()
        return ticket

    def _post(self, *tickets, closure=True):
        data = {"ticket_id": [t.id for t in tickets]}
        if closure:
            data[f"closure_{self.dept.id}"] = self.closure.id
        return self.client.post(self.url, data)

    def test_modal_lists_only_normalized_zabbix_tickets(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual([t.pk for t in response.context["tickets"]], [self.normalized.pk])
        self.assertContains(response, self.normalized.protocol)
        self.assertNotContains(response, self.down.protocol)

    def test_closes_with_monitoring_date_assigning_and_logging(self):
        self.client.force_login(self.admin)
        response = self._post(self.normalized, self.down, self.manual)
        self.assertEqual(response.status_code, 200)
        self.assertIn("arkTicketsChanged", response["HX-Trigger-After-Settle"])
        self.normalized.refresh_from_db()
        self.assertTrue(self.normalized.is_closed)
        self.assertEqual(self.normalized.normalization_at, self.resolved_at)
        self.assertEqual(self.normalized.closure_classification, self.closure)
        self.assertEqual(self.normalized.assignee, self.admin)
        event = self.normalized.events.get(event_type=TicketEvent.EventType.CLOSED)
        self.assertTrue(event.message.endswith("Encerramento em lote."))
        self.assertTrue(self.normalized.events.filter(event_type=TicketEvent.EventType.ASSIGNMENT).exists())
        for untouched in (self.down, self.manual):
            untouched.refresh_from_db()
            self.assertFalse(untouched.is_closed)
            self.assertIsNone(untouched.assignee_id)

    def test_keeps_assignee_of_ticket_assigned_to_someone_else(self):
        assign_ticket_to_user(ticket=self.normalized, actor=self.other)
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertNotRegex(response.content.decode(), rf'value="{self.normalized.id}"[^>]*checked')
        self._post(self.normalized)
        self.normalized.refresh_from_db()
        self.assertEqual(self.normalized.assignee, self.other)
        self.assertEqual(self.normalized.closed_by, self.admin)

    def test_missing_classification_closes_nothing_and_keeps_unassigned(self):
        self.client.force_login(self.admin)
        response = self._post(self.normalized, closure=False)
        self.assertContains(response, "Selecione uma Classificação de encerramento válida.")
        self.normalized.refresh_from_db()
        self.assertFalse(self.normalized.is_closed)
        self.assertIsNone(self.normalized.assignee_id)

    def test_only_admin(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self._post(self.normalized).status_code, 403)
        self.normalized.refresh_from_db()
        self.assertFalse(self.normalized.is_closed)


class BulkClosedReportTests(TestCase):
    """Tela "Encerrados em lote": só o que o lote encerrou, com a queda separada do encerramento."""

    def setUp(self):
        self.admin = User.objects.create_superuser(email="adm.rel@ark.com", name="Admin Rel", password="admin123")
        self.common = User.objects.create_user(email="comum.rel@ark.com", name="Comum Rel", password="user123")
        self.manager = User.objects.create_user(
            email="gestor.rel@ark.com", name="Gestor Rel", password="user123", role=User.Role.MANAGER
        )
        self.dept = Department.objects.get(name="SUPORTE GRC")
        self.closure = ClosureClassification.objects.filter(department=self.dept, name="NORMALIZADO SEM INTERVENCAO").get()
        self.batch = self._create("DES-LOTE")
        self.single = self._create("DES-AVULSO")
        bulk_close_zabbix_tickets(
            actor=self.admin, ticket_ids=[self.batch.id], classifications={self.dept.id: self.closure}
        )
        assign_ticket_to_user(ticket=self.single, actor=self.admin)
        close_ticket(
            ticket=self.single, actor=self.admin, normalization_at=timezone.now(), closure_classification=self.closure
        )
        self.url = reverse("tickets:bulk_closed")
        self.csv_url = reverse("tickets:bulk_closed_csv")

    def _create(self, designator):
        ticket = create_ticket(
            actor=self.common,
            client_code="CLI-R",
            designator=designator,
            bdesk_ticket="",
            contact_email="r@cliente.com",
            contact_info="Contato",
            solver_department=self.dept,
            classification=get_allowed_opening_classifications(self.dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject="Relatório",
            description="Teste.",
        )
        contact = timezone.now() - timedelta(days=2)
        Ticket.objects.filter(pk=ticket.pk).update(
            source=Ticket.Source.ZABBIX, contact_at=contact, monitoring_resolved_at=contact + timedelta(minutes=20)
        )
        ticket.refresh_from_db()
        return ticket

    def test_lists_only_batch_closed_with_outage_apart_from_closing_time(self):
        self.client.force_login(self.manager)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        report = response.context["report"]
        self.assertEqual([r["ticket"].pk for r in report["rows"]], [self.batch.pk])
        self.assertEqual(report["rows"][0]["outage"], "20m")
        self.assertEqual(report["rows"][0]["to_close"], "2d 0h")
        self.assertEqual(report["median_outage"], "20m")
        self.assertEqual(report["department_rows"], [{"name": "SUPORTE GRC", "count": 1}])
        self.assertNotContains(response, "DES-AVULSO")

    def test_period_filters_by_closing_date(self):
        self.client.force_login(self.manager)
        today = timezone.localdate()
        inside = self.client.get(self.url, {"date_from": today.isoformat(), "date_to": today.isoformat()})
        self.assertEqual(inside.context["report"]["total"], 1)
        before = self.client.get(self.url, {"date_to": (today - timedelta(days=1)).isoformat()})
        self.assertEqual(before.context["report"]["total"], 0)

    def test_common_user_is_blocked_and_csv_is_admin_only(self):
        self.client.force_login(self.common)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(self.csv_url).status_code, 403)
        self.assertNotContains(self.client.get(self.url), self.csv_url)

    def test_csv_has_only_batch_closed_tickets(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.csv_url)
        body = response.content.decode("utf-8-sig")
        self.assertIn("Duração da queda", body)
        self.assertIn("DES-LOTE", body)
        self.assertNotIn("DES-AVULSO", body)


class TicketOpeningBlockTests(TestCase):
    """ARK só para consulta: o Admin bloqueia a abertura e nada abre chamado (tela, serviço, Zabbix, admin)."""

    def setUp(self):
        self.admin = User.objects.create_superuser(email="adm.abre@ark.com", name="Admin Abre", password="admin123")
        self.common = User.objects.create_user(email="comum.abre@ark.com", name="Comum Abre", password="user123")
        self.dept = Department.objects.get(name="SUPORTE GRC")
        self.url = reverse("tickets:ticket_opening")

    def _ticket_kwargs(self):
        return dict(
            actor=self.common,
            client_code="CLI-A",
            designator="DES-A",
            bdesk_ticket="",
            contact_email="a@cliente.com",
            contact_info="Contato",
            solver_department=self.dept,
            classification=get_allowed_opening_classifications(self.dept)[0],
            priority=Ticket.Priority.MEDIUM,
            subject="Abertura",
            description="Teste.",
        )

    def _block(self, blocked=True):
        set_ticket_opening_blocked(actor=self.admin, blocked=blocked)

    def _zabbix(self, **overrides):
        payload = {"event_id": "8801", "event_value": "1", "event_name": "FALHA", "event_nseverity": "4"}
        payload.update(overrides)
        return handle_zabbix_event(payload)

    def test_open_by_default_and_only_admin_toggles(self):
        self.assertFalse(is_ticket_opening_blocked())
        self.client.force_login(self.common)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"action": "block"}).status_code, 403)
        self.assertFalse(is_ticket_opening_blocked())
        with self.assertRaises(TicketPermissionError):
            set_ticket_opening_blocked(actor=self.common, blocked=True)

    def test_admin_blocks_and_releases_recording_who_and_when(self):
        self.client.force_login(self.admin)
        response = self.client.post(self.url, {"action": "block"})
        self.assertEqual(response["HX-Refresh"], "true")
        setting = TicketOpeningSetting.objects.get(pk=1)
        self.assertTrue(setting.is_blocked)
        self.assertEqual(setting.changed_by, self.admin)
        self.assertIsNotNone(setting.changed_at)
        self.assertContains(self.client.get(self.url), "Liberar abertura")
        self.client.post(self.url, {"action": "unblock"})
        self.assertFalse(is_ticket_opening_blocked())

    def test_service_refuses_to_create_when_blocked(self):
        self._block()
        with self.assertRaises(TicketRuleError):
            create_ticket(**self._ticket_kwargs())
        self.assertEqual(Ticket.objects.count(), 0)
        self._block(False)
        create_ticket(**self._ticket_kwargs())
        self.assertEqual(Ticket.objects.count(), 1)

    def test_modal_and_create_view_show_the_block_and_create_nothing(self):
        self._block()
        self.client.force_login(self.common)
        modal = self.client.get(reverse("tickets:new_ticket_modal"))
        self.assertContains(modal, "apenas para consulta")
        self.assertNotContains(modal, "newTicketForm")
        created = self.client.post(reverse("tickets:ticket_create"), {"client_code": "X"}, HTTP_HX_REQUEST="true")
        self.assertContains(created, "apenas para consulta")
        self.assertEqual(created["HX-Retarget"], "#newTicketModalContainer")
        self.assertEqual(Ticket.objects.count(), 0)

    def test_screens_hide_new_ticket_buttons_and_show_banner(self):
        self.client.force_login(self.common)
        self.assertContains(self.client.get(reverse("tickets:dashboard")), "openNewTicketBtn")
        self._block()
        page = self.client.get(reverse("tickets:dashboard"))
        self.assertContains(page, "readOnlyBanner")
        self.assertNotContains(page, "openNewTicketBtn")
        self.assertNotContains(page, "data-ark-new-ticket")
        self.assertNotContains(self.client.get(reverse("tickets:ticket_list")), "data-ark-new-ticket")

    def test_zabbix_problem_is_ignored_but_recovery_and_duplicates_still_work(self):
        created = self._zabbix()
        self.assertEqual(created.result, zabbix.RESULT_CREATED)
        self._block()
        ignored = self._zabbix(event_id="8802")
        self.assertEqual(ignored.result, zabbix.RESULT_IGNORED)
        self.assertEqual(ignored.reason, "abertura de chamados bloqueada")
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertEqual(self._zabbix().result, zabbix.RESULT_DUPLICATE)
        recovery = self._zabbix(event_value="0")
        self.assertEqual(recovery.result, zabbix.RESULT_NOTE_ADDED)

    def test_django_admin_cannot_add_tickets_while_blocked(self):
        self.client.force_login(self.admin)
        add_url = "/admin/tickets/ticket/add/"
        self.assertEqual(self.client.get(add_url).status_code, 200)
        self._block()
        self.assertEqual(self.client.get(add_url).status_code, 403)
