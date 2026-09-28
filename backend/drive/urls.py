from django.urls import path
from rest_framework.routers import DefaultRouter
from .views import (DriveNodeViewSet, drive_document_callback, drive_oo_download,
                    drive_public_entrar, drive_public_file, drive_public_info,
                    drive_public_thumb, drive_public_zip)

router = DefaultRouter()
router.register(r'', DriveNodeViewSet, basename='drive')

# Callback e download do OnlyOffice vêm ANTES das rotas do router (que capturam
# /<pk>/) para não serem confundidos com uma action/detalhe do viewset.
urlpatterns = [
    path('<int:pk>/callback/', drive_document_callback, name='drive-document-callback'),
    path('oo-download/', drive_oo_download, name='drive-oo-download'),
    # Link público: aberto por quem não tem login. Antes do router pelo mesmo
    # motivo das rotas acima — /p/<token>/ não é um id de nó.
    path('p/<str:token>/info/', drive_public_info, name='drive-public-info'),
    # A porta da senha vem ANTES do arquivo: `p/<token>/` casa com qualquer
    # coisa e engoliria esta rota se ela viesse depois.
    path('p/<str:token>/entrar/', drive_public_entrar, name='drive-public-entrar'),
    path('p/<str:token>/thumb/', drive_public_thumb, name='drive-public-thumb'),
    path('p/<str:token>/zip/', drive_public_zip, name='drive-public-zip'),
    path('p/<str:token>/', drive_public_file, name='drive-public-file'),
    *router.urls,
]
