from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from .forms import CreateCommonUserForm, EmailLoginForm
from .models import User


def _no_store(response):
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


def _require_admin(user: User) -> None:
    if not user.is_authenticated or not user.is_admin:
        raise PermissionDenied("Apenas administradores podem gerenciar usuários.")


def _users_modal_context(feedback_message: str = "", feedback_type: str = ""):
    return {
        "users_list": User.objects.order_by("-is_active", "role", "name"),
        "feedback_message": feedback_message,
        "feedback_type": feedback_type,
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
            feedback_message=f'Usuário "{created.name}" criado com permissão de usuário comum.',
            feedback_type="success",
        )
        return _no_store(render(request, "accounts/partials/users_modal.html", ctx))

    first_error = next(iter(form.errors.values()))[0] if form.errors else "Dados inválidos."
    ctx = _users_modal_context(feedback_message=first_error, feedback_type="error")
    ctx["form_data"] = request.POST
    return _no_store(render(request, "accounts/partials/users_modal.html", ctx))


@require_POST
@login_required
def user_toggle_active_view(request, user_id: int):
    """Desativa ou reativa usuário comum preservando a integridade da auditoria."""
    _require_admin(request.user)
    target = get_object_or_404(User, pk=user_id)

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
