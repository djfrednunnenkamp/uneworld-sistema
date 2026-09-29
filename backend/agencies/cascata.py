"""A AGÊNCIA MANDA NO ACESSO DE QUEM É DELA.

Pedido do Fred (29/09/2026): *"se a agência está indisponível, os usuários dela
têm que ser bloqueados, não podem mais acessar o sistema; e se a agência é
deletada, o usuário dela também vai ser deletado. Cria essa regra no banco, que
seja cumprida"*.

O QUE "INDISPONÍVEL" QUER DIZER (decisão dele, 29/09): **só agência ATIVA abre a
porta**. Pendente é cadastro que ainda não foi aprovado, rascunho é cadastro
pela metade, inativa é o que o nome diz — nas três, ninguém da agência entra.

ONDE A REGRA MORA. Não é na tela: é num sinal do próprio modelo (`signals.py`),
que roda em QUALQUER caminho de escrita — a API, a importação de planilha, o
admin do Django, um `shell` às duas da manhã. Uma regra que só existe na tela é
uma regra que a próxima tela esquece. E, por cima disso, o login confere de
novo: mesmo que uma linha escape por algum caminho novo, a porta continua
fechada, com o motivo escrito na resposta.

DUAS COISAS QUE A REGRA NÃO FAZ, de propósito:

  · NÃO MEXE EM QUEM É DA CASA. Superusuário e staff com vínculo de agência
    (acontece com quem administra a agência de dentro) seguem entrando: a mesma
    definição de "equipe interna" de `users_api/equipe.py`.

  · NÃO DESFAZ DECISÃO SUA SOBRE UMA PESSOA. Quando a agência volta, voltam só
    os que ELA derrubou — marcados em `UserPermissions.situacao_pela_agencia`.
    Quem você bloqueou individualmente, por outro motivo, continua bloqueado.
    Sem essa marca, reativar uma agência devolveria acesso a quem foi tirado do
    ar de propósito, sem ninguém perceber.

QUEM ATENDE POR DUAS AGÊNCIAS só é bloqueado quando TODAS elas estão fora: a
pessoa ainda tem por que entrar enquanto uma das casas dela estiver de pé.
"""
from django.contrib.auth.models import User
from django.utils import timezone

#: As situações em que a agência abre a porta para os usuários dela.
SITUACOES_QUE_ABREM = ('active',)

#: O que a agência mandou fazer com o acesso da pessoa.
NADA       = ''
BLOQUEADO  = 'bloqueado'
EXCLUIDO   = 'excluido'


def agencia_esta_no_ar(agency) -> bool:
    """A agência abre a porta? Excluída, nunca; fora de 'Ativa', também não."""
    if agency is None:
        return False
    return (not getattr(agency, 'is_deleted', False)) and agency.status in SITUACOES_QUE_ABREM


def e_da_casa(user) -> bool:
    """Equipe interna não é governada pela agência (ver `users_api/equipe.py`)."""
    return bool(user.is_staff or user.is_superuser)


def situacao_que_a_agencia_manda(user) -> str:
    """O que as agências DESTA pessoa mandam fazer com o acesso dela.

    Sem vínculo nenhum, a agência não tem nada a dizer — e isso é diferente de
    "pode entrar": quem decide é o resto do sistema.
    """
    if e_da_casa(user):
        return NADA
    agencias = [v.agency for v in user.agency_memberships.select_related('agency').all()]
    agencias = [a for a in agencias if a is not None]
    if not agencias:
        return NADA
    if all(a.is_deleted for a in agencias):
        return EXCLUIDO
    if not any(agencia_esta_no_ar(a) for a in agencias):
        return BLOQUEADO
    return NADA


def aplicar_no_usuario(user) -> str:
    """Põe a conta no estado que as agências dela mandam. Devolve o que ficou.

    DUAS MARCAS, DUAS DECISÕES. `bloqueio_da_agencia` só é ligada quando é ESTA
    regra que apaga o acesso — se a pessoa já estava bloqueada à mão, a agência
    não reivindica o bloqueio, e portanto não o desfaz depois. O mesmo vale para
    a exclusão. Com uma marca só, reativar a agência ressuscitava quem você
    tinha tirado do ar de propósito (foi o que o teste mostrou).

    É IDEMPOTENTE: rodar de novo não muda nada, o que importa porque o sinal
    dispara a cada salvamento da agência.
    """
    from users_api.models import UserPermissions

    manda = situacao_que_a_agencia_manda(user)
    """A LINHA DE PERMISSÕES VEM DO BANCO, e não de `get_user_permissions`.

    Aquele ajudante MEMORIZA o registro na instância do usuário
    (`_uw_perms_cache`), para a mesma requisição não reler a tabela dez vezes.
    Ótimo dentro de uma requisição — péssimo aqui: este código roda num SINAL,
    em qualquer ponto do programa, e deixava para trás uma cópia envelhecida
    grudada num objeto que continua vivo. Quem concedesse uma permissão logo
    depois gravava no banco e continuava lendo a cópia velha — permissão
    concedida e negada ao mesmo tempo (quatro testes de reserva/passageiro
    mostraram isso).

    Pior: passar `user=` a um `get_or_create` faz o Django GUARDAR a linha nova
    dentro do próprio objeto do usuário (o cache da relação um-para-um). Foi o
    que quebrou os quatro testes — a permissão era concedida depois, no banco, e
    a requisição continuava lendo a linha de antes, com tudo desligado.

    Por isso aqui a busca é por `user_id`, que não amarra nada ao objeto; e no
    fim as DUAS memórias são desfeitas, para quem ler depois reler do banco —
    a única fonte que não mente.
    """
    perms = UserPermissions.objects.filter(user_id=user.pk).first()
    if perms is None:
        perms = UserPermissions.objects.create(user_id=user.pk)
    mudou_perms, mudou_user = [], []

    def marcar(campo, valor):
        if getattr(perms, campo) != valor:
            setattr(perms, campo, valor)
            mudou_perms.append(campo)

    if manda in (EXCLUIDO, BLOQUEADO):
        if manda == EXCLUIDO and not perms.is_deleted:
            perms.is_deleted = True
            perms.deleted_at = timezone.now()
            mudou_perms += ['is_deleted', 'deleted_at']
            marcar('exclusao_da_agencia', True)
        if manda == BLOQUEADO and perms.exclusao_da_agencia and perms.is_deleted:
            # A agência saiu da lixeira mas continua fora do ar: quem ELA
            # excluiu volta a existir — bloqueado.
            perms.is_deleted = False
            perms.deleted_at = None
            mudou_perms += ['is_deleted', 'deleted_at']
            marcar('exclusao_da_agencia', False)
        if user.is_active:
            user.is_active = False
            mudou_user.append('is_active')
            marcar('bloqueio_da_agencia', True)

    else:  # a agência não tem (mais) nada a mandar: desfaz só o que ela fez
        if perms.exclusao_da_agencia:
            if perms.is_deleted:
                perms.is_deleted = False
                perms.deleted_at = None
                mudou_perms += ['is_deleted', 'deleted_at']
            marcar('exclusao_da_agencia', False)
        if perms.bloqueio_da_agencia:
            if not user.is_active:
                user.is_active = True
                mudou_user.append('is_active')
            marcar('bloqueio_da_agencia', False)

    if mudou_perms:
        perms.save(update_fields=list(dict.fromkeys(mudou_perms)))
    if mudou_user:
        user.save(update_fields=mudou_user)
    # Nenhuma das duas memórias sobrevive a esta passagem (ver acima).
    if hasattr(user, '_uw_perms_cache'):
        del user._uw_perms_cache
    try:
        user._state.fields_cache.pop('permissions', None)
    except AttributeError:      # objeto sem `_state` (não deve acontecer)
        pass
    return manda


def aplicar_na_agencia(agency) -> int:
    """Reconcilia TODOS os usuários de uma agência. Devolve quantos mudaram.

    Percorre a lista em vez de fazer um `update()` em massa porque a decisão é
    por PESSOA: quem atende por duas agências pode continuar entrando, e quem
    foi bloqueado à mão não pode ser reativado de carona.
    """
    ids = list(agency.members.values_list('user_id', flat=True))
    if not ids:
        return 0
    mexidos = 0
    for user in User.objects.filter(id__in=ids).prefetch_related('agency_memberships__agency'):
        antes = (user.is_active, getattr(user, 'permissions', None) and user.permissions.is_deleted)
        aplicar_no_usuario(user)
        user.refresh_from_db(fields=['is_active'])
        if antes[0] != user.is_active:
            mexidos += 1
    return mexidos


def porque_nao_entra(user) -> str:
    """A frase que o login mostra quando é a agência que está barrando.

    Vazio quer dizer "não é a agência" — aí o motivo é outro, e quem responde é
    quem chamou.
    """
    manda = situacao_que_a_agencia_manda(user)
    if manda == NADA:
        return ''
    nomes = sorted({(v.agency.name or v.agency.company_name or 'sua agência')
                    for v in user.agency_memberships.select_related('agency').all()
                    if v.agency is not None})
    de_quem = nomes[0] if len(nomes) == 1 else 'suas agências'
    if manda == EXCLUIDO:
        return f'O cadastro de {de_quem} foi excluído. Fale com a operadora.'
    return f'{de_quem} está indisponível no momento. Fale com a operadora.'
