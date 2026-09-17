from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import CurriculoViewSet, enviar_curriculo

router = DefaultRouter()
router.register('', CurriculoViewSet, basename='curriculo')

# A porta pública vem ANTES do router: registrado na raiz (''), o router
# casaria `enviar/` como se fosse o pk de um currículo.
urlpatterns = [
    path('enviar/', enviar_curriculo, name='curriculo-enviar'),
] + router.urls
