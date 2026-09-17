from datetime import timedelta

from django.db.models import Count
from django.utils import timezone
from rest_framework import filters, status, viewsets
from rest_framework.decorators import (
    action, api_view, authentication_classes, permission_classes, throttle_classes,
)
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.filtroDeData import data_do_filtro
from core.pagination import StandardResultsPagination
from core.search import AccentInsensitiveSearchFilter
from core.soft_delete import SoftDeleteViewSetMixin
from core.throttling import LeadSubmitRateThrottle, client_ip
from users_api.permissions import RequirePermission

from .models import Lead
from .serializers import LeadPublicoSerializer, LeadSerializer

VIEW_PERMS = ['leads_view', 'leads_edit']


@api_view(['POST'])
@authentication_classes([])          # sem sessão do outro lado — e sem CSRF, por consequência
@permission_classes([AllowAny])
@throttle_classes([LeadSubmitRateThrottle])
def capturar_lead(request):
    """A porta pública: o formulário do site posta aqui.

    É a PRIMEIRA vez que o navegador de um visitante fala com esta API — até
    hoje o site só lia a intranet durante o build, logado com uma conta de
    leitura (ver docs/ARQUITETURA.md). Por isso ela é uma view solta, e não
    uma action do ViewSet: o que é aberto ao mundo fica escrito num lugar só,
    com a lista de campos fechada no `LeadPublicoSerializer` e nada de
    `ModelViewSet` por perto que possa ganhar um método por herança.

    O que protege:
    - `LeadSubmitRateThrottle` por IP (ver core/throttling.py);
    - a armadilha `website` no serializer, para o robô que respeita o limite;
    - a lista fechada de campos — `status`, `responsavel` e `observacoes` são
      do atendimento interno e não existem aqui.

    A resposta é sempre a mesma e não devolve o registro criado: quem posta
    daqui não tem por que saber o id de nada, e a armadilha precisa responder
    como se tivesse funcionado — um robô que recebe erro tenta de novo, um
    robô que recebe sucesso vai embora.
    """
    dados = LeadPublicoSerializer(data=request.data, context={
        'ip': client_ip(request),
        'user_agent': (request.META.get('HTTP_USER_AGENT') or '')[:300],
    })
    if not dados.is_valid():
        return Response({'detail': 'Não foi possível registrar o contato.',
                         'errors': dados.errors}, status=status.HTTP_400_BAD_REQUEST)

    # Caiu na armadilha: responde como se tivesse gravado, e não grava.
    if (dados.validated_data.get('website') or '').strip():
        return Response({'ok': True}, status=status.HTTP_201_CREATED)

    dados.save()
    return Response({'ok': True}, status=status.HTTP_201_CREATED)


class LeadViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    """Os leads dentro da intranet. Mesmo padrão dos treinamentos: soft-delete
    via mixin, paginação padrão, busca acento-insensível.

    Sem `create`: lead não se cadastra à mão, ele CHEGA — quem cria é a
    `capturar_lead` acima. Deixar o POST aberto aqui daria dois caminhos de
    entrada para o mesmo dado, e o de dentro nasceria sem `ip`/`origem`.
    """
    queryset = Lead.objects.all()
    serializer_class = LeadSerializer
    pagination_class = StandardResultsPagination
    filter_backends = [AccentInsensitiveSearchFilter, filters.OrderingFilter]
    search_fields = ['nome', 'email', 'telefone', 'cidade', 'empresa', 'roteiro_titulo']
    ordering_fields = ['nome', 'perfil', 'origem', 'status', 'created_at']
    ordering = ['-created_at']
    http_method_names = ['get', 'patch', 'delete', 'head', 'options', 'post']

    def get_permissions(self):
        a = self.action
        if a in ('update', 'partial_update'):
            return [RequirePermission('leads_edit')()]
        if a in ('destroy', 'restore', 'bulk'):
            return [RequirePermission('leads_delete')()]
        if a in ('list', 'retrieve', 'resumo'):
            return [RequirePermission(*VIEW_PERMS)()]
        return super().get_permissions()

    def create(self, request, *args, **kwargs):
        return Response(
            {'detail': 'Lead não é cadastrado à mão: ele chega pelo formulário do site.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def get_queryset(self):
        qs = super().get_queryset().select_related('responsavel', 'roteiro')
        p = self.request.query_params
        for campo in ('perfil', 'origem', 'status'):
            if p.get(campo):
                qs = qs.filter(**{campo: p[campo].strip()})
        if p.get('roteiro'):
            # O id vem da query string: texto que não é número derrubava a
            # listagem com 500 na hora de montar a consulta.
            if not p['roteiro'].strip().isdigit():
                raise ValidationError({'roteiro': 'Roteiro inválido.'})
            qs = qs.filter(roteiro_id=int(p['roteiro']))
        # Intervalo por data de chegada — é como o comercial pensa a lista
        # ("o que entrou esta semana"), e é o filtro da tela. A data é conferida
        # antes de ir ao ORM (ver core/filtroDeData.py).
        de, ate = data_do_filtro(p, 'de'), data_do_filtro(p, 'ate')
        if de:
            qs = qs.filter(created_at__date__gte=de)
        if ate:
            qs = qs.filter(created_at__date__lte=ate)
        return qs

    @action(detail=False, methods=['get'])
    def resumo(self, request):
        """Os números do topo da tela, contados no banco.

        Vem de um endpoint próprio, e não de `len()` sobre a lista carregada,
        porque a lista é paginada e filtrada: os cards precisam falar do
        conjunto inteiro, senão "12 novos" viraria "12 novos nesta página".
        """
        base = Lead.objects.filter(is_deleted=False)
        hoje = timezone.localdate()

        def por(campo):
            return {r[campo]: r['n'] for r in base.values(campo).annotate(n=Count('id'))}

        return Response({
            'total': base.count(),
            'novos': base.filter(status='novo').count(),
            'hoje': base.filter(created_at__date=hoje).count(),
            'semana': base.filter(created_at__date__gte=hoje - timedelta(days=6)).count(),
            'por_status': por('status'),
            'por_perfil': por('perfil'),
            'por_origem': por('origem'),
        })
