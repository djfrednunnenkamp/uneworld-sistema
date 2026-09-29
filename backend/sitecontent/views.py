import logging

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from users_api.permissions import has_any_perm

from .models import HomeContent, HomeDestinationCard, SiteContent
from .andamento import AndamentoIndisponivel, andamento
from .publicacao import FalhaNaPublicacao, PublicacaoNaoConfigurada, disparar_build_do_site
from .serializers import HomeContentSerializer, HomeDestinationCardSerializer, SiteContentSerializer

logger = logging.getLogger(__name__)


def _with_cards(obj):
    obj._ordered_cards = HomeDestinationCard.objects.all()
    return obj


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def home_content(request):
    if not has_any_perm(request.user, 'home_content_view', 'home_content_edit'):
        return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
    obj = HomeContent.get()
    if request.method == 'PATCH':
        if not has_any_perm(request.user, 'home_content_edit'):
            return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        ser = HomeContentSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        obj = HomeContent.get()
    return Response(HomeContentSerializer(_with_cards(obj)).data)


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def home_destination_card(request, slug):
    if not has_any_perm(request.user, 'home_content_edit'):
        return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
    try:
        obj = HomeDestinationCard.objects.get(destino_slug=slug)
    except HomeDestinationCard.DoesNotExist:
        return Response({'detail': 'Destino não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
    ser = HomeDestinationCardSerializer(obj, data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    ser.save()
    return Response(ser.data)


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def site_content(request):
    """Rodapé (toda página) + Especialidades + Trabalhe Conosco. Mesma
    permissão de `home_content` — é a mesma capacidade de "editar o site"
    vista do painel, só que outro pedaço do conteúdo."""
    if not has_any_perm(request.user, 'home_content_view', 'home_content_edit'):
        return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
    obj = SiteContent.get()
    if request.method == 'PATCH':
        if not has_any_perm(request.user, 'home_content_edit'):
            return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
        ser = SiteContentSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        obj = SiteContent.get()
    return Response(SiteContentSerializer(obj).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def publish_site(request):
    """Dispara o rebuild+deploy do `uneworld-lp` via GitHub Actions
    (`workflow_dispatch`). O site é estático e só lê a intranet no build — sem
    isto, salvar aqui não muda nada no ar até alguém dar push de código lá.

    Precisa de `GITHUB_TOKEN` (PAT com escopo `repo`+`workflow`) e
    `GITHUB_LP_REPO` (ex.: `PersonalizeIT/uneworld-lp`) no .env. Sem eles,
    devolve 501 — salvar continua funcionando, só o disparo automático que
    fica indisponível (dá pra publicar manualmente dando push/re-run no
    GitHub Actions do repositório enquanto isso)."""
    # `roteiros_publish` entra junto com `home_content_edit`: quem publica
    # roteiro precisa conseguir disparar o build, senão ativa o roteiro na
    # intranet e ele nunca chega ao ar — o site é estático e só lê a intranet
    # no build. Era o caso de 05/09: o roteiro 21 foi ativado e ficou fora do
    # site até alguém rodar o workflow na mão.
    if not has_any_perm(request.user, 'home_content_edit', 'roteiros_publish'):
        return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        disparar_build_do_site(f'manual, usuário {request.user.pk}')
    except PublicacaoNaoConfigurada:
        return Response(
            {'detail': 'Publicação automática não configurada (GITHUB_TOKEN/GITHUB_LP_REPO ausentes no servidor).'},
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )
    except FalhaNaPublicacao as e:
        return Response({'detail': str(e)}, status=status.HTTP_502_BAD_GATEWAY)

    return Response({'detail': 'Publicação disparada. Pode levar alguns minutos até aparecer no site.'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def publish_status(request):
    """Em que ponto está a publicação do site — a barra de progresso da
    intranet consulta isto enquanto o build roda. Ver `sitecontent/andamento.py`.

    Mesma permissão de quem pode disparar a publicação. Sem o token do GitHub
    configurado responde 501, e a barra não aparece."""
    if not has_any_perm(request.user, 'home_content_edit', 'roteiros_publish'):
        return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)
    try:
        return Response(andamento())
    except AndamentoIndisponivel:
        return Response({'detail': 'Publicação automática não configurada.'}, status=status.HTTP_501_NOT_IMPLEMENTED)
    except Exception:  # noqa: BLE001 — GitHub fora do ar não pode quebrar a tela
        logger.exception('[PUBLICAR SITE] falha ao consultar o andamento')
        return Response({'detail': 'Não foi possível consultar o andamento agora.'}, status=status.HTTP_502_BAD_GATEWAY)
