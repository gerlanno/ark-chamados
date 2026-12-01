from django.contrib import admin
from django.db import connections
from django.http import JsonResponse
from django.urls import include, path


def healthz(request):
    """Healthcheck leve para o Coolify/Docker validando acesso ao SQLite."""
    try:
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
        return JsonResponse({"status": "ok"})
    except Exception:
        return JsonResponse({"status": "error"}, status=503)


urlpatterns = [
    path("healthz/", healthz, name="healthz"),
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("", include("apps.tickets.urls")),
]
