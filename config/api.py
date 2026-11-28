from django.contrib.admin.views.decorators import staff_member_required
from ninja import NinjaAPI
from ninja.security import SessionAuth

api = NinjaAPI(
    title="BET API",
    version="1.0.0",
    urls_namespace="api",
    auth=SessionAuth(),
    docs_decorator=staff_member_required,
)

api.add_router("/users/", "bet_app.apps.users.api.views.router")
api.add_router(
    "/auth/",
    "bet_app.apps.users.api.views.router",
    tags=["auth"],
    url_name_prefix="auth",
)
