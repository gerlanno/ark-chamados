import json
import secrets

from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.tickets.zabbix import ZABBIX_USER_EMAIL

from .forms import ChangeOwnPasswordForm, CreateCommonUserForm, EmailLoginForm
from .importers import (
    UserImportError,
    build_template_csv,
    generate_random_password,
    import_users_from_csv,
)
from .models import User

_IMPORT_SESSION_KEY = "ark_last_user_import"


def _no_store(response):
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


def _managed_users():
    """Usuários visíveis na gestão de usuários; o usuário de sistema do Zabbix fica de fora."""
    return User.objects.exclude(email=ZABBIX_USER_EMAIL)


def _require_admin(user: User) -> None:
    if not user.is_authenticated or not user.is_admin:
        raise PermissionDenied("Apenas administradores podem gerenciar usuários.")


def _users_modal_context(
    feedback_message: str = "",
    feedback_type: str = "",
    *,
    import_error: str = "",
    import_summary: dict | None = None,
    import_download_url: str = "",
    reset_password_info: dict | None = None,
):
    return {
        "users_list": _managed_users().order_by("-is_active", "role", "name"),
        "roles": User.Role.choices,
        "feedback_message": feedback_message,
        "feedback_type": feedback_type,
        "import_error": import_error,
        "import_summary": import_summary,
        "import_download_url": import_download_url,
        "reset_password_info": reset_password_info,
    }


def login_view(request):
    """Tela de login fechada para colaboradores autorizados."""
    if request.user.is_authenticated:
        return redirect("tickets:dashboard")

    if request.method == "POST":
        form = EmailLoginForm(request=request, data=request.POST)
        if form.is_valid():
            login(request, form.get_user())
            next_url = request.POST.get("next") or request.GET.get("next") or ""
            if next_url and next_url.startswith("/"):
                return redirect(next_url)
            return redirect("tickets:dashboard")
    else:
        form = EmailLoginForm(request=request)

    return render(
        request,
        "accounts/login.html",
        {
            "form": form,
            "next": request.GET.get("next", ""),
        },
    )


@require_POST
@login_required
def logout_view(request):
    logout(request)
    return redirect("accounts:login")


@require_GET
@login_required
def change_password_modal_view(request):
    """Abre modal para qualquer colaborador autenticado alterar a própria senha."""
    return _no_store(render(request, "accounts/partials/change_password_modal.html"))


@require_POST
@login_required
def change_password_view(request):
    """Processa alteração da própria senha preservando a sessão ativa."""
    form = ChangeOwnPasswordForm(request.user, request.POST)
    if form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        return _no_store(
            render(
                request,
                "accounts/partials/change_password_modal.html",
                {"success_message": "Sua senha foi alterada com sucesso."},
            )
        )

    first_error = next(iter(form.errors.values()))[0] if form.errors else "Não foi possível alterar a senha."
    return _no_store(
        render(
            request,
            "accounts/partials/change_password_modal.html",
            {"error_message": first_error},
        )
    )


@require_GET
@login_required
def users_modal_view(request):
    _require_admin(request.user)
    return _no_store(render(request, "accounts/partials/users_modal.html", _users_modal_context()))


@require_POST
@login_required
def user_create_view(request):
    _require_admin(request.user)
    form = CreateCommonUserForm(request.POST)
    if form.is_valid():
        created = form.save()
        ctx = _users_modal_context(
            feedback_message=f'Usuário "{created.name}" criado com perfil {created.role_label}.',
            feedback_type="success",
        )
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    first_error = next(iter(form.errors.values()))[0] if form.errors else "Dados inválidos."
    ctx = _users_modal_context(feedback_message=first_error, feedback_type="error")
    ctx["form_data"] = request.POST
    return _no_store(render(request, "accounts/partials/users_modal.html", ctx))


@require_POST
@login_required
def user_change_role_view(request, user_id: int):
    """Permite ao Administrador alterar o perfil (Comum, Gestor, Administrador) de outros usuários."""
    _require_admin(request.user)
    target = get_object_or_404(_managed_users(), pk=user_id)
    new_role = (request.POST.get("role") or "").strip()

    valid_roles = {choice[0] for choice in User.Role.choices}
    if target.pk == request.user.pk or target.is_superuser:
        ctx = _users_modal_context(
            feedback_message="Não é permitido alterar o próprio perfil ou de superusuário por aqui.",
            feedback_type="error",
        )
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    if new_role not in valid_roles:
        ctx = _users_modal_context(
            feedback_message="Perfil selecionado é inválido.",
            feedback_type="error",
        )
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    target.role = new_role
    target.save(update_fields=["role", "updated_at"])
    ctx = _users_modal_context(
        feedback_message=f'Perfil de "{target.name}" alterado para {target.role_label}.',
        feedback_type="success",
    )
    return _no_store(render(request, "accounts/partials/users_modal.html", ctx))


@require_POST
@login_required
def user_reset_password_view(request, user_id: int):
    """Permite ao Administrador resetar a senha de outro usuário gerando nova senha aleatória."""
    _require_admin(request.user)
    target = get_object_or_404(_managed_users(), pk=user_id)

    if target.pk == request.user.pk:
        ctx = _users_modal_context(
            feedback_message='Para sua própria conta, utilize a opção "Alterar Senha" no cabeçalho.',
            feedback_type="error",
        )
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    new_password = generate_random_password(12)
    target.set_password(new_password)
    target.save(update_fields=["password", "updated_at"])

    ctx = _users_modal_context(
        reset_password_info={
            "name": target.name,
            "email": target.email,
            "password": new_password,
        }
    )
    return _no_store(render(request, "accounts/partials/users_modal.html", ctx))


@require_GET
@login_required
def user_import_template_view(request):
    """Disponibiliza CSV modelo (nome;email;perfil) para preenchimento em massa."""
    _require_admin(request.user)
    response = HttpResponse(build_template_csv(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="modelo-importacao-usuarios.csv"'
    return _no_store(response)


@require_POST
@login_required
def user_import_csv_view(request):
    """Importa usuários via CSV e prepara o CSV de retorno com as senhas geradas."""
    _require_admin(request.user)
    uploaded_file = request.FILES.get("csv_file")

    try:
        result = import_users_from_csv(uploaded_file)
    except UserImportError as exc:
        ctx = _users_modal_context(import_error=str(exc))
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    token = secrets.token_urlsafe(24)
    request.session[_IMPORT_SESSION_KEY] = {
        "token": token,
        "filename": result.filename,
        "csv_text": result.csv_text,
    }
    download_url = reverse("accounts:user_import_download", kwargs={"token": token})

    ctx = _users_modal_context(
        import_summary={
            "created": result.created_count,
            "skipped": result.skipped_count,
            "errors": result.error_count,
            "filename": result.filename,
        },
        import_download_url=download_url,
    )
    response = _no_store(render(request, "accounts/partials/users_modal.html", ctx))
    response["HX-Trigger-After-Settle"] = json.dumps({"arkTriggerDownload": download_url})
    return response


@require_GET
@login_required
def user_import_download_view(request, token: str):
    """Baixa o arquivo CSV de retorno contendo as senhas geradas na importação."""
    _require_admin(request.user)
    payload = request.session.get(_IMPORT_SESSION_KEY)
    if not isinstance(payload, dict) or not secrets.compare_digest(payload.get("token", ""), token):
        raise Http404("Arquivo de retorno da importação não encontrado ou expirado.")

    filename = payload.get("filename") or "ark-usuarios-importados.csv"
    csv_text = payload.get("csv_text") or ""
    response = HttpResponse(csv_text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return _no_store(response)


@require_POST
@login_required
def user_toggle_active_view(request, user_id: int):
    """Desativa ou reativa usuário preservando a integridade da auditoria."""
    _require_admin(request.user)
    target = get_object_or_404(_managed_users(), pk=user_id)

    if target.is_admin or target.pk == request.user.pk:
        ctx = _users_modal_context(
            feedback_message="Contas de administrador não podem ser desativadas por aqui.",
            feedback_type="error",
        )
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    target.is_active = not target.is_active
    target.save(update_fields=["is_active", "updated_at"])
    status_label = "reativado" if target.is_active else "desativado"
    ctx = _users_modal_context(
        feedback_message=f'Usuário "{target.name}" {status_label} com sucesso.',
        feedback_type="success",
    )
    return _no_store(render(request, "accounts/partials/users_modal.html", ctx))
