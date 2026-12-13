"""TODO E-MAIL QUE O SISTEMA MANDA — o catálogo, num lugar só.

Um e-mail é a única parte do sistema que sai de casa: chega no cliente, na
agência ou no telefone de quem trabalha aqui, e ninguém consegue "abrir a tela"
para conferir como ele ficou. Sem uma lista, saber quantos e-mails existem, o
que cada um diz e o que faz cada um sair exigia ler o código inteiro.

Aqui fica a lista, e ela é EXECUTÁVEL: cada item sabe renderizar o próprio
e-mail com dados de exemplo, chamando a MESMA função que o sistema chama de
verdade. Assim o retrato nunca é uma cópia desatualizada do template — é o
template.

Cada item diz também de QUEM ele é: `preferencia` aponta para o botão que liga e
desliga aquele e-mail, em `agenda/preferencias_de_email.py`. Um e-mail sem dono
não existe — o teste recusa. É assim que um e-mail criado amanhã aparece
sozinho nas duas telas de notificação (Minha conta › Notificações e Usuários ›
Editar perfil), em vez de sair de fininho sem ninguém poder recusá-lo.

`manage.py catalogo_de_emails` transforma isto em planilha, JSON e HTML.
`agenda/tests_catalogo_de_emails.py` quebra quando alguém cria um e-mail novo e
esquece de descrevê-lo aqui.
"""
from contextlib import contextmanager
from datetime import date, timedelta

from agenda import email_service as agenda_email
from users_api import email_service as users_email


@contextmanager
def _capturar(modulo):
    """Roda o envio sem enviar: guarda (assunto, html) que iriam para o serviço."""
    caixa = {}
    original = modulo._send

    def falso(to, subject, html, email_type='other', **resto):
        # `**resto` por desenho: o retrato tem de continuar saindo quando o
        # envio ganhar um parâmetro novo (foi o que aconteceu com `a_pedido`).
        # O catálogo descreve o e-mail, não a assinatura da função.
        caixa['assunto'] = subject
        caixa['html'] = html
        caixa['tipo'] = email_type
        return True

    modulo._send = falso
    try:
        yield caixa
    finally:
        modulo._send = original


# Data FIXA de referência. Com "hoje", cada geração produzia fotos diferentes só
# porque o dia mudou — e o repositório acumulava imagem nova sem nada ter
# mudado no e-mail. Com data fixa, regerar só muda o que o template mudou.
HOJE_DO_EXEMPLO = date(2027, 4, 15)


def _amanha(dias=0):
    return HOJE_DO_EXEMPLO + timedelta(days=dias)


# ── Os exemplos: dados plausíveis, nada real ────────────────────────────────

def _ex_convite():
    with _capturar(users_email) as caixa:
        users_email.send_invite('ana@exemplo.com.br', 'Ana',
                                'https://intranet.uneworld.com.br/aceitar-convite?token=exemplo',
                                'Maria Souza')
    return caixa


def _ex_link_do_material():
    """O e-mail do combo pré-viagem: o que viaja é o ENDEREÇO da pasta.

    O `aviso` é a linha que prepara quem recebe para a PORTA do outro lado —
    sem ela a pessoa clica esperando os arquivos, encontra um formulário e
    conclui que o link veio quebrado.
    """
    with _capturar(users_email) as caixa:
        users_email.send_public_link(
            'guia@exemplo.com.br', 'Combo pré-viagem — Alpes Europeus',
            'https://intranet.uneworld.com.br/p/exemplo-do-token',
            'Segue o material da viagem. Qualquer coisa me chame.',
            'Maria Souza', 4,
            'Para abrir, confirme seu CPF e sua data de nascimento '
            '(os mesmos do seu cadastro na viagem).')
    return caixa


def _ex_senha():
    with _capturar(users_email) as caixa:
        users_email.send_reset_password('ana@exemplo.com.br', 'Ana',
                                        'https://intranet.uneworld.com.br/redefinir-senha?token=exemplo')
    return caixa


# As formas de cada lista são as que os templates leem — se um campo mudar de
# nome, o retrato quebra aqui, no catálogo, e não na caixa de entrada de alguém.
def _prazos():
    return [{'passenger_name': 'Carlos Pereira', 'list_name': 'Itália Clássica'},
            {'passenger_name': 'Marina Alves', 'list_name': 'Itália Clássica'}]


def _tarefas():
    return [{'title': 'Pedir os passaportes que faltam', 'list_name': 'Itália Clássica',
             'created_by': 'Ana Souza'}]


def _aniversarios():
    return [{'name': 'Carlos Pereira', 'birth_date': '14/09/1984'}]


def _documentos_atrasados():
    return [{'passenger_name': 'Marina Alves', 'list_name': 'Itália Clássica',
             'documento': 'Passaporte', 'prazo': '02/04/2027', 'dias': 13,
             'marcado_por': 'Maria Souza'}]


def _ex_resumo_do_dia():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_daily_digest('ana@exemplo.com.br', _amanha(), _prazos(), _prazos(),
                                       _tarefas(), _aniversarios(), _documentos_atrasados())
    return caixa


def _eventos_do_calendario():
    return [
        {'type': 'trip', 'title': 'Portugal em maio', 'start': _amanha(9), 'end': _amanha(20),
         'subtitle': 'Saída de GRU · 31 passageiros'},
        {'type': 'deadline', 'title': 'Confirmação do grupo Itália', 'start': _amanha(2),
         'end': _amanha(2), 'subtitle': 'Lista: Itália Clássica'},
        {'type': 'birthday', 'title': 'Carlos Pereira', 'start': _amanha(1), 'end': _amanha(1),
         'subtitle': 'Faz 42 anos'},
    ]


def _ex_resumo_do_calendario():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_calendar_summary('ana@exemplo.com.br', 'Ana', _eventos_do_calendario(),
                                           'Seu resumo dos próximos dias',
                                           'Estes são os compromissos das próximas duas semanas.')
    return caixa


def _ex_lembrete_de_prazos():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_calendar_summary(
            'ana@exemplo.com.br', 'Ana',
            [e for e in _eventos_do_calendario() if e['type'] == 'deadline'],
            'Lembrete: prazos de confirmação nos próximos 3 dias',
            'Você tem prazos de confirmação vencendo nos próximos 3 dias.',
            email_type='reminder')
    return caixa


def _ex_prazos_hoje():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_deadline_reminder(['ana@exemplo.com.br'], _amanha(), _prazos(), days_ahead=0)
    return caixa


def _ex_prazos_em_dias():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_deadline_reminder(['ana@exemplo.com.br'], _amanha(2), _prazos(), days_ahead=2)
    return caixa


def _ex_pendencias():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_task_reminder(['ana@exemplo.com.br'], _amanha(), _tarefas())
    return caixa


def _ex_aniversarios():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_birthday_reminder(['ana@exemplo.com.br'], _amanha(), _aniversarios())
    return caixa


def _reserva():
    return [{'passenger_name': 'Carlos Pereira', 'list_name': 'Itália Clássica'},
            {'passenger_name': 'Marina Alves', 'list_name': 'Itália Clássica'}]


def _ex_reserva_responsavel():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_reservation_notice(
            'ana@exemplo.com.br', _reserva(), responsible_name='Ana Souza',
            list_name='Itália Clássica', itinerary='Itália Clássica — 12 dias',
            period='12/10/2027 a 23/10/2027', agency='Voss Travel',
            accommodation='Duplo', seats=2, created_by='Maria Souza')
    return caixa


def _ex_reserva_agencia():
    with _capturar(agenda_email) as caixa:
        agenda_email.send_reservation_notice(
            'agencia@exemplo.com.br', _reserva(), responsible_name='Ana Souza',
            list_name='Itália Clássica', itinerary='Itália Clássica — 12 dias',
            period='12/10/2027 a 23/10/2027', agency='Voss Travel',
            accommodation='Duplo', seats=2, created_by='Maria Souza', para_agencia=True)
    return caixa


# ── O catálogo ──────────────────────────────────────────────────────────────
# `funcao` é o nome da função que MONTA e manda o e-mail — é por ela que o teste
# de cobertura confere que nenhum e-mail novo ficou de fora.
EMAILS = [
    {
        'chave': 'convite',
        'preferencia': 'convite',
        'nome': 'Convite para acessar o sistema',
        'funcao': 'users_api.email_service.send_invite',
        'descricao': 'Dá as boas-vindas e leva ao endereço onde a pessoa cria a própria senha. '
                     'O link vale uma vez e expira; quem convidou aparece no texto.',
        'disparo': 'Ao CRIAR um usuário (Configurações › Usuários) e ao reenviar o convite. '
                   'Também sai sozinho quando uma agência é importada por planilha e o admin dela é provisionado.',
        'quem_recebe': 'A pessoa convidada',
        'exemplo': _ex_convite,
    },
    {
        'chave': 'redefinir-senha',
        'preferencia': 'redefinir-senha',
        'nome': 'Redefinição de senha',
        'funcao': 'users_api.email_service.send_reset_password',
        'descricao': 'Leva ao endereço de trocar a senha. O link é de uso único e tem prazo; '
                     'a cópia guardada no Log do Sistema sai com o token apagado.',
        'disparo': '"Esqueci minha senha" na tela de login, e quando um administrador dispara a '
                   'redefinição pela ficha do usuário.',
        'quem_recebe': 'O dono da conta',
        'exemplo': _ex_senha,
    },
    {
        'chave': 'link-do-material',
        'preferencia': 'link-do-material',
        'nome': 'Link de arquivos (combo pré-viagem)',
        'funcao': 'users_api.email_service.send_public_link',
        'descricao': 'Manda o ENDEREÇO de uma pasta guardada no sistema, nunca os arquivos: anexo '
                     'de dez megabytes é recusado por metade dos provedores e não se desliga '
                     'depois de mandado. Avisa também que haverá porta do outro lado — o material '
                     'do guia pede CPF e data de nascimento, e a senha, quando existe, NÃO vai '
                     'neste e-mail.',
        'disparo': 'Botão "Enviar link por e-mail" do combo pré-viagem (voucher da lista).',
        'quem_recebe': 'O guia da viagem, e quem mais for escrito no campo de e-mails',
        'exemplo': _ex_link_do_material,
    },
    {
        'chave': 'resumo-do-dia',
        'preferencia': ('prazos', 'pendencias', 'aniversarios', 'documentos-em-atraso'),
        'nome': 'Resumo do dia',
        'funcao': 'agenda.email_service.send_daily_digest',
        'descricao': 'Um e-mail só com tudo o que o dia tem: prazos que vencem hoje, prazos de '
                     'dois dias, documentos prometidos e não entregues, pendências e aniversários. '
                     'Existe para não mandar cinco e-mails.',
        'disparo': 'Automático, de hora em hora (agenda/scheduler.py), no horário que a pessoa '
                   'escolheu em Calendário › Preferências — uma vez por dia.',
        'quem_recebe': 'Quem ligou o resumo nas preferências do calendário',
        'exemplo': _ex_resumo_do_dia,
    },
    {
        'chave': 'resumo-do-calendario',
        'preferencia': 'resumo-do-calendario',
        'nome': 'Resumo do calendário',
        'funcao': 'agenda.email_service.send_calendar_summary',
        'descricao': 'Os compromissos dos próximos dias em forma de agenda: embarques, prazos e '
                     'aniversários, agrupados por data.',
        'disparo': 'Automático (mesma rotina do resumo do dia) e pelo botão "Enviar resumo agora" '
                   'no Calendário.',
        'quem_recebe': 'O usuário que pediu o resumo',
        'exemplo': _ex_resumo_do_calendario,
    },
    {
        'chave': 'lembrete-de-prazos',
        'preferencia': 'lembrete-de-prazos',
        'nome': 'Lembrete de prazos do calendário',
        'funcao': 'agenda.email_service.send_calendar_summary',
        'descricao': 'Só os prazos de confirmação que vencem nos próximos dias — o mesmo desenho do '
                     'resumo, com uma lista só dentro.',
        'disparo': 'Automático, pela rotina da agenda, na antecedência que a pessoa escolheu em '
                   'Minha conta › Notificações.',
        'quem_recebe': 'O usuário, pela própria agenda',
        'exemplo': _ex_lembrete_de_prazos,
    },
    {
        'chave': 'prazos-hoje',
        'preferencia': 'prazos',
        'nome': 'Prazos que vencem hoje',
        'funcao': 'agenda.email_service.send_deadline_reminder',
        'descricao': 'Lista os prazos de confirmação que vencem hoje, com a lista de passageiros '
                     'de cada um.',
        'disparo': 'Automático, pela rotina da agenda, para os destinatários de notificação da lista.',
        'quem_recebe': 'Os avisados da lista (e os fixos de Configurações)',
        'exemplo': _ex_prazos_hoje,
    },
    {
        'chave': 'prazos-em-dias',
        'preferencia': 'prazos',
        'nome': 'Prazos que vencem em X dias',
        'funcao': 'agenda.email_service.send_deadline_reminder',
        'descricao': 'O mesmo aviso de prazos, com antecedência — o texto e o selo mudam para o '
                     'número de dias que faltam.',
        'disparo': 'Automático, pela rotina da agenda, na antecedência configurada na lista.',
        'quem_recebe': 'Os avisados da lista (e os fixos de Configurações)',
        'exemplo': _ex_prazos_em_dias,
    },
    {
        'chave': 'pendencias',
        'preferencia': 'pendencias',
        'nome': 'Pendências que vencem hoje',
        'funcao': 'agenda.email_service.send_task_reminder',
        'descricao': 'As tarefas da lista de passageiros que vencem hoje, com o responsável de cada uma.',
        'disparo': 'Automático, pela rotina da agenda.',
        'quem_recebe': 'Os avisados da lista',
        'exemplo': _ex_pendencias,
    },
    {
        'chave': 'aniversarios',
        'preferencia': 'aniversarios',
        'nome': 'Aniversários de hoje',
        'funcao': 'agenda.email_service.send_birthday_reminder',
        'descricao': 'Quem faz aniversário hoje, com a agência de cada um — para a equipe cumprimentar.',
        'disparo': 'Automático, pela rotina da agenda.',
        'quem_recebe': 'Os avisados da lista (e os fixos de Configurações)',
        'exemplo': _ex_aniversarios,
    },
    {
        'chave': 'reserva-responsavel',
        'preferencia': 'reserva',
        'nome': 'Assentos reservados (responsável)',
        'funcao': 'agenda.email_service.send_reservation_notice',
        'descricao': 'Avisa que assentos foram reservados NO NOME da pessoa, com roteiro, período, '
                     'acomodação e quem fez a reserva.',
        'disparo': 'Ao reservar assentos numa lista de passageiros (aba Reservas / inscrição).',
        'quem_recebe': 'O responsável pela reserva',
        'exemplo': _ex_reserva_responsavel,
    },
    {
        'chave': 'reserva-agencia',
        'preferencia': 'reserva',
        'nome': 'Assentos reservados (agência)',
        'funcao': 'agenda.email_service.send_reservation_notice',
        'descricao': 'O mesmo fato, escrito para a agência: diz de quem é a reserva em vez de '
                     'tratar quem lê por responsável.',
        'disparo': 'Ao reservar assentos, junto com o aviso ao responsável, para os usuários da '
                   'agência da reserva.',
        'quem_recebe': 'Os usuários da agência',
        'exemplo': _ex_reserva_agencia,
    },
]


def _logo_visivel(html):
    """O logo do e-mail chega por CID (anexo) ou por URL do servidor — nenhum dos
    dois abre num arquivo solto no disco, e o retrato sairia com o ícone de
    imagem quebrada no lugar da marca. Aqui ele vira a própria imagem, embutida."""
    from agenda._logo import LOGO_B64_CONTENT, LOGO_CID
    from django.conf import settings
    embutido = f'data:image/png;base64,{LOGO_B64_CONTENT}'
    backend = (getattr(settings, 'BACKEND_URL', '') or '').rstrip('/')
    html = html.replace(f'cid:{LOGO_CID}', embutido)
    if backend:
        html = html.replace(f'{backend}/assets/logo.png', embutido)
    return html


def renderizar(item):
    """(assunto, html) do e-mail, montado pela função de verdade."""
    caixa = item['exemplo']()
    return caixa.get('assunto', ''), _logo_visivel(caixa.get('html', ''))
