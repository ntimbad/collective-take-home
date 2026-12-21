from django.urls import path

from . import views

urlpatterns = [
    path("api/transactions", views.transactions_view),
    path("api/transactions/<str:txn_id>", views.transaction_detail_view),
    path("api/sync", views.sync_view),
    path("api/sync/status", views.sync_status_view),
    path("api/sync/jobs/<int:job_id>", views.sync_job_view),
    path("api/categories", views.categories_view),
    path("api/summary", views.summary_view),
    path("api/summary/months", views.summary_months_view),
    path("api/review", views.review_view),
    path("api/review/count", views.review_count_view),
]
