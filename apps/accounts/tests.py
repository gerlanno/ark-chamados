import os
from io import StringIO
from unittest.mock import patch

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
