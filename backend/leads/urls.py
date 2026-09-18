from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import LeadViewSet, capturar_lead

router = DefaultRouter()
router.register('', LeadViewSet, basename='lead')

# A porta pública vem ANTES do router: registrado na raiz (''), o router
# casaria `capturar/` como se fosse o pk de um lead.
urlpatterns = [
    path('capturar/', capturar_lead, name='lead-capturar'),
] + router.urls
