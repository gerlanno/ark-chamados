from django import forms
from django.contrib.auth import authenticate

from .models import User


class EmailLoginForm(forms.Form):
    """Formulário de autenticação por e-mail e senha."""

    email = forms.EmailField(label="E-mail de acesso")
    password = forms.CharField(label="Senha", widget=forms.PasswordInput)

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned_data = super().clean()
        email = (cleaned_data.get("email") or "").strip().lower()
        password = cleaned_data.get("password") or ""

        if email and password:
            user = authenticate(self.request, username=email, password=password)
            if user is None:
                raise forms.ValidationError(
                    "Credenciais inválidas. Apenas usuários autorizados e ativos têm acesso."
                )
            if not user.is_active:
                raise forms.ValidationError("Este usuário está desativado.")
            self.user_cache = user
        return cleaned_data

    def get_user(self):
        return self.user_cache


class CreateCommonUserForm(forms.Form):
    """Cadastro de usuário comum pelo Administrador."""

    name = forms.CharField(label="Nome completo", max_length=150)
    email = forms.EmailField(label="E-mail")
    password = forms.CharField(label="Senha", min_length=6, widget=forms.PasswordInput)

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("Informe o nome completo.")
        return name

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Já existe um usuário cadastrado com este e-mail.")
        return email

    def save(self) -> User:
        return User.objects.create_user(
            email=self.cleaned_data["email"],
            name=self.cleaned_data["name"],
            password=self.cleaned_data["password"],
            role=User.Role.USER,
            is_staff=False,
            is_active=True,
        )
