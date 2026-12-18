from django.urls import include, path

from config import views

urlpatterns = [
    path("api/ping", views.ping),
    path("", include("transactions.urls")),
]
