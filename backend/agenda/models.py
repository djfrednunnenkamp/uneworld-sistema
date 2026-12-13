from django.conf import settings
from django.db import models


class CalendarPreference(models.Model):
    DIGEST_FREQ_CHOICES = [
        ('daily',  'Diário'),
        ('weekly', 'Semanal'),
    ]

    SIDE_PANEL_POSITION_CHOICES = [
        ('left',  'Esquerda'),
        ('right', 'Direita'),
    ]

    user                 = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='calendar_preference')
    # Legado: quem manda no resumo e no lembrete agora é `emails_desligados`
    # ('resumo-do-calendario' e 'lembrete-de-prazos'). A FREQUÊNCIA, o horário e
    # a antecedência continuam valendo — são o "como", não o "se".
    digest_enabled       = models.BooleanField('Resumo automático por e-mail (legado)', default=False)
    digest_frequency     = models.CharField('Frequência do resumo', max_length=10, choices=DIGEST_FREQ_CHOICES, default='daily')
    reminder_enabled     = models.BooleanField('Lembrete de prazos por e-mail (legado)', default=False)
    reminder_days_before = models.PositiveSmallIntegerField('Avisar com quantos dias de antecedência', default=3)
    # ── O QUE A PESSOA DESLIGOU ───────────────────────────────────────────
    # A lista do que ela NÃO quer receber (chaves de
    # `agenda/preferencias_de_email.py`). É o avesso de uma lista de assinaturas,
    # e de propósito: e-mail novo não está em lista nenhuma e, por isso, nasce
    # LIGADO para todo mundo — inclusive para quem salvou esta tela ano passado.
    # Os três campos abaixo são o modelo antigo (opt-in, desligado por padrão) e
    # não mandam mais em nada; ficam só até a próxima limpeza de colunas.
    emails_desligados        = models.JSONField('E-mails que o usuário desligou', default=list,
                                                blank=True, db_default=[])
    receive_deadline_emails  = models.BooleanField('Receber e-mails de prazos de confirmação (legado)', default=False)
    receive_task_emails      = models.BooleanField('Receber e-mails de pendências (legado)', default=False)
    receive_birthday_emails  = models.BooleanField('Receber e-mails de aniversários de passageiros (legado)', default=False)
    side_panel_enabled   = models.BooleanField('Exibir painel lateral do calendário', default=True)
    side_panel_position  = models.CharField('Posição do painel lateral', max_length=5, choices=SIDE_PANEL_POSITION_CHOICES, default='right')
    TIME_FORMAT_CHOICES = [('24h', '24 horas'), ('12h', '12 horas (AM/PM)')]
    time_format          = models.CharField('Formato de horário', max_length=3, choices=TIME_FORMAT_CHOICES, default='24h')
    # Layout preferido do formulário de contrato — separado para criar e editar.
    CONTRACT_LAYOUT_CHOICES = [('steps', 'Passo a passo'), ('full', 'Completo')]
    contract_create_layout = models.CharField('Layout ao criar contrato', max_length=6, choices=CONTRACT_LAYOUT_CHOICES, default='steps')
    contract_edit_layout   = models.CharField('Layout ao editar contrato', max_length=6, choices=CONTRACT_LAYOUT_CHOICES, default='full')
    # Ao APROVAR um contrato na revisão, o que fazer com a lista de passageiros —
    # PREFERÊNCIA PESSOAL de cada usuário (aba separada [padrão] / mesma aba / não abrir).
    REVIEW_OPEN_CHOICES = [('new_tab', 'Abrir em aba separada'), ('same_tab', 'Abrir na mesma aba'), ('none', 'Não abrir')]
    contract_review_open_mode = models.CharField('Ao aprovar contrato, abrir a lista', max_length=10, choices=REVIEW_OPEN_CHOICES, default='new_tab')
    # Moedas que o usuário escolheu ver na faixa de câmbio da Visão Geral
    # (lista de IDs de ConfigExchangeRate). Vazio = usa as favoritas globais.
    dashboard_currencies = models.JSONField('Moedas do câmbio no painel', default=list, blank=True)
    # Cores personalizadas usadas recentemente na aba Lâminas (lista de '#RRGGBB',
    # a mais recente primeiro). Persistidas no perfil (não só no navegador).
    lamina_recent_colors = models.JSONField('Cores recentes das lâminas', default=list, blank=True)
    # Favoritos da aba Lâminas. `null` = nunca inicializado (o front semeia os
    # padrões no primeiro uso); uma lista (mesmo vazia) = escolha do usuário
    # (respeitada — um item removido não volta sozinho).
    lamina_favorite_patterns     = models.JSONField('Estampas favoritas', null=True, blank=True, default=None)
    lamina_recent_patterns       = models.JSONField('Estampas recentes', default=list, blank=True)
    lamina_favorite_recommended  = models.JSONField('Paletas recomendadas favoritas', null=True, blank=True, default=None)
    # Templates de tema favoritos — referências unificadas ('builtin:<key>',
    # 'rec:<key>', 'mine:<id>'). null = nunca inicializado (semeia os padrões).
    lamina_favorite_themes       = models.JSONField('Templates de tema favoritos', null=True, blank=True, default=None)
    # Intervalo do gráfico de câmbio da Visão Geral.
    DASHBOARD_RANGE_CHOICES = [('week', '1 semana'), ('month', '1 mês'), ('6months', '6 meses'), ('year', '1 ano')]
    dashboard_chart_range = models.CharField('Intervalo do gráfico de câmbio', max_length=8,
                                             choices=DASHBOARD_RANGE_CHOICES, default='week')
    # Status das listas que o usuário quer ver no card "Listas de Passageiros
    # recentes" da Visão Geral. Subconjunto de ['ongoing','aberta','fechada'].
    # Vazio = mostra todas.
    dashboard_list_statuses = models.JSONField('Status das listas no painel', default=list, blank=True)
    # Ordem das abas do detalhe do roteiro escolhida pelo usuário (lista de chaves,
    # ex.: ['destinos','voo','valores',...]). Vazio = ordem padrão do sistema.
    itinerary_tab_order  = models.JSONField('Ordem das abas do roteiro', default=list, blank=True)
    contract_tab_order   = models.JSONField('Ordem das abas dos contratos', default=list, blank=True)
    # Colunas da lista do Drive (Meus Documentos), com ordem e visibilidade
    # escolhidas pelo usuário: [{"key":"modified","on":true}, ...]. Vazio = padrão.
    drive_columns        = models.JSONField('Colunas da lista do Drive', default=list, blank=True)
    # Ordem dos itens da barra lateral escolhida pelo usuário (lista de rotas,
    # ex.: ['/contratos','/roteiros',...]). Só reordena; a visibilidade continua
    # sendo pela permissão. Vazio = ordem padrão do sistema.
    nav_order            = models.JSONField('Ordem da barra lateral', default=list, blank=True)
    # Itens da barra lateral que o usuário escondeu (lista de rotas). A permissão
    # ainda manda; isto é uma ocultação puramente pessoal e reversível.
    nav_hidden           = models.JSONField('Itens escondidos da barra lateral', default=list, blank=True)
    # Mostrar os cabeçalhos de bloco na barra lateral (CADASTROS, PACOTES…).
    # Ligado por padrão: os blocos ajudam quem está aprendendo o sistema. Quem já
    # sabe onde tudo fica prefere a lista corrida, que cabe mais itens na tela —
    # e essa é uma preferência de olho, não de permissão.
    nav_groups           = models.BooleanField('Mostrar blocos na barra lateral', default=True)
    # ── O CURSO DENTRO DO SISTEMA ─────────────────────────────────────────
    # As telas cujo guia a pessoa já viu (chaves de `utils/roteirosDoGuia.js`).
    # Vive no servidor, e não no navegador: quem aprendeu no computador da
    # agência não vai reaprender tudo ao abrir no celular, e quem nunca viu
    # continua sendo convidado onde quer que entre.
    # ── AS FONTES DO CALENDÁRIO QUE A PESSOA LIGOU/DESLIGOU ─────────────
    # O mapa {chave: ligada} das "agendas" da barra lateral do calendário
    # (viagens, prazos, pendências, aniversários, eventos…), como no Google
    # Agenda. Chave AUSENTE = ligada: fonte nova nasce visível para todo
    # mundo, inclusive para quem salvou esta tela ano passado — o mesmo
    # raciocínio de 'emails_desligados'. As chaves moram no front
    # ('utils/fontesDoCalendario.js'), que é quem desenha a lista.
    calendar_fontes      = models.JSONField('Fontes visíveis no calendário', default=dict,
                                            blank=True, db_default={})
    guias_vistos         = models.JSONField('Guias que o usuário já viu', default=list,
                                            blank=True, db_default=[])
    # "Pare de me oferecer o guia" — a pessoa continua podendo abri-lo pelo
    # botão de ajuda, que é o que separa calar de tirar.
    guia_oferta          = models.BooleanField('Oferecer o guia em telas novas', default=True,
                                               db_default=True)
    # Como a barra lateral aparece. São três jeitos porque são três hábitos
    # diferentes: quem lê os nomes, quem já decorou os ícones e quer a tela toda
    # para o conteúdo, e quem prefere a barra fora do caminho até precisar dela.
    #   aberta    → largura inteira, com os nomes (padrão)
    #   icones    → só os ícones, numa faixa estreita; o nome vem no hover
    #   escondida → fora da tela; aparece ao encostar o mouse na lateral
    NAV_MODE_CHOICES = [('aberta', 'Aberta'), ('icones', 'Só ícones'), ('escondida', 'Escondida')]
    nav_mode             = models.CharField('Aparência da barra lateral', max_length=10,
                                            choices=NAV_MODE_CHOICES, default='aberta')
    # Colunas das tabelas de lista (ordem + visibilidade) por tabela:
    # {"contracts":[{"key":"payer","on":true},...], "passengers":[...], ...}.
    # A 1ª coluna de cada tabela é fixa e não entra aqui. Vazio = padrão.
    table_columns        = models.JSONField('Colunas das tabelas', default=dict, blank=True)
    # Nº de colunas da grade da Galeria escolhido pelo usuário. 0 = automático
    # (responsivo, padrão); 1..N = quantidade fixa de colunas.
    gallery_columns      = models.PositiveSmallIntegerField('Colunas da galeria', default=0)
    # Quantos passageiros por página na IMPRESSÃO da lista (PDF e HTML). 35 é a
    # folha apertada que o guia carrega — e a letra de 7 pt que ela exige. Quem
    # imprime para conferir no balcão, para mandar ao hotel ou para quem não
    # enxerga letra miúda pede menos linhas, e a folha inteira cresce junto
    # (`utils/linhasPorPaginaDaLista.js` refaz a conta do espaço da página).
    # É preferência de OLHO e de PESSOA, não da lista: a mesma viagem é
    # impressa pelo guia e pelo escritório, e cada um enxerga o que enxerga.
    # `db_default`: servidor com código antigo continua inserindo preferências
    # sem conhecer a coluna.
    list_rows_per_page   = models.PositiveSmallIntegerField(
        'Linhas por página na impressão da lista', default=35, db_default=35)
    # Com que APARÊNCIA os mapas abrem para este usuário (mapa do roteiro, prévia
    # do lugar, mapa do log). É preferência de olho, e de PESSOA: quem gosta de
    # ver o relevo de verdade abre no satélite, quem quer ler nomes de rua abre
    # no claro. O padrão é o satélite porque é o que mais informa sobre o lugar
    # sem ninguém precisar configurar nada. As chaves são as mesmas do front
    # (`utils/mapTiles.js`) e as mesmas que já viviam no navegador — quem já
    # tinha escolhido não perde a escolha.
    MAP_STYLE_CHOICES = [('claro', 'Claro'), ('colorido', 'Colorido'),
                         ('satelite', 'Satélite'), ('ruas', 'Ruas'),
                         ('ilustrado', 'Ilustrado')]
    map_style            = models.CharField('Aparência dos mapas', max_length=12,
                                            choices=MAP_STYLE_CHOICES, default='satelite')
    # Cores das abas dos Vouchers, por status: {"geral":"#RRGGBB","em_edicao":..,
    # "publicado":..,"finalizado":..}. Chave ausente/vazia = cor padrão do tema.
    voucher_tab_colors   = models.JSONField('Cores das abas dos vouchers', default=dict, blank=True)
    # Escolhas do pop-up "Prompt da lâmina com IA" (roteiro › Imagens e vídeos):
    # formato, direção de arte, composição, densidade, chamada, paleta/cores,
    # blocos de conteúdo, modo das inclusões e modo de preço. São do USUÁRIO, não
    # do roteiro — quem configurou uma vez abre qualquer roteiro já do seu jeito.
    # Vazio = padrões do sistema. O que depende do roteiro (cidades em destaque,
    # inclusões escolhidas, oferta) e os textos livres NÃO ficam aqui.
    lamina_prompt        = models.JSONField('Configurações do prompt da lâmina', default=dict, blank=True)
    # Escolhas do pop-up "Gerar slides" (barra do roteiro): público, tom, tamanho
    # do deck, formato, forma de entrega, idioma e quais slides entram. Também são
    # do USUÁRIO — as fotos marcadas e a oferta ficam de fora, porque pertencem a
    # UM roteiro e não fariam sentido no próximo.
    slides_prompt        = models.JSONField('Configurações do prompt de slides', default=dict, blank=True)
    # Presets do "Copiar dados" da lista de passageiros: cada um é um conjunto
    # salvo de campos + totais + formato, com um nome dado por quem o criou
    # ([{'nome': 'Aérea', 'campos': [...], 'totais': [...], 'formato': 'tabela'}]).
    # São do USUÁRIO e não da lista: quem monta a planilha da companhia aérea
    # monta a mesma em toda viagem, e a escolha não pertence a nenhuma delas.
    copy_presets         = models.JSONField('Presets de cópia da lista', default=list, blank=True)
    digest_send_hour     = models.IntegerField('Horário de envio do resumo do calendário', default=8)
    send_hour            = models.IntegerField('Horário de envio das notificações diárias', default=8)
    last_digest_sent     = models.DateField('Último resumo enviado em', null=True, blank=True)
    last_reminder_sent   = models.DateField('Último lembrete enviado em', null=True, blank=True)
    last_daily_sent      = models.DateField('Último resumo diário enviado em', null=True, blank=True)
    updated_at           = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = 'Preferência de calendário'
        verbose_name_plural = 'Preferências de calendário'

    def __str__(self):
        return f'Preferências de {self.user}'


class CalendarEvent(models.Model):
    """Evento criado À MÃO no calendário — reunião, prazo combinado, lembrete.

    Pedido do Fred (07/10/2026): *"a gente vai poder criar eventos num dia
    específico… uma reunião, que dia termina a revisão… com a descrição, o
    lugar… se é um evento privado fica só pra mim, ou eu crio um evento que é
    pra todo mundo"* — o gesto do Google Agenda, dentro do sistema.

    O que ele NÃO é: viagem, prazo de confirmação, pendência e aniversário
    continuam NASCENDO dos cadastros (collect_events) — este modelo guarda só
    o que não existe em lugar nenhum do sistema e alguém quis marcar no
    calendário. É a peça que faltava da matriz de fontes, e é deliberadamente
    genérico (tipo + visibilidade + dia/hora/local/descrição) para crescer por
    DADO, não por coluna: um tipo novo de evento amanhã é uma choice nova, não
    uma tabela nova.

    VISIBILIDADE tem dois degraus de propósito — 'privado' (só quem criou) e
    'todos' (a operadora inteira). Um terceiro degrau ("algumas pessoas")
    exigiria convite, aceite e sincronização; quando for preciso, entra como
    um M2M ao lado sem mexer nestes dois.
    """

    KIND_CHOICES = [
        ('evento',   'Evento'),
        ('reuniao',  'Reunião'),
        ('prazo',    'Prazo'),
        ('lembrete', 'Lembrete'),
    ]
    VISIBILITY_CHOICES = [
        ('privado', 'Só para mim'),
        ('todos',   'Todos da operadora'),
    ]

    created_by  = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                    related_name='calendar_events', verbose_name='Criado por')
    title       = models.CharField('Título', max_length=200)
    kind        = models.CharField('Tipo', max_length=10, choices=KIND_CHOICES, default='evento')
    visibility  = models.CharField('Visibilidade', max_length=10, choices=VISIBILITY_CHOICES, default='privado')
    date        = models.DateField('Dia', db_index=True)
    # Evento de vários dias: null = um dia só. Hora: null = dia inteiro.
    end_date    = models.DateField('Até o dia', null=True, blank=True)
    start_time  = models.TimeField('Começa às', null=True, blank=True)
    end_time    = models.TimeField('Termina às', null=True, blank=True)
    location    = models.CharField('Local', max_length=200, blank=True)
    description = models.TextField('Descrição', blank=True)
    created_at  = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at  = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        ordering            = ['date', 'start_time', 'id']
        verbose_name        = 'Evento do calendário'
        verbose_name_plural = 'Eventos do calendário'

    def __str__(self):
        return f'[{self.get_kind_display()}] {self.title} em {self.date}'


class EmailLog(models.Model):
    EMAIL_TYPES = [
        ('daily_digest',   'Digest diário'),
        ('digest',         'Resumo do calendário'),
        ('deadline',       'Prazo de confirmação'),
        ('task',           'Pendência'),
        ('birthday',       'Aniversário de passageiro'),
        ('reservation',    'Reserva de assentos'),
        ('reminder',       'Lembrete de prazos'),
        ('reset_password', 'Redefinição de senha'),
        ('invite',         'Convite'),
        ('public_link',    'Link de arquivos'),
        ('other',          'Outro'),
    ]

    STATUS_CHOICES = [
        ('sent',      'Enviado'),       # aceito pela Resend, entrega ainda não confirmada
        ('delivered', 'Entregue'),
        ('bounced',   'Não entregue'),
        ('failed',    'Falhou no envio'),
    ]

    sent_at      = models.DateTimeField('Enviado em', auto_now_add=True, db_index=True)
    to           = models.TextField('Destinatários')
    subject      = models.CharField('Assunto', max_length=500)
    email_type   = models.CharField('Tipo', max_length=30, choices=EMAIL_TYPES, default='other')
    html_body    = models.TextField('Conteúdo HTML', blank=True)
    success      = models.BooleanField('Enviado com sucesso', default=True)

    # Rastreamento via webhook da Resend (ver agenda/views.py:resend_webhook_view).
    # resend_id é o id retornado pela API no momento do envio — é com ele que a
    # Resend identifica qual EmailLog cada evento do webhook se refere.
    resend_id    = models.CharField('ID na Resend', max_length=100, blank=True, null=True, db_index=True)
    status       = models.CharField('Status de entrega', max_length=10, choices=STATUS_CHOICES, default='sent')
    delivered_at = models.DateTimeField('Entregue em', null=True, blank=True)
    opened_at    = models.DateTimeField('Aberto em', null=True, blank=True)

    class Meta:
        ordering            = ['-sent_at']
        verbose_name        = 'Log de e-mail'
        verbose_name_plural = 'Log de e-mails'

    def __str__(self):
        return f'[{self.email_type}] {self.subject} → {self.to}'
