from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from gastos.views import webhook_stripe

urlpatterns = [
    path("stripe/webhook/", webhook_stripe, name="webhook_stripe"),
    path(settings.ADMIN_URL, admin.site.urls),
    path("cuentas/", include("cuentas.urls")),
    path("cuentas/", include("allauth.urls")),
    path("plataforma/", include("organizaciones.urls_plataforma")),
    path("o/<slug:slug>/", include("gastos.urls")),
    path("", include("organizaciones.urls")),
    path("", include("paginas.urls")),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if "debug_toolbar" in settings.INSTALLED_APPS:
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += debug_toolbar_urls()
