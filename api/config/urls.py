from django.urls import path

from api.ops import views
from api.ops.http import methods

urlpatterns = [
    path("healthz", methods(GET=views.healthz)),
    path("api/me", methods(GET=views.me)),
    path("api/sync", methods(GET=views.list_syncs, POST=views.start_sync)),
    path("api/sync/<uuid:sync_id>", methods(GET=views.get_sync)),
    path("api/data", methods(GET=views.get_data)),
    path("api/profiling", methods(GET=views.get_profiling)),
    path("api/validation", methods(GET=views.get_validation)),
    path("api/portfolio", methods(GET=views.get_portfolio)),
    path("api/mappings", methods(GET=views.get_mappings)),
    path("api/upload", methods(POST=views.upload)),
]

handler400 = "api.ops.http.bad_request"
handler404 = "api.ops.http.not_found"
handler500 = "api.ops.http.server_error"
