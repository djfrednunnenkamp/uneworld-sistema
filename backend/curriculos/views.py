from datetime import timedelta
from urllib.parse import quote

from django.db.models import Count
from django.http import FileResponse, Http404
from django.utils import timezone
from rest_framework import filters, status, viewsets
from rest_framework.decorators import (
    action, api_view, authentication_classes, parser_classes,
    permission_classes, throttle_classes,
)
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.filtroDeData import data_do_filtro
from core.pagination import StandardResultsPagination
from core.search import AccentInsensitiveSearchFilter
from core.soft_delete import SoftDeleteViewSetMixin
from core.throttling import CurriculoSubmitRateThrottle, client_ip
from users_api.permissions import RequirePermission

from .models import Curriculo
from .serializers import CurriculoPublicoSerializer, CurriculoSerializer

VIEW_PERMS = ['curriculos_view', 'curriculos_edit']


@api_view(['POST'])
@authentication_classes([])          # sem sessão do outro lado — e sem CSRF, por consequência
@permission_classes([AllowAny])
@throttle_classes([CurriculoSubmitRateThrottle])
@parser_classes([MultiPartParser, FormParser])
def enviar_curriculo(request):
    """A porta pública do "Trabalhe conosco".

    Diferente da porta dos leads, esta recebe ARQUIVO de quem não está logado
    — o que a coloca junto do envio de documento do passageiro como uma das
    duas portas do sistema em que um anônimo escreve um arquivo no disco. Daí
    o teto de envios por IP ser mais apertado, o tamanho ter limite e o tipo
    ser conferido pelos bytes (ver serializers.py).

    A resposta é sempre a mesma e não devolve o registro: quem posta daqui não
    tem por que saber o id de nada.
    """
    dados = CurriculoPublicoSerializer(data=request.data, context={
        'ip': client_ip(request),
        'user_agent': (request.META.get('HTTP_USER_AGENT') or '')[:300],
    })
    if not dados.is_valid():
        return Response({'detail': 'Não foi possível registrar a candidatura.',
                         'errors': dados.errors}, status=status.HTTP_400_BAD_REQUEST)

    # Caiu na armadilha: responde como se tivesse gravado, e não grava.
    if (dados.validated_data.get('website') or '').strip():
        return Response({'ok': True}, status=status.HTTP_201_CREATED)

    dados.save()
    return Response({'ok': True}, status=status.HTTP_201_CREATED)


class CurriculoViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """Os currículos dentro da intranet.

    Sem `create`: candidatura não se cadastra à mão, ela chega pelo site.
    """
    queryset = Curriculo.objects.all()
    serializer_class = CurriculoSerializer
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields = ['nome', 'email', 'telefone', 'cidade']
    ordering_fields = ['nome', 'status', 'created_at']
    ordering = ['-created_at']
    # Igual aos leads: sem PUT. A triagem mexe em três campos (situação,
    # responsável, observações) e isso é PATCH; o PUT exigiria mandar a
    # candidatura inteira de volta para trocar uma situação. O POST fica pelas
    # ações `restore` e `bulk` — o `create` responde 405 logo abaixo.
    http_method_names = ['get', 'patch', 'delete', 'head', 'options', 'post']

    def get_permissions(self):
        a = self.action
        if a in ('update', 'partial_update'):
            return [RequirePermission('curriculos_edit')()]
        if a in ('destroy', 'restore', 'bulk'):
            return [RequirePermission('curriculos_delete')()]
        if a in ('list', 'retrieve', 'resumo', 'arquivo'):
            return [RequirePermission(*VIEW_PERMS)()]
        return super().get_permissions()

    def create(self, request, *args, **kwargs):
        return Response(
            {'detail': 'Currículo não é cadastrado à mão: ele chega pelo site.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def get_queryset(self):
        qs = super().get_queryset().select_related('responsavel')
        p = self.request.query_params
        if p.get('status'):
            qs = qs.filter(status=p['status'].strip())
        if p.get('area'):
            qs = qs.filter(areas__icontains=p['area'].strip())
        # A data é conferida antes de ir ao ORM (ver core/filtroDeData.py).
        de, ate = data_do_filtro(p, 'de'), data_do_filtro(p, 'ate')
        if de:
            qs = qs.filter(created_at__date__gte=de)
        if ate:
            qs = qs.filter(created_at__date__lte=ate)
        return qs

    @action(detail=True, methods=['get'])
    def arquivo(self, request, pk=None):
        """Baixa o currículo.

        O FileField mora no storage privado justamente para não ter URL
        própria: este é o ÚNICO caminho até o arquivo, e ele passa pela
        permissão como qualquer outro endpoint.

        Sempre `attachment` + `octet-stream`, nunca inline. Um .docx com bytes
        de HTML servido inline executaria na origem da API — é o mesmo cuidado
        que o Drive toma na leitura, e aqui é mais fácil: currículo não precisa
        abrir dentro da página, precisa ser baixado.
        """
        obj = self.get_object()
        if not obj.arquivo:
            raise Http404
        try:
            fh = obj.arquivo.open('rb')
        except Exception:
            raise Http404

        from core.nomesDeDownload import content_disposition, nome_de_curriculo
        nome = nome_de_curriculo(obj)
        resp = FileResponse(fh, content_type='application/octet-stream')
        resp['Content-Disposition'] = content_disposition(nome)
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp

    @action(detail=False, methods=['get'])
    def resumo(self, request):
        """Os números do topo da tela, contados no banco — a lista é paginada e
        filtrada, e os cards falam do conjunto inteiro."""
        base = Curriculo.objects.filter(is_deleted=False)
        hoje = timezone.localdate()

        por_area = {}
        for chave, _ in Curriculo.AREAS:
            por_area[chave] = base.filter(areas__icontains=chave).count()

        return Response({
            'total': base.count(),
            'novos': base.filter(status='novo').count(),
            'hoje': base.filter(created_at__date=hoje).count(),
            'semana': base.filter(created_at__date__gte=hoje - timedelta(days=6)).count(),
            'por_status': {r['status']: r['n']
                           for r in base.values('status').annotate(n=Count('id'))},
            'por_area': por_area,
        })
