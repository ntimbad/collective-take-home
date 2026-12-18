from django.urls import path

from . import views

urlpatterns = [
    path("api/transactions", views.transactions_view),
    path("api/sync", views.sync_view),
    path("api/categories", views.categories_view),
]
