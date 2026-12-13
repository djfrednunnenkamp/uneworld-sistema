"""QUEM QUER RECEBER O QUÊ — a caixa das preferências de e-mail.

`agenda/catalogo_de_emails.py` diz QUAIS e-mails o sistema manda. Aqui fica a
outra metade da história: quais deles a pessoa pode desligar, o que ela precisa
poder ver para receber, e o que sai sempre.

TRÊS REGRAS, e elas valem para TODO E-MAIL NOVO:

1. Nasce LIGADO. Quem entra no sistema recebe tudo o que lhe diz respeito —
   ninguém deveria precisar descobrir uma tela de preferências para ficar
   sabendo das coisas. Quem quiser menos, desliga.
2. Pode ser DESLIGADO a qualquer hora: por quem recebe (Minha conta ›
   Notificações) ou por quem administra (Usuários › Editar perfil). Os dois
   mexem na mesma chave — não existe "ligado numa tela e desligado na outra".
3. Sem a PERMISSÃO, não existe. A pessoa não vê o botão e não recebe o e-mail.
   Um aviso de aniversário de passageiro para quem não pode ver passageiro
   seria um vazamento com cara de gentileza — e um botão desligado para sempre
   só ensinaria a pessoa a procurar o que ela não pode ter.

A exceção é o e-mail que É o sistema falando com a conta — convite e
redefinição de senha — e o que alguém mandou DE PROPÓSITO para aquela pessoa
(o link dos arquivos). Esses aparecem na lista, com a razão escrita e sem
botão: desligar o primeiro é perder a chave de casa, e sumir com o segundo
faria quem clicou "enviar" jurar que o sistema está quebrado.

Onde isto é OBEDECIDO: no `_send` dos dois serviços de e-mail
(`agenda/email_service.py` e `users_api/email_service.py`). O filtro fica lá, e
não em cada lugar que manda e-mail, porque a regra precisa valer também para o
caminho que alguém escrever amanhã sem ler este arquivo.
"""
from django.contrib.auth import get_user_model

from users_api.permissions import has_any_perm

# ── A caixa ──────────────────────────────────────────────────────────────────
# chave       — como a preferência é guardada (não mude depois de solta).
# nome/desc   — o que a pessoa lê nas duas telas.
# grupo       — o título em cima do bloco, nas duas telas.
# permissoes  — QUALQUER uma basta. Vazio = todo mundo pode receber.
# padrao      — começa ligado? É True em tudo, de propósito (regra 1). Está
#               aqui para que mudar a decisão de um e-mail seja mudar uma
#               palavra, e não caçar `if` espalhado.
# sempre      — sai de qualquer jeito; `motivo` é o que a tela escreve no lugar
#               do botão.
# controles   — campos extras que a tela mostra quando está ligado
#               ('hora_diaria', 'hora_resumo', 'frequencia').
# tipos       — os `email_type` do EmailLog que esta preferência governa. É por
#               aqui que o `_send` sabe de quem é o e-mail que está saindo.
PREFERENCIAS = [
    {
        'chave': 'prazos',
        'nome': 'Prazos de confirmação',
        'descricao': 'Passageiros com prazo de confirmação vencendo hoje ou em 2 dias.',
        'grupo': 'Avisos diários',
        'permissoes': ('lists_view',),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': ('hora_diaria',),
        'tipos': ('deadline',),
    },
    {
        'chave': 'pendencias',
        'nome': 'Pendências',
        'descricao': 'Tarefas das listas de passageiros com prazo vencendo hoje.',
        'grupo': 'Avisos diários',
        'permissoes': ('lists_view',),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': ('hora_diaria',),
        'tipos': ('task',),
    },
    {
        'chave': 'documentos-em-atraso',
        'nome': 'Documentos fora do prazo',
        'descricao': 'Passageiros que prometeram entregar um documento e passaram da data combinada.',
        'grupo': 'Avisos diários',
        'permissoes': ('lists_view',),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': ('hora_diaria',),
        # SEM TIPO PRÓPRIO: este aviso não é um e-mail, é uma SEÇÃO do resumo do
        # dia ('daily_digest'), montada em `agenda/scheduler.py` já com o que
        # cada pessoa quis. Quem monta é que decide se a seção entra; não há o
        # que o filtro do `_send` pudesse pegar aqui sem apagar o e-mail inteiro.
        'tipos': (),
    },
    {
        'chave': 'aniversarios',
        'nome': 'Aniversários de passageiros',
        'descricao': 'Quem faz aniversário hoje, para a equipe cumprimentar.',
        'grupo': 'Avisos diários',
        # Data de nascimento é dado pessoal: quem não pode abrir a ficha
        # completa do passageiro também não recebe a lista por e-mail.
        'permissoes': ('passengers_view_full',),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': ('hora_diaria',),
        'tipos': ('birthday',),
    },
    {
        'chave': 'resumo-do-calendario',
        'nome': 'Resumo do calendário',
        'descricao': 'Os próximos embarques, prazos e aniversários da sua agenda, de tempos em tempos.',
        'grupo': 'Calendário',
        'permissoes': ('calendar_view',),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': ('frequencia', 'hora_resumo'),
        'tipos': ('digest',),
    },
    {
        'chave': 'lembrete-de-prazos',
        'nome': 'Lembrete de prazos do calendário',
        'descricao': 'Só os prazos de confirmação que vencem nos próximos dias, com a antecedência que você escolher.',
        'grupo': 'Calendário',
        'permissoes': ('calendar_view',),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': ('dias_de_antecedencia', 'hora_resumo'),
        'tipos': ('reminder',),
    },
    {
        'chave': 'reserva',
        'nome': 'Assentos reservados',
        'descricao': 'O comprovante de uma reserva feita no seu nome, ou na agência em que você está.',
        'grupo': 'Reservas',
        # SEM permissão de propósito: é a reserva DA PESSOA. Exigir
        # `reservas_view` calaria justamente o responsável de agência que só
        # entra no sistema para receber este papel.
        'permissoes': (),
        'padrao': True, 'sempre': False, 'motivo': '',
        'controles': (),
        'tipos': ('reservation',),
    },
    {
        'chave': 'link-do-material',
        'nome': 'Link de arquivos (combo pré-viagem)',
        'descricao': 'O endereço da pasta com o material da viagem, quando alguém envia para você.',
        'grupo': 'Enviados por alguém',
        'permissoes': (),
        'padrao': True, 'sempre': True,
        'motivo': 'Alguém digita o seu endereço e clica em enviar — este e-mail é o resultado daquele clique.',
        'controles': (),
        'tipos': ('public_link',),
    },
    {
        'chave': 'convite',
        'nome': 'Convite para acessar o sistema',
        'descricao': 'O endereço onde você cria a sua senha, na entrada.',
        'grupo': 'Conta e acesso',
        'permissoes': (),
        'padrao': True, 'sempre': True,
        'motivo': 'É a chave da sua conta: sem ele não há como entrar pela primeira vez.',
        'controles': (),
        'tipos': ('invite',),
    },
    {
        'chave': 'redefinir-senha',
        'nome': 'Redefinição de senha',
        'descricao': 'O endereço de uso único para trocar a senha.',
        'grupo': 'Conta e acesso',
        'permissoes': (),
        'padrao': True, 'sempre': True,
        'motivo': 'É a chave da sua conta: desligar seria ficar sem como voltar a entrar.',
        'controles': (),
        'tipos': ('reset_password',),
    },
]

POR_CHAVE = {p['chave']: p for p in PREFERENCIAS}

# email_type → preferência. Um tipo que não está aqui não é filtrado (ver
# `TIPOS_SEM_FILTRO`), e o teste cobra que a lista não cresça sozinha.
PREF_POR_TIPO = {tipo: p for p in PREFERENCIAS for tipo in p['tipos']}

# Os dois tipos que o filtro NÃO toca, e por quê:
#   daily_digest — é o envelope do resumo do dia, montado em
#                  `agenda/scheduler.py` já com o que CADA pessoa quer dentro
#                  (prazos, pendências e aniversários são escolhidos lá, um a
#                  um). Filtrar o envelope aqui apagaria o e-mail inteiro por
#                  causa de uma seção desligada.
#   other        — o que ninguém classificou. Não tem dono, não tem botão.
TIPOS_SEM_FILTRO = ('daily_digest', 'other')


# ── Leitura ──────────────────────────────────────────────────────────────────

def _desligados(user):
    """As chaves que ESTA pessoa desligou. Sem registro de preferências = nada
    desligado: quem nunca abriu a tela recebe tudo (regra 1)."""
    pref = getattr(user, 'calendar_preference', None)
    if pref is None:
        return set()
    return {c for c in (pref.emails_desligados or []) if isinstance(c, str)}


def pode_ver(user, pref):
    """A pessoa pode SABER que este e-mail existe? (é a mesma resposta de pode
    receber, tirando a escolha dela)."""
    if not pref['permissoes']:
        return True
    return has_any_perm(user, *pref['permissoes'])


def pode_receber(user, chave):
    pref = POR_CHAVE.get(chave)
    if pref is None:
        return True                      # e-mail sem dono na caixa: não se cala
    if not pode_ver(user, pref):
        return False
    if pref['sempre']:
        return True
    return chave not in _desligados(user)


def mapa_do_usuario(user):
    """{chave: ligado} de tudo o que esta pessoa pode ver."""
    desligados = _desligados(user)
    return {p['chave']: (p['sempre'] or p['chave'] not in desligados)
            for p in PREFERENCIAS if pode_ver(user, p)}


def para_o_front(user):
    """A caixa inteira com o estado DESTA pessoa.

    Vai tudo, inclusive o que ela não pode ver (`visivel: False`), por um motivo
    prático: a tela de Usuários mexe nas permissões e nos e-mails no MESMO
    formulário. Quem acabou de marcar "ver ficha completa do passageiro" precisa
    ver o botão de aniversários aparecer ali, antes de salvar — e quem desmarcou,
    vê-lo sumir. Esconder no servidor obrigaria a recarregar a tela para
    descobrir o que mudou. Quem decide de verdade continua sendo o servidor, na
    hora de salvar e na hora de enviar.
    """
    desligados = _desligados(user)
    return [{**item,
             'visivel': pode_ver(user, POR_CHAVE[item['chave']]),
             'ligado':  item['sempre'] or item['chave'] not in desligados}
            for item in catalogo()]


def catalogo():
    """A caixa inteira, como o front a lê (sem funções, sem tuplas)."""
    return [{
        'chave':      p['chave'],
        'nome':       p['nome'],
        'descricao':  p['descricao'],
        'grupo':      p['grupo'],
        'permissoes': list(p['permissoes']),
        'padrao':     p['padrao'],
        'sempre':     p['sempre'],
        'motivo':     p['motivo'],
        'controles':  list(p['controles']),
    } for p in PREFERENCIAS]


# ── Escrita ──────────────────────────────────────────────────────────────────

def aplicar_mapa(pref, mapa, user=None):
    """Guarda {chave: ligado} como a lista do que está DESLIGADO.

    Guardar o que está desligado (e não o que está ligado) é o que faz a regra 1
    valer para o futuro: um e-mail criado amanhã não está em lista nenhuma e,
    por isso, nasce ligado para todo mundo — inclusive para quem salvou esta
    tela ontem.

    O que não entra: chave que não existe, e-mail que sai sempre, e e-mail que
    a pessoa não pode ver (ninguém desliga pelo lado de fora o que não é dela).
    """
    user = user or pref.user
    atual = {c for c in (pref.emails_desligados or []) if isinstance(c, str)}
    for chave, ligado in (mapa or {}).items():
        p = POR_CHAVE.get(chave)
        if p is None or p['sempre'] or not pode_ver(user, p):
            continue
        if ligado:
            atual.discard(chave)
        else:
            atual.add(chave)
    # Chave que saiu do catálogo não fica entulhando o registro.
    return sorted(c for c in atual if c in POR_CHAVE)


# ── O filtro que vale na hora do envio ───────────────────────────────────────

def filtrar_destinatarios(emails, email_type, a_pedido=False):
    """Tira da lista quem desligou este e-mail — ou quem não pode recebê-lo.

    Endereço que não é de ninguém do sistema PASSA: é gente de fora (o guia da
    viagem, o e-mail solto cadastrado numa lista), que não tem tela de
    preferências e não pode ser silenciada por não ter uma.

    `a_pedido` é o botão que a própria pessoa acabou de apertar ("enviar o
    resumo agora"). A preferência diz o que chega SOZINHO; ela nunca pode
    engolir um e-mail que alguém pediu de dedo — a pessoa ficaria olhando para
    uma tela que diz "enviado" e para uma caixa de entrada vazia. A permissão,
    essa continua valendo: pedir não cria acesso.
    """
    pref = PREF_POR_TIPO.get(email_type)
    if pref is None or pref['sempre']:
        return list(emails)

    limpos = [e for e in emails if e]
    if not limpos:
        return []

    User = get_user_model()
    alvos = {e.strip().lower() for e in limpos}
    base = User.objects.select_related('permissions', 'calendar_preference')
    donos = {}
    for u in base.filter(email__in=limpos):
        donos[(u.email or '').strip().lower()] = u
    # `email__in` compara letra a letra em alguns bancos: quem cadastrou o
    # endereço com uma maiúscula no meio não pode escapar do filtro por isso.
    faltam = alvos - set(donos)
    if faltam:
        from django.db.models import Q
        q = Q()
        for f in faltam:
            q |= Q(email__iexact=f)
        for u in base.filter(q):
            donos[(u.email or '').strip().lower()] = u

    saida = []
    for e in limpos:
        dono = donos.get(e.strip().lower())
        if dono is None:
            saida.append(e)
        elif a_pedido and pode_ver(dono, pref):
            saida.append(e)
        elif pode_receber(dono, pref['chave']):
            saida.append(e)
    return saida
