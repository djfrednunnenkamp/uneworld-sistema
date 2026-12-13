from rest_framework.routers import DefaultRouter
from django.urls import path
from .views import (PassengerViewSet, PassengerDocumentViewSet, DocumentRequestViewSet,
                    DocumentInProgressViewSet,
                    doc_request_info, doc_request_verify, doc_request_submit, doc_request_foto, doc_request_descartar,
                    doc_request_lugares)

router = DefaultRouter()
router.register('documents', PassengerDocumentViewSet, basename='passenger-document')
router.register('doc-requests', DocumentRequestViewSet, basename='passenger-doc-request')
# A marca de "este documento está sendo feito" (ver `DocumentInProgress`).
router.register('em-andamento', DocumentInProgressViewSet, basename='passenger-doc-progress')

# A PORTA PÚBLICA (sem login) vem ANTES do router: `''` casaria `doc/<token>`
# como se fosse o pk de um passageiro.
urlpatterns = [
    path('doc/<str:token>/', doc_request_info),
    path('doc/<str:token>/verificar/', doc_request_verify),
    path('doc/<str:token>/enviar/', doc_request_submit),
    # A foto começa a subir assim que é confirmada; `descartar` é o que a página
    # chama ao ser fechada (sendBeacon), para o arquivo não ficar esperando à toa.
    path('doc/<str:token>/foto/', doc_request_foto),
    path('doc/<str:token>/descartar/', doc_request_descartar),
    path('doc/<str:token>/lugares/', doc_request_lugares),
]

router.register('', PassengerViewSet, basename='passenger')
urlpatterns += router.urls
