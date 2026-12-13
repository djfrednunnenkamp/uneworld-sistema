from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada


class Lead(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('nome', 'email', 'telefone', 'cidade', 'empresa', 'roteiro_titulo',)

    """Contato deixado por alguém nos formulários do SITE PÚBLICO.

    Até aqui o site não guardava nada: os formulários da home e da página
    `/contato` mostravam a confirmação sem enviar coisa alguma (um
    `setTimeout` de 1,2s), e o da página do roteiro montava uma mensagem e
    abria o WhatsApp. Quem não tinha WhatsApp aberto, ou desistia na tela do
    WhatsApp, sumia sem deixar rastro — não havia como saber sequer quantos
    eram.

    Este modelo é o outro lado dessa porta. Ele é gravado por uma view
    PÚBLICA, sem ninguém logado (ver `views.capturar_lead`), então:

    - não tem `created_by`: quem cria é um visitante anônimo. O que dá para
      guardar da procedência é `ip` e `user_agent`, e é só isso que guardamos;
    - `roteiro_titulo` é texto solto ao lado da FK `roteiro`. A FK é conforto
      (permite filtrar e contar por roteiro), o texto é a memória: roteiro
      apagado, despublicado ou renomeado não pode levar junto a informação de
      QUAL viagem a pessoa queria. É o dado que o comercial precisa ler seis
      meses depois;
    - tudo que o visitante escreve entra com tamanho limitado pelo serializer.
      Nada aqui é renderizado como HTML em lugar nenhum.

    O ciclo de atendimento é deliberadamente curto (`status`): a UneWorld já
    tem CRM próprio para o funil de verdade. Aqui a pergunta é só "alguém já
    olhou este contato?".
    """

    # De qual formulário do site veio. Não é o mesmo que `perfil`: a pessoa
    # pode se declarar agência tanto na página do roteiro quanto na home, e
    # saber de ONDE ela veio é o que diz se um roteiro específico está gerando
    # procura ou se o movimento é da home.
    ORIGEM_CHOICES = [
        ('roteiro', 'Página do roteiro'),
        ('contato', 'Página de contato'),
        ('home', 'Home'),
        ('sobre-nos', 'Sobre nós'),
        ('outra', 'Outra'),
    ]

    # Quem é a pessoa. A UneWorld é OPERADORA e vende por meio de agências, e
    # os dois papéis são atendidos por times diferentes — é o primeiro corte
    # que o comercial faz ao abrir a lista.
    PERFIL_CHOICES = [
        ('agencia', 'Agência'),
        ('viajante', 'Viajante'),
    ]

    STATUS_CHOICES = [
        ('novo', 'Novo'),
        ('em_atendimento', 'Em atendimento'),
        ('convertido', 'Convertido'),
        ('descartado', 'Descartado'),
    ]

    perfil = models.CharField('Perfil', max_length=20, choices=PERFIL_CHOICES, db_index=True)
    origem = models.CharField('Origem', max_length=20, choices=ORIGEM_CHOICES,
                              default='outra', db_index=True)

    nome      = models.CharField('Nome', max_length=200)
    email     = models.EmailField('E-mail', max_length=254, blank=True, default='')
    telefone  = models.CharField('Telefone / WhatsApp', max_length=40, blank=True, default='')
    cidade    = models.CharField('Cidade / UF', max_length=120, blank=True, default='')

    # Só fazem sentido para o perfil 'agencia', e por isso são opcionais: o
    # formulário do viajante nem mostra estes campos.
    empresa   = models.CharField('Agência', max_length=200, blank=True, default='')
    documento = models.CharField('CPF / CNPJ', max_length=32, blank=True, default='')

    mensagem  = models.TextField('Mensagem', blank=True, default='')

    # SET_NULL e não CASCADE: apagar um roteiro não pode apagar o contato de
    # quem se interessou por ele. Quando a FK cair, `roteiro_titulo` continua
    # dizendo do que se tratava.
    roteiro = models.ForeignKey(
        'itineraries.Itinerary', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='leads', verbose_name='Roteiro',
    )
    roteiro_titulo = models.CharField('Roteiro (texto)', max_length=300, blank=True, default='')
    pagina_url = models.URLField('Página de origem', max_length=500, blank=True, default='')

    status = models.CharField('Situação', max_length=20, choices=STATUS_CHOICES,
                              default='novo', db_index=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='leads_atendidos', verbose_name='Responsável',
    )
    observacoes = models.TextField('Observações internas', blank=True, default='')

    # Procedência técnica. Serve para investigar abuso (vários envios do mesmo
    # IP) — não é para aparecer na tela como informação de negócio.
    ip = models.GenericIPAddressField('IP de origem', null=True, blank=True)
    user_agent = models.CharField('Navegador', max_length=300, blank=True, default='')

    created_at = models.DateTimeField('Recebido em', auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    # Soft-delete (mesmo mixin do resto do sistema — ver core/soft_delete.py).
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Lead'
        verbose_name_plural = 'Leads'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.nome} ({self.get_perfil_display()})'
