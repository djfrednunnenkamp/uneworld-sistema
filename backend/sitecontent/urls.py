from django.urls import path

from . import views

urlpatterns = [
    path('home/', views.home_content, name='sitecontent-home'),
    path('home/cards/<str:slug>/', views.home_destination_card, name='sitecontent-home-card'),
    path('site/', views.site_content, name='sitecontent-site'),
    # Listas do site (parceiros, na mídia, fotos de capa).
    path('partners/', views.partners, name='sitecontent-partners'),
    path('partners/reorder/', views.partners_reorder, name='sitecontent-partners-reorder'),
    path('partners/<int:pk>/', views.partner_detail, name='sitecontent-partner'),
    path('press/', views.press, name='sitecontent-press'),
    path('press/reorder/', views.press_reorder, name='sitecontent-press-reorder'),
    path('press/<int:pk>/', views.press_detail, name='sitecontent-press-item'),
    path('hero-photos/', views.hero_photos, name='sitecontent-hero-photos'),
    path('hero-photos/reorder/', views.hero_photos_reorder, name='sitecontent-hero-photos-reorder'),
    path('hero-photos/<int:pk>/', views.hero_photo_detail, name='sitecontent-hero-photo'),
    path('publish/', views.publish_site, name='sitecontent-publish'),
    path('publish/status/', views.publish_status, name='sitecontent-publish-status'),
]
