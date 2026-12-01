import json
import re
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User

from .models import ClosureClassification, Department, Ticket, TicketAttachment, TicketEvent
from .services import (
    TicketPermissionError,
    TicketRuleError,
    add_ticket_note,
    assign_ticket_to_user,
    change_ticket_status,
    close_ticket,
    create_ticket,
    transfer_ticket_department,
    update_bdesk_ticket,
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
        self.assertEqual(Department.objects.count(), 14)
        self.assertEqual(ClosureClassification.objects.count(), 129)

    def test_ticket_creation_protocol_format_and_audit_immutability(self):
        t1 = self._create_sample_ticket()
        t2 = self._create_sample_ticket()

        today_prefix = timezone.localtime().strftime("%d%m%Y")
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

        # Limite de 4 imagens
        too_many = [_make_test_image(f"img{i}.png") for i in range(5)]
        with self.assertRaises(TicketRuleError):
            add_ticket_note(ticket=ticket, actor=self.user_a, text="Teste", uploaded_files=too_many)

        # Arquivo inválido rejeitado
        invalid_file = SimpleUploadedFile("virus.txt", b"nao-eh-imagem", content_type="text/plain")
        with self.assertRaises(TicketRuleError):
            add_ticket_note(ticket=ticket, actor=self.user_a, text="Teste", uploaded_files=[invalid_file])

        # Upload válido de 2 imagens
        event = add_ticket_note(
            ticket=ticket,
            actor=self.user_a,
            text="Evidência anexada",
            uploaded_files=[_make_test_image("print1.png"), _make_test_image("print2.png", color="red")],
        )
        attachments = list(event.attachments.all())
        self.assertEqual(len(attachments), 2)

        url = reverse("tickets:attachment_serve", args=[attachments[0].id])

        # Usuário anônimo é redirecionado para login
        anon_resp = self.client.get(url)
        self.assertEqual(anon_resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), anon_resp.url)

        # Usuário autenticado acessa o arquivo com sucesso
        self.client.force_login(self.user_b)
        auth_resp = self.client.get(url)
        self.assertEqual(auth_resp.status_code, 200)
        for closer in list(getattr(auth_resp, "_resource_closers", [])):
            closer()

    def test_filters_and_custom_csv_export(self):
        t1 = self._create_sample_ticket(actor=self.user_a, dept=self.dept_n1, bdesk="BDK-100")
        t1 = assign_ticket_to_user(ticket=t1, actor=self.user_a)
        t2 = self._create_sample_ticket(actor=self.user_b, dept=self.dept_n2, bdesk="")

        # Atualiza subject para validar sanitização de CSV injection
        Ticket.objects.filter(pk=t1.pk).update(subject="=SUM(A1:A2) Queda crítica")

        self.client.force_login(self.user_a)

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
            self.assertTrue(re.match(r"^\d{8}-\d{5}$", p))
