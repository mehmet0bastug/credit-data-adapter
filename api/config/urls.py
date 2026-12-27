from django.urls import path

from api.ops.views import healthz

urlpatterns = [path("healthz", healthz)]
