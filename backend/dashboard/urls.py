from django.urls import path
from .views import dashboard_stats, dashboard_birthdays, dashboard_jobs

urlpatterns = [
    path('', dashboard_stats, name='dashboard-stats'),
    path('birthdays/', dashboard_birthdays, name='dashboard-birthdays'),
    path('jobs/', dashboard_jobs, name='dashboard-jobs'),
]
