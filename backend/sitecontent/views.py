import logging

import requests
from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from users_api.permissions import has_any_perm

from .models import HomeContent, HomeDestinationCard, SiteContent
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

    token = getattr(settings, 'GITHUB_TOKEN', '')
    repo = getattr(settings, 'GITHUB_LP_REPO', '')
    workflow = getattr(settings, 'GITHUB_LP_WORKFLOW', 'frontend-build-deploy.yml')
    branch = getattr(settings, 'GITHUB_LP_BRANCH', 'master')
    if not token or not repo:
        return Response(
            {'detail': 'Publicação automática não configurada (GITHUB_TOKEN/GITHUB_LP_REPO ausentes no servidor).'},
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )

    url = f'https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches'
    try:
        resp = requests.post(
            url,
            json={'ref': branch},
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/vnd.github+json',
            },
            timeout=15,
        )
    except requests.RequestException as e:
        logger.exception('[SITECONTENT PUBLISH] falha ao chamar o GitHub: %s', e)
        return Response({'detail': 'Falha ao contatar o GitHub.'}, status=status.HTTP_502_BAD_GATEWAY)

    if resp.status_code not in (200, 201, 204):
        logger.error('[SITECONTENT PUBLISH] GitHub respondeu %s: %s', resp.status_code, resp.text[:500])
        return Response({'detail': f'GitHub respondeu {resp.status_code}.'}, status=status.HTTP_502_BAD_GATEWAY)

    return Response({'detail': 'Publicação disparada. Pode levar alguns minutos até aparecer no site.'})
