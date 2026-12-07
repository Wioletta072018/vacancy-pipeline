from django.contrib import admin
from django.urls import path
from django.views.generic import RedirectView

from control import views

admin.site.site_header = "Пайплайн вакансий — админка"
admin.site.site_title = "Пайплайн вакансий"
admin.site.index_title = "Управление скрапингом и скорингом"
admin.site.site_url = None
admin.site.enable_nav_sidebar = False  # таблицам нужна вся ширина

urlpatterns = [
    path("", RedirectView.as_view(url="/admin/", permanent=False)),
    path("healthz", views.healthz, name="healthz"),
    path("api/status", views.status_api, name="status-api"),
    path("api/run-requests/<int:pk>", views.run_request_api, name="run-request-api"),
    path("admin/", admin.site.urls),
]
