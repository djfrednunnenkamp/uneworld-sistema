"""ENTRAR NO DRIVE DE OUTRA PESSOA — pelo painel de Usuários.

O painel já mostrava QUANTO uma pessoa guarda ("Armazenamento"). Faltava ver O
QUÊ: o arquivo que estourou a cota, o documento que alguém precisa e está preso
na conta de quem saiu de férias, a foto de passaporte que não podia estar ali.

É um poder de outro tamanho, e por isso ele mora aqui, num lugar só, com quatro
degraus SEPARADOS — cada um é uma permissão própria, desligada por padrão:

    users_files_view          abrir a pasta da pessoa, navegar e baixar
    users_files_share         compartilhar um arquivo dela com outra pessoa
    users_files_delete        excluir UM arquivo (vai para a lixeira DELA)
    users_files_bulk_delete   excluir VÁRIOS de uma vez

Ver não é compartilhar, compartilhar não é excluir, e excluir um arquivo não é
varrer a pasta inteira num clique — quem tem uma coisa não ganha a outra de
brinde. `manage_users` NÃO abre esta porta: administrar contas (criar, bloquear,
trocar senha) é uma função; ler o que a pessoa guardou é outra.

Tudo aqui deixa rastro no log: abrir a pasta de alguém é um evento ("Visitou"),
e cada arquivo baixado/aberto já era registrado pelo próprio Drive.
"""
from django.contrib.auth.models import User
from django.db.models import Q
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

from audit.tracking import log_event
from users_api.permissions import has_any_perm

from .models import DriveNode
from .serializers import DriveNodeSerializer, _user_label


# ── A régua: quem pode o quê nos arquivos dos outros ─────────────────────────
def pode_ver(actor):
    """Abrir a pasta de outra pessoa e baixar o que está lá."""
    return has_any_perm(actor, 'users_files_view')


def pode_compartilhar(actor):
    return has_any_perm(actor, 'users_files_share')


def pode_excluir(actor):
    return has_any_perm(actor, 'users_files_delete')


def pode_excluir_em_massa(actor):
    """Excluir VÁRIOS numa tacada. Vem SOMADA a `pode_excluir`: quem pode varrer
    a pasta em massa obviamente precisa poder excluir um por um — o contrário,
    não."""
    return has_any_perm(actor, 'users_files_bulk_delete')


SEM_PERMISSAO = {'error': 'Sem permissão para ver os arquivos de outro usuário.'}


def _alvo(pk):
    return User.objects.filter(pk=pk).select_related('permissions').first()


def _no_do_usuario(dono, node_id, incluir_lixeira=False):
    """Um nó QUE É DAQUELE usuário. A checagem do dono não é detalhe: sem ela,
    o id de um arquivo de terceiro passado na URL abriria o arquivo errado com
    a permissão certa."""
    qs = DriveNode.objects.filter(pk=node_id, owner=dono)
    if not incluir_lixeira:
        qs = qs.filter(is_deleted=False)
    return qs.first()


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def arquivos_do_usuario(request, pk):
    """Os arquivos de um usuário, pasta por pasta.

    ?parent=<id>   entra numa pasta DELE
    ?deleted=1     a lixeira dele (só as raízes, como na tela do próprio Drive)
    """
    if not pode_ver(request.user):
        return Response(SEM_PERMISSAO, status=status.HTTP_403_FORBIDDEN)
    dono = _alvo(pk)
    if not dono:
        return Response({'error': 'Usuário não encontrado.'}, status=status.HTTP_404_NOT_FOUND)

    ctx = {'request': request}
    comum = ('owner',), ('shared_with__permissions', 'public_links')

    if request.query_params.get('deleted'):
        qs = (DriveNode.objects.filter(owner=dono, is_deleted=True)
              .filter(Q(parent__isnull=True) | Q(parent__is_deleted=False))
              .select_related(*comum[0]).prefetch_related(*comum[1])
              .order_by('-deleted_at'))
        pasta, trilha = None, []
    else:
        pasta = None
        parent_id = request.query_params.get('parent') or None
        if parent_id:
            pasta = _no_do_usuario(dono, parent_id)
            if not pasta or pasta.kind != 'folder':
                return Response({'error': 'Pasta não encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        qs = (DriveNode.objects.filter(owner=dono, is_deleted=False, parent=pasta)
              .select_related(*comum[0]).prefetch_related(*comum[1]))
        if pasta is None:
            # Na raiz, o que aparece são os itens soltos do Drive PESSOAL dele —
            # o espaço "Da empresa" é comum e tem a própria tela.
            qs = qs.filter(scope='pessoal')
        trilha = _trilha(pasta)

    # Abrir a pasta de alguém é um evento: fica no log com quem abriu e de quem.
    log_event('view', model_name='DriveNode', model_label='Arquivos do usuário',
              object_id=dono.id, object_repr=f'Arquivos de {_user_label(dono)}',
              user=request.user,
              changes={'Pasta': pasta.name if pasta else ('Excluídos' if request.query_params.get('deleted') else 'Meus arquivos (raiz)')})

    return Response({
        'user': {'id': dono.id, 'name': _user_label(dono), 'email': dono.email},
        'breadcrumb': trilha,
        'folder': ({'id': pasta.id, 'name': pasta.name} if pasta else None),
        'trash': bool(request.query_params.get('deleted')),
        'nodes': DriveNodeSerializer(qs, many=True, context=ctx).data,
        # O que a tela pode oferecer. Sem isto ela mostraria botões que o
        # servidor recusa — e quem clica não entende por quê.
        'pode': {
            'compartilhar': pode_compartilhar(request.user),
            'excluir': pode_excluir(request.user),
            'excluir_em_massa': pode_excluir(request.user) and pode_excluir_em_massa(request.user),
        },
    })


def _trilha(pasta):
    """Caminho até a pasta (a mais antiga primeiro), para o cabeçalho da tela."""
    out, n, visto = [], pasta, 0
    while n is not None and visto < 100:
        out.append({'id': n.id, 'name': n.name})
        n = n.parent
        visto += 1
    return list(reversed(out))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def compartilhar_arquivo(request, pk, node_id):
    """Compartilha um arquivo DA PESSOA com outros usuários.

    body: { shares: [{user, level}] } — level = view|comment|edit.
    Lista vazia = deixa de compartilhar com todo mundo.
    """
    if not pode_ver(request.user):
        return Response(SEM_PERMISSAO, status=status.HTTP_403_FORBIDDEN)
    if not pode_compartilhar(request.user):
        return Response({'error': 'Sem permissão para compartilhar arquivos de outro usuário.'},
                        status=status.HTTP_403_FORBIDDEN)
    dono = _alvo(pk)
    if not dono:
        return Response({'error': 'Usuário não encontrado.'}, status=status.HTTP_404_NOT_FOUND)
    node = _no_do_usuario(dono, node_id)
    if not node:
        return Response({'error': 'Arquivo não encontrado.'}, status=status.HTTP_404_NOT_FOUND)

    from .views import aplicar_compartilhamento
    erro = aplicar_compartilhamento(node, request.data, request.user,
                                    de_quem=_user_label(dono))
    if erro:
        return erro
    return Response(DriveNodeSerializer(node, context={'request': request}).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def excluir_arquivos(request, pk):
    """Manda arquivos da pessoa para a LIXEIRA DELA. body: { ids: [1, 2, …] }

    Um item exige `users_files_delete`. Mais de um exige TAMBÉM
    `users_files_bulk_delete` — apagar a pasta inteira de alguém num clique é
    justamente o estrago que a permissão separada existe para segurar.

    Vai para a lixeira, não para o vazio: a pessoa ainda pode restaurar, e o
    expurgo dos 30 dias segue valendo como em qualquer exclusão do Drive.
    """
    if not pode_ver(request.user):
        return Response(SEM_PERMISSAO, status=status.HTTP_403_FORBIDDEN)
    if not pode_excluir(request.user):
        return Response({'error': 'Sem permissão para excluir arquivos de outro usuário.'},
                        status=status.HTTP_403_FORBIDDEN)
    dono = _alvo(pk)
    if not dono:
        return Response({'error': 'Usuário não encontrado.'}, status=status.HTTP_404_NOT_FOUND)

    ids = request.data.get('ids')
    if not isinstance(ids, list):
        ids = [ids] if ids else []
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        return Response({'error': 'Lista de itens inválida.'}, status=status.HTTP_400_BAD_REQUEST)
    if not ids:
        return Response({'error': 'Nada para excluir.'}, status=status.HTTP_400_BAD_REQUEST)
    if len(ids) > 1 and not pode_excluir_em_massa(request.user):
        return Response({'error': 'Sem permissão para excluir vários arquivos de uma vez. '
                                  'Exclua um de cada vez ou peça a permissão de exclusão em massa.'},
                        status=status.HTTP_403_FORBIDDEN)

    nodes = list(DriveNode.objects.filter(pk__in=ids, owner=dono, is_deleted=False))
    if not nodes:
        return Response({'error': 'Nenhum dos itens foi encontrado nos arquivos deste usuário.'},
                        status=status.HTTP_404_NOT_FOUND)

    from . import trash
    from dashboard.signals import broadcast_drive
    for node in nodes:
        trash.soft_delete(node)
        log_event('delete', model_name='DriveNode',
                  model_label='Pasta' if node.kind == 'folder' else 'Documento',
                  object_id=node.id, object_repr=node.name, user=request.user,
                  changes={'Arquivo de': _user_label(dono),
                           'Excluído por': 'Painel de Usuários › Arquivos'})
    broadcast_drive()   # soft-delete usa bulk_update → sem signal automático
    return Response({'ok': True, 'excluidos': len(nodes)})
