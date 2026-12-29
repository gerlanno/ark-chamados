from .services import is_ticket_opening_blocked


def ticket_opening(request):
    """Expõe ``opening_blocked`` às telas (só para usuário logado: a tela de login não consulta o banco)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"opening_blocked": is_ticket_opening_blocked()}
