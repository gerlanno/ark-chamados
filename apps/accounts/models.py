from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models


class UserManager(BaseUserManager):
    """Gerenciador de usuários com autenticação por e-mail normalizado."""

    def create_user(self, email: str, name: str, password: str | None = None, **extra_fields):
        if not email:
            raise ValueError("O e-mail é obrigatório.")
        if not name:
            raise ValueError("O nome é obrigatório.")
        normalized_email = self.normalize_email(email).strip().lower()
        user = self.model(email=normalized_email, name=name.strip(), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, name: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault("role", User.Role.ADMIN)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superusuário precisa ter is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superusuário precisa ter is_superuser=True.")
        return self.create_user(email=email, name=name, password=password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Usuário do ARK Chamados com perfis Administrador, Gestor e Usuário Comum."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Administrador"
        MANAGER = "manager", "Gestor"
        USER = "user", "Usuário Comum"

    email = models.EmailField("E-mail", unique=True)
    name = models.CharField("Nome completo", max_length=150)
    role = models.CharField("Perfil", max_length=20, choices=Role.choices, default=Role.USER)
    is_active = models.BooleanField("Ativo", default=True)
    is_staff = models.BooleanField("Acesso ao Django Admin", default=False)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["name"]

    class Meta:
        verbose_name = "Usuário"
        verbose_name_plural = "Usuários"
        ordering = ["name", "email"]

    def __str__(self) -> str:
        return f"{self.name} ({self.email})"

    @property
    def is_admin(self) -> bool:
        return self.role == self.Role.ADMIN or self.is_superuser

    @property
    def is_manager(self) -> bool:
        return self.role == self.Role.MANAGER

    @property
    def can_view_overview(self) -> bool:
        return self.is_manager or self.is_admin

    @property
    def role_label(self) -> str:
        return self.Role(self.role).label
