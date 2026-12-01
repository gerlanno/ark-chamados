import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User


class Command(BaseCommand):
    help = "Garante de forma idempotente a existência do usuário administrador inicial."

    def handle(self, *args, **options):
        email = os.environ.get("ARK_ADMIN_EMAIL", "admin@ark.com").strip().lower()
        name = os.environ.get("ARK_ADMIN_NAME", "Administrador").strip() or "Administrador"
        password = os.environ.get("ARK_ADMIN_PASSWORD", "").strip()

        existing = User.objects.filter(email__iexact=email).first()
        if existing:
            changed = []
            if existing.role != User.Role.ADMIN:
                existing.role = User.Role.ADMIN
                changed.append("role")
            if not existing.is_staff:
                existing.is_staff = True
                changed.append("is_staff")
            if not existing.is_superuser:
                existing.is_superuser = True
                changed.append("is_superuser")
            if not existing.is_active:
                existing.is_active = True
                changed.append("is_active")
            if changed:
                existing.save(update_fields=[*changed, "updated_at"])
                self.stdout.write(
                    self.style.SUCCESS(f"Administrador '{email}' atualizado ({', '.join(changed)}).")
                )
            else:
                self.stdout.write(self.style.SUCCESS(f"Administrador '{email}' já existente e ativo."))
            return

        if not password:
            if not settings.DEBUG:
                raise CommandError(
                    "Em produção (DJANGO_DEBUG=False), defina ARK_ADMIN_PASSWORD com pelo menos 8 caracteres para criar o administrador inicial."
                )
            password = "admin123"
            self.stdout.write(
                self.style.WARNING(
                    "ARK_ADMIN_PASSWORD não definida; usando senha padrão inicial 'admin123' (apenas em DEBUG)."
                )
            )
        elif not settings.DEBUG and len(password) < 8:
            raise CommandError(
                "Em produção (DJANGO_DEBUG=False), ARK_ADMIN_PASSWORD deve ter pelo menos 8 caracteres."
            )

        User.objects.create_superuser(email=email, name=name, password=password)
        self.stdout.write(self.style.SUCCESS(f"Administrador '{email}' criado com sucesso."))
