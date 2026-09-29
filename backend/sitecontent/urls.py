from django.urls import path

from . import views

urlpatterns = [
    path('home/', views.home_content, name='sitecontent-home'),
    path('home/cards/<str:slug>/', views.home_destination_card, name='sitecontent-home-card'),
    path('site/', views.site_content, name='sitecontent-site'),
    path('publish/', views.publish_site, name='sitecontent-publish'),
    path('publish/status/', views.publish_status, name='sitecontent-publish-status'),
]
