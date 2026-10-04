import logging

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from users_api.permissions import has_any_perm

from .models import (
    HomeContent, HomeDestinationCard, SiteContent,
    SiteHeroPhoto, SitePartner, SitePressItem,
)
from .andamento import AndamentoIndisponivel, andamento
from .publicacao import FalhaNaPublicacao, PublicacaoNaoConfigurada, disparar_build_do_site
from .serializers import (
    HomeContentSerializer, HomeDestinationCardSerializer, SiteContentSerializer,
    SiteHeroPhotoSerializer, SitePartnerSerializer, SitePressItemSerializer,
)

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


# ── Listas do site: parceiros, na mídia e fotos de capa ─────────────────────
#
# As três listas têm o mesmo CRUD, então a lógica mora nos helpers abaixo e
# cada rota só diz qual model/serializer usa. Mesma permissão do resto do app:
# ler = `home_content_view` OU `home_content_edit`; gravar = `home_content_edit`.
#
# NADA aqui dispara build do site (`publicacao.disparar_em_segundo_plano`): quem
# monta uma lista salva vários itens em sequência, e cada um viraria um deploy.
# O site muda quando alguém clica em "Publicar site" (`publish_site`).

def _sem_permissao():
    return Response({'detail': 'Sem permissão.'}, status=status.HTTP_403_FORBIDDEN)


def _vivos(model):
    return model.objects.filter(is_deleted=False).order_by('order', 'id')


def _lista(model, serializer_class):
    """A lista inteira, sem paginação: ativos e inativos (quem filtra
    `is_active` é o site), sem os excluídos."""
    return serializer_class(_vivos(model), many=True).data


def _colecao(request, model, serializer_class):
    if not has_any_perm(request.user, 'home_content_view', 'home_content_edit'):
        return _sem_permissao()
    if request.method == 'POST':
        if not has_any_perm(request.user, 'home_content_edit'):
            return _sem_permissao()
        ser = serializer_class(data=request.data)
        ser.is_valid(raise_exception=True)
        extra = {'created_by': request.user}
        if 'order' not in ser.validated_data:
            # Item novo entra no FIM da lista.
            ultimo = _vivos(model).aggregate(m=Max('order'))['m']
            extra['order'] = 0 if ultimo is None else ultimo + 1
        obj = ser.save(**extra)
        return Response(serializer_class(obj).data, status=status.HTTP_201_CREATED)
    return Response(_lista(model, serializer_class))


def _item(request, pk, model, serializer_class):
    if not has_any_perm(request.user, 'home_content_edit'):
        return _sem_permissao()
    try:
        obj = model.objects.get(pk=pk, is_deleted=False)
    except model.DoesNotExist:
        return Response({'detail': 'Item não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
    if request.method == 'DELETE':
        # Soft-delete (padrão do sistema): a linha e o arquivo ficam, só saem
        # da lista. Passa por save() para o Log registrar como "Apagado".
        obj.is_deleted = True
        obj.deleted_at = timezone.now()
        obj.save(update_fields=['is_deleted', 'deleted_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)
    ser = serializer_class(obj, data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    obj = ser.save()
    return Response(serializer_class(obj).data)


def _reordenar(request, model, serializer_class):
    """Corpo `{"ids": [3, 1, 2]}` → `order` vira o índice de cada id. Devolve a
    lista já na ordem nova."""
    if not has_any_perm(request.user, 'home_content_edit'):
        return _sem_permissao()
    ids = request.data.get('ids') if isinstance(request.data, dict) else None
    if not isinstance(ids, list):
        return Response({'detail': 'Envie "ids" como uma lista.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        if any(isinstance(i, bool) for i in ids):
            raise ValueError
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        return Response({'detail': 'Os "ids" precisam ser números.'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        for posicao, pk in enumerate(ids):
            model.objects.filter(pk=pk, is_deleted=False).update(order=posicao)
    if ids:
        # `update()` não passa pelo signal (e `order` fica fora do diff de
        # propósito) — a reordenação entra no Log como UM evento da lista.
        from audit.tracking import TRACKED_MODELS, log_event
        log_event('update', model_name=model.__name__, model_label=TRACKED_MODELS[model.__name__],
                  object_repr=str(model._meta.verbose_name_plural),
                  changes={'Ordem': {'antes': '—', 'depois': 'itens reordenados'}})
    return Response(_lista(model, serializer_class))


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def partners(request):
    """Parceiros e certificações (carrossel de logos do Sobre Nós)."""
    return _colecao(request, SitePartner, SitePartnerSerializer)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def partner_detail(request, pk):
    return _item(request, pk, SitePartner, SitePartnerSerializer)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def partners_reorder(request):
    return _reordenar(request, SitePartner, SitePartnerSerializer)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def press(request):
    """Na mídia (cards de matérias da imprensa do Sobre Nós)."""
    return _colecao(request, SitePressItem, SitePressItemSerializer)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def press_detail(request, pk):
    return _item(request, pk, SitePressItem, SitePressItemSerializer)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def press_reorder(request):
    return _reordenar(request, SitePressItem, SitePressItemSerializer)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def hero_photos(request):
    """Fotos de capa (catálogo rotativo dos banners). Lista vazia = o site usa
    o catálogo embutido nele."""
    return _colecao(request, SiteHeroPhoto, SiteHeroPhotoSerializer)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def hero_photo_detail(request, pk):
    return _item(request, pk, SiteHeroPhoto, SiteHeroPhotoSerializer)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def hero_photos_reorder(request):
    return _reordenar(request, SiteHeroPhoto, SiteHeroPhotoSerializer)
