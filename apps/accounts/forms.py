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
    """Cadastro de usuário pelo Administrador com seleção de perfil."""

    name = forms.CharField(label="Nome completo", max_length=150)
    email = forms.EmailField(label="E-mail")
    password = forms.CharField(label="Senha", min_length=6, widget=forms.PasswordInput)
    role = forms.ChoiceField(label="Perfil", choices=User.Role.choices, required=False)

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

    def clean_role(self):
        return self.cleaned_data.get("role") or User.Role.USER

    def save(self) -> User:
        role = self.cleaned_data["role"]
        return User.objects.create_user(
            email=self.cleaned_data["email"],
            name=self.cleaned_data["name"],
            password=self.cleaned_data["password"],
            role=role,
            is_staff=False,
            is_active=True,
        )


class ChangeOwnPasswordForm(forms.Form):
    """Formulário para o usuário autenticado alterar a própria senha."""

    current_password = forms.CharField(label="Senha atual", widget=forms.PasswordInput)
    new_password = forms.CharField(label="Nova senha", min_length=6, widget=forms.PasswordInput)
    confirm_password = forms.CharField(label="Confirmar nova senha", min_length=6, widget=forms.PasswordInput)

    def __init__(self, user: User, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        current = self.cleaned_data.get("current_password") or ""
        if not self.user.check_password(current):
            raise forms.ValidationError("A senha atual informada está incorreta.")
        return current

    def clean(self):
        cleaned = super().clean()
        new_pwd = cleaned.get("new_password") or ""
        confirm_pwd = cleaned.get("confirm_password") or ""
        current_pwd = cleaned.get("current_password") or ""
        if new_pwd and confirm_pwd and new_pwd != confirm_pwd:
            raise forms.ValidationError("A confirmação da nova senha não confere.")
        if new_pwd and current_pwd and new_pwd == current_pwd:
            raise forms.ValidationError("A nova senha deve ser diferente da senha atual.")
        return cleaned

    def save(self) -> User:
        self.user.set_password(self.cleaned_data["new_password"])
        self.user.save(update_fields=["password", "updated_at"])
        return self.user
