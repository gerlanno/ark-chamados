from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("password/modal/", views.change_password_modal_view, name="change_password_modal"),
    path("password/change/", views.change_password_view, name="change_password"),
    path("users/modal/", views.users_modal_view, name="users_modal"),
    path("users/create/", views.user_create_view, name="user_create"),
    path("users/import/template/", views.user_import_template_view, name="user_import_template"),
    path("users/import/", views.user_import_csv_view, name="user_import_csv"),
    path("users/import/download/<str:token>/", views.user_import_download_view, name="user_import_download"),
    path("users/<int:user_id>/role/", views.user_change_role_view, name="user_change_role"),
    path("users/<int:user_id>/reset-password/", views.user_reset_password_view, name="user_reset_password"),
    path("users/<int:user_id>/toggle-active/", views.user_toggle_active_view, name="user_toggle_active"),
]
