from django.urls import path

from api.ops import views
from api.ops.http import methods

urlpatterns = [
    path("healthz", methods(GET=views.healthz)),
    path("api/sync", methods(GET=views.list_syncs, POST=views.start_sync)),
    path("api/sync/<uuid:sync_id>", methods(GET=views.get_sync)),
    path("api/data", methods(GET=views.get_data)),
]

handler400 = "api.ops.http.bad_request"
handler404 = "api.ops.http.not_found"
handler500 = "api.ops.http.server_error"
