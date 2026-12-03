import csv
import io
import json
import os
from io import StringIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import User


class AccountsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            email="admin@ark.com",
            name="Administrador",
            password="admin123",
        )
        self.common_user = User.objects.create_user(
            email="ana@ark.com",
            name="Ana Silva",
            password="user123",
        )

    def test_login_case_insensitive_and_logout(self):
        resp = self.client.post(
            reverse("accounts:login"),
            {"email": "ANA@ARK.COM", "password": "user123"},
        )
        self.assertRedirects(resp, reverse("tickets:dashboard"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.common_user.id)

        logout_resp = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(logout_resp, reverse("accounts:login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_inactive_user_cannot_login(self):
        self.common_user.is_active = False
        self.common_user.save(update_fields=["is_active"])

        resp = self.client.post(
            reverse("accounts:login"),
            {"email": "ana@ark.com", "password": "user123"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_common_user_cannot_access_user_management(self):
        self.client.force_login(self.common_user)
        for url in [
            reverse("accounts:users_modal"),
            reverse("accounts:user_create"),
            reverse("accounts:user_toggle_active", args=[self.common_user.id]),
        ]:
            method = self.client.get if url.endswith("/modal/") else self.client.post
            resp = method(url)
            self.assertEqual(resp.status_code, 403)

    def test_admin_can_create_and_toggle_common_user_but_cannot_disable_admin(self):
        self.client.force_login(self.admin)

        create_resp = self.client.post(
            reverse("accounts:user_create"),
            {
                "name": "Marcos Paulo",
                "email": "marcos@ark.com",
                "password": "secret123",
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        created = User.objects.get(email="marcos@ark.com")
        self.assertEqual(created.role, User.Role.USER)
        self.assertTrue(created.is_active)

        # Desativa usuário comum
        toggle_resp = self.client.post(
            reverse("accounts:user_toggle_active", args=[created.id])
        )
        self.assertEqual(toggle_resp.status_code, 200)
        created.refresh_from_db()
        self.assertFalse(created.is_active)

        # Proteção de conta admin
        admin_toggle = self.client.post(
            reverse("accounts:user_toggle_active", args=[self.admin.id])
        )
        self.assertEqual(admin_toggle.status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_ensure_admin_command_is_idempotent(self):
        out = StringIO()
        call_command("ensure_admin", stdout=out)
        self.assertIn("já existente", out.getvalue())
        self.assertEqual(User.objects.filter(email="admin@ark.com").count(), 1)

    @override_settings(DEBUG=False)
    def test_ensure_admin_requires_strong_password_when_creating_in_production(self):
        with patch.dict(os.environ, {"ARK_ADMIN_EMAIL": "novo-admin@ark.com"}, clear=False):
            os.environ.pop("ARK_ADMIN_PASSWORD", None)
            with self.assertRaises(CommandError):
                call_command("ensure_admin")

        with patch.dict(
            os.environ,
            {"ARK_ADMIN_EMAIL": "novo-admin@ark.com", "ARK_ADMIN_PASSWORD": "curta"},
            clear=False,
        ):
            with self.assertRaises(CommandError):
                call_command("ensure_admin")

    def test_disabled_user_is_blocked_from_login_after_admin_toggle(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("accounts:user_create"),
            {
                "name": "Colaborador Temporário",
                "email": "temp@ark.com",
                "password": "temp1234",
            },
        )
        created = User.objects.get(email="temp@ark.com")
        self.client.post(reverse("accounts:logout"))

        # Consegue logar enquanto ativo
        ok_login = self.client.post(
            reverse("accounts:login"),
            {"email": "temp@ark.com", "password": "temp1234"},
        )
        self.assertRedirects(ok_login, reverse("tickets:dashboard"))
        self.client.post(reverse("accounts:logout"))

        # Admin desativa o colaborador
        self.client.force_login(self.admin)
        self.client.post(reverse("accounts:user_toggle_active", args=[created.id]))
        self.client.post(reverse("accounts:logout"))

        # Novo login deve ser bloqueado
        blocked_login = self.client.post(
            reverse("accounts:login"),
            {"email": "temp@ark.com", "password": "temp1234"},
        )
        self.assertEqual(blocked_login.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_common_user_cannot_access_bulk_import_endpoints(self):
        self.client.force_login(self.common_user)
        self.assertEqual(self.client.get(reverse("accounts:user_import_template")).status_code, 403)
        self.assertEqual(self.client.post(reverse("accounts:user_import_csv")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("accounts:user_import_download", args=["token-falso"])).status_code,
            403,
        )

    def test_admin_can_download_import_template_and_bulk_import_users_with_random_passwords(self):
        self.client.force_login(self.admin)

        tpl_resp = self.client.get(reverse("accounts:user_import_template"))
        self.assertEqual(tpl_resp.status_code, 200)
        self.assertIn("nome;email;perfil", tpl_resp.content.decode("utf-8-sig"))

        # CSV com separador ';' e encoding UTF-8 BOM, incluindo perfil, existente, duplicado e e-mail inválido
        csv_content = (
            "\ufeffNome Completo;E-mail;Perfil\r\n"
            "João Pedro;joao@ark.com;Comum\r\n"
            "Maria Clara;maria@ark.com;Gestor\r\n"
            "Ana Já Existe;ana@ark.com;Comum\r\n"
            "João Duplicado;JOAO@ARK.COM;\r\n"
            "Invalido;nao-eh-email;\r\n"
        ).encode("utf-8")
        upload = SimpleUploadedFile("usuarios.csv", csv_content, content_type="text/csv")

        resp = self.client.post(
            reverse("accounts:user_import_csv"),
            {"csv_file": upload},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "2 criado(s), 2 ignorado(s), 1 erro(s)")

        triggers = json.loads(resp["HX-Trigger-After-Settle"])
        download_url = triggers["arkTriggerDownload"]

        # Token inválido retorna 404
        self.assertEqual(
            self.client.get(reverse("accounts:user_import_download", args=["token-invalido"])).status_code,
            404,
        )

        # Download válido retorna CSV com as senhas aleatórias geradas
        dl_resp = self.client.get(download_url)
        self.assertEqual(dl_resp.status_code, 200)
        dl_text = dl_resp.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(dl_text), delimiter=";"))
        self.assertEqual(rows[0], ["nome", "email", "perfil", "senha", "status"])
        self.assertEqual(len(rows), 6)

        joao_row = rows[1]
        maria_row = rows[2]
        self.assertEqual(joao_row[1], "joao@ark.com")
        self.assertEqual(joao_row[2], "Usuário Comum")
        self.assertEqual(joao_row[4], "Criado")
        self.assertGreaterEqual(len(joao_row[3]), 12)
        self.assertEqual(maria_row[2], "Gestor")
        self.assertNotEqual(joao_row[3], maria_row[3])

        # Senhas aleatórias funcionam para login real e perfis respeitam o CSV
        joao = User.objects.get(email="joao@ark.com")
        maria = User.objects.get(email="maria@ark.com")
        self.assertEqual(joao.role, User.Role.USER)
        self.assertEqual(maria.role, User.Role.MANAGER)
        self.assertTrue(maria.can_view_overview)
        self.assertFalse(joao.can_view_overview)
        self.assertTrue(joao.is_active)

        # Existente (ana@ark.com) não teve senha alterada
        self.assertEqual(rows[3][3], "")
        self.assertEqual(rows[3][4], "Ignorado (e-mail já cadastrado)")
        self.assertEqual(rows[4][4], "Ignorado (e-mail duplicado no CSV)")
        self.assertEqual(rows[5][4], "Erro (e-mail inválido)")

        self.client.post(reverse("accounts:logout"))
        login_resp = self.client.post(
            reverse("accounts:login"),
            {"email": "joao@ark.com", "password": joao_row[3]},
        )
        self.assertRedirects(login_resp, reverse("tickets:dashboard"))

        # Ana continua logando com a senha original
        self.client.post(reverse("accounts:logout"))
        ana_login = self.client.post(
            reverse("accounts:login"),
            {"email": "ana@ark.com", "password": "user123"},
        )
        self.assertRedirects(ana_login, reverse("tickets:dashboard"))

    def test_bulk_import_supports_comma_cp1252_and_rejects_missing_headers(self):
        self.client.force_login(self.admin)

        bad_upload = SimpleUploadedFile("sem_email.csv", b"nome\nTeste\n", content_type="text/csv")
        bad_resp = self.client.post(reverse("accounts:user_import_csv"), {"csv_file": bad_upload})
        self.assertEqual(bad_resp.status_code, 200)
        self.assertContains(bad_resp, "Cabeçalho inválido")
        self.assertNotIn("HX-Trigger-After-Settle", bad_resp)

        cp1252_csv = "nome,email\r\nJosé Antônio,jose@ark.com\r\n".encode("cp1252")
        ok_upload = SimpleUploadedFile("virgula.csv", cp1252_csv, content_type="text/csv")
        ok_resp = self.client.post(reverse("accounts:user_import_csv"), {"csv_file": ok_upload})
        self.assertEqual(ok_resp.status_code, 200)
        self.assertContains(ok_resp, "1 criado(s), 0 ignorado(s), 0 erro(s)")
        self.assertTrue(User.objects.filter(email="jose@ark.com", name="José Antônio").exists())

    def test_manager_role_change_and_cli_import_command(self):
        self.client.force_login(self.admin)

        # Admin cria usuário diretamente com perfil Gestor
        create_resp = self.client.post(
            reverse("accounts:user_create"),
            {
                "name": "Darlan Gestor",
                "email": "darlan.gestor@ark.com",
                "password": "gestor123",
                "role": User.Role.MANAGER,
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        gestor = User.objects.get(email="darlan.gestor@ark.com")
        self.assertEqual(gestor.role, User.Role.MANAGER)
        self.assertTrue(gestor.is_manager)
        self.assertFalse(gestor.is_admin)
        self.assertTrue(gestor.can_view_overview)

        # Admin altera perfil do usuário comum para Gestor e depois volta
        role_resp = self.client.post(
            reverse("accounts:user_change_role", args=[self.common_user.id]),
            {"role": User.Role.MANAGER},
        )
        self.assertEqual(role_resp.status_code, 200)
        self.common_user.refresh_from_db()
        self.assertEqual(self.common_user.role, User.Role.MANAGER)

        self.client.post(
            reverse("accounts:user_change_role", args=[self.common_user.id]),
            {"role": User.Role.USER},
        )
        self.common_user.refresh_from_db()
        self.assertEqual(self.common_user.role, User.Role.USER)

        # Gestor não acessa rotas de gestão de usuários
        self.client.force_login(gestor)
        self.assertEqual(self.client.get(reverse("accounts:users_modal")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("accounts:user_change_role", args=[self.common_user.id]),
                {"role": User.Role.ADMIN},
            ).status_code,
            403,
        )

        # Comando CLI import_users_csv funciona offline e gera arquivo de senhas
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmpdir:
            src_csv = Path(tmpdir) / "seed.csv"
            out_csv = Path(tmpdir) / "seed_senhas.csv"
            src_csv.write_text(
                "nome;email;perfil\nCarla Nogueira;carla@ark.com;Gestor\n",
                encoding="utf-8",
            )
            out = StringIO()
            call_command("import_users_csv", str(src_csv), output=str(out_csv), stdout=out)
            self.assertTrue(out_csv.exists())
            carla = User.objects.get(email="carla@ark.com")
            self.assertEqual(carla.role, User.Role.MANAGER)
            rows = list(
                csv.reader(
                    io.StringIO(out_csv.read_text(encoding="utf-8-sig"), newline=""),
                    delimiter=";",
                )
            )
            self.assertEqual(rows[0], ["nome", "email", "perfil", "senha", "status"])
            self.assertEqual(rows[1][2], "Gestor")
            self.assertEqual(rows[1][4], "Criado")
            self.assertTrue(carla.check_password(rows[1][3]))

    def test_admin_reset_password_and_user_change_own_password(self):
        # Administrador gera senha aleatória para usuário comum
        self.client.force_login(self.admin)
        reset_resp = self.client.post(
            reverse("accounts:user_reset_password", args=[self.common_user.id]),
        )
        self.assertEqual(reset_resp.status_code, 200)
        self.assertContains(reset_resp, "Nova Senha Gerada")

        import re

        match = re.search(r'data-copy-text="([^"]+)"', reset_resp.content.decode("utf-8"))
        self.assertIsNotNone(match)
        temp_password = match.group(1)
        self.assertGreaterEqual(len(temp_password), 12)
        self.common_user.refresh_from_db()
        self.assertTrue(self.common_user.check_password(temp_password))
        self.assertFalse(self.common_user.check_password("user123"))

        # Usuário comum não pode resetar senha alheia
        self.client.force_login(self.common_user)
        self.assertEqual(
            self.client.post(reverse("accounts:user_reset_password", args=[self.admin.id])).status_code,
            403,
        )

        # Usuário loga com senha temporária e altera a própria senha mantendo a sessão
        self.client.post(reverse("accounts:logout"))
        login_resp = self.client.post(
            reverse("accounts:login"),
            {"email": "ana@ark.com", "password": temp_password},
        )
        self.assertRedirects(login_resp, reverse("tickets:dashboard"))

        modal_resp = self.client.get(reverse("accounts:change_password_modal"))
        self.assertEqual(modal_resp.status_code, 200)

        wrong_resp = self.client.post(
            reverse("accounts:change_password"),
            {
                "current_password": "errada",
                "new_password": "NovaSenha@2026",
                "confirm_password": "NovaSenha@2026",
            },
        )
        self.assertEqual(wrong_resp.status_code, 200)
        self.assertContains(wrong_resp, "incorreta")

        ok_resp = self.client.post(
            reverse("accounts:change_password"),
            {
                "current_password": temp_password,
                "new_password": "NovaSenha@2026",
                "confirm_password": "NovaSenha@2026",
            },
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertContains(ok_resp, "Sua senha foi alterada com sucesso.")

        # Sessão permanece ativa e nova senha funciona
        self.assertIn("_auth_user_id", self.client.session)
        self.common_user.refresh_from_db()
        self.assertTrue(self.common_user.check_password("NovaSenha@2026"))

    def test_zabbix_system_user_hidden_from_user_management(self):
        zabbix_user = User.objects.get(email="zabbix@ark.local")
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("accounts:users_modal"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "ana@ark.com")
        self.assertNotContains(resp, "zabbix@ark.local")
        self.assertNotIn(zabbix_user, resp.context["users_list"])

    def test_zabbix_system_user_cannot_be_managed_by_id(self):
        zabbix_user = User.objects.get(email="zabbix@ark.local")
        password_hash = zabbix_user.password
        self.client.force_login(self.admin)
        for name, data in (
            ("accounts:user_toggle_active", {}),
            ("accounts:user_reset_password", {}),
            ("accounts:user_change_role", {"role": User.Role.ADMIN}),
        ):
            with self.subTest(view=name):
                resp = self.client.post(reverse(name, args=[zabbix_user.id]), data)
                self.assertEqual(resp.status_code, 404)
        zabbix_user.refresh_from_db()
        self.assertFalse(zabbix_user.is_active)
        self.assertEqual(zabbix_user.password, password_hash)
        self.assertEqual(zabbix_user.role, User.Role.USER)
