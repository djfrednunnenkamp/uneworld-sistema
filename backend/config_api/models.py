import uuid
from decimal import Decimal
from django.core.validators import RegexValidator
from django.db import models

from core.storages import public_media_storage


def ceo_signature_path(instance, filename):
    """Assinatura do CEO: nome sorteado (o `upload_to` de texto gravava
    "operating/assinatura_jose.png" — nome de quem assina no caminho público)."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'png'
    return f'operating/{uuid.uuid4().hex}.{ext}'


def airline_logo_path(instance, filename):
    """Nome único (uuid) para a logo da companhia — evita cache velho ao trocar.
    .webp: o upload passa pelo pipeline central (core.images)."""
    return f'airlines/{uuid.uuid4().hex}.webp'


def ai_logo_path(instance, filename):
    """Nome único (uuid) para a logo do conector de IA. .webp: o upload passa
    pelo pipeline central de imagem (core/images.py)."""
    return f'ai/{uuid.uuid4().hex}.webp'


def branding_logo_path(instance, filename):
    """Nome único (uuid) para cada logo do branding — evita reusar o mesmo nome
    (o front envia sempre 'logo.png'), o que fazia o navegador mostrar a logo
    ANTIGA em cache após deletar e reenviar. .webp: o upload passa pelo pipeline
    central (core.images)."""
    return f'branding/{uuid.uuid4().hex}.webp'


class ConfigProfession(models.Model):
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Profissão'

    def __str__(self):
        return self.name


class ConfigJobRole(models.Model):
    """Cargo/função da pessoa na operadora (ex.: CEO, Gerência, Vendas). Cadastrado
    nas Configurações e escolhido no perfil de cada usuário."""
    name = models.CharField('Nome', max_length=100, unique=True)
    # Alguns cargos são POR REGIÃO: o promotor não é "promotor" e pronto, ele é
    # promotor DO RIO GRANDE DO SUL E DE SANTA CATARINA. Marcado aqui, o cadastro
    # do usuário passa a pedir os estados daquela pessoa (UserPermissions.
    # job_role_states). A maioria dos cargos não é assim — por isso é uma marca
    # no cargo, e não um campo que aparece para todo mundo.
    por_regiao = models.BooleanField('Por região (escolher estados no usuário)', default=False)

    class Meta:
        ordering = ['name']
        verbose_name = 'Cargo'
        verbose_name_plural = 'Cargos'

    def __str__(self):
        return self.name


class ConfigTeam(models.Model):
    """GRUPO (time) da pessoa na operadora — "Time de FIT", "Time Comercial",
    "Cruzeiros", "Gestores".

    ===== POR QUE ISTO EXISTE =====
    O grupo é o que a página pública `/contato` do site usa para separar as
    pessoas: ela não mostra uma lista corrida, mostra cada time com a sua
    gente. Até 10/09/2026 essa informação morava numa tela paralela — o
    cadastro de Contatos (app `contacts`) —, que duplicava a pessoa: foto,
    cargo, telefone e o "aparece no site" já vinham do cadastro de Usuários, e
    o grupo era a única coisa que só existia lá.

    O cliente pediu para remover aquela tela. Para isso o grupo precisava de
    outro lugar, e o lugar é aqui: catálogo em Configurações, escolhido no
    perfil de cada usuário (`UserPermissions.team`) — exatamente como o CARGO.

    ===== POR QUE NÃO SAI DO CARGO =====
    Cargo e grupo respondem coisas diferentes e não se deduzem um do outro: o
    Fabiano é "Vendas - Nacional e Internacional" (cargo) e está no "Time de
    FIT" (grupo). Cargos diferentes convivem no mesmo grupo, e o mesmo cargo
    aparece em grupos diferentes.
    """
    name = models.CharField('Nome', max_length=120, unique=True)
    # A ordem em que os grupos aparecem na página do site. Empate resolve pelo
    # nome — sem isso a lista pública mudaria de ordem a cada consulta.
    order = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'name']
        verbose_name = 'Grupo'
        verbose_name_plural = 'Grupos'

    def __str__(self):
        return self.name


class ConfigSpecialNeed(models.Model):
    """Catálogo de necessidades especiais dos passageiros (ex.: Cadeirante, Cego,
    Autista). O passageiro referencia N destes (M2M)."""
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Necessidade especial'

    def __str__(self):
        return self.name


class ConfigAllergy(models.Model):
    """Catálogo de ALERGIAS dos passageiros (ex.: Amendoim, Látex, Picada de
    abelha, Pólen). O passageiro referencia N destas (M2M).

    É lista à parte das necessidades especiais de propósito: necessidade
    especial é o que a viagem precisa PROVIDENCIAR (cadeira de rodas, assento
    com mais espaço); alergia é o que a viagem precisa EVITAR, e quem lê as duas
    informações costuma ser gente diferente — a aérea e o hotel de um lado, o
    guia e a cozinha do outro. Misturadas numa lista só, a busca por "quem é
    alérgico a quê" devolveria também os cadeirantes.
    """
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Alergia'
        verbose_name_plural = 'Alergias'

    def __str__(self):
        return self.name


class ConfigCopyPreset(models.Model):
    """PRESET DE CÓPIA DA LISTA — o da OPERADORA, não o de uma pessoa.

    O pop-up "Copiar dados" da lista de passageiros já tinha presets, mas eles
    eram de cada usuário (`CalendarPreference.copy_presets`): quem montasse a
    planilha da companhia aérea montava só para si, e o colega do lado remontava
    a mesma coisa do zero — e com uma coluna a menos, que é como duas planilhas
    do mesmo grupo chegam diferentes na aérea.

    Aqui ficam os presets que a operadora define UMA vez e todo mundo usa. Os
    pessoais continuam existindo ao lado: a casa dita o que é padrão, e cada um
    guarda o seu jeito para o que é dele.

    `campos` e `totais` são as CHAVES do catálogo do front
    (`utils/camposParaCopiar.js` e `utils/resumoDaLista.js`). O servidor não as
    confere de propósito: o catálogo é da tela e muda com ela, e recusar aqui
    uma chave que sumiu faria um deploy do front esvaziar os presets de todo
    mundo em silêncio — o pop-up simplesmente ignora o que não conhece.
    """
    FORMATOS = [
        ('linhas',  'Em linhas (WhatsApp, e-mail)'),
        ('tabela',  'Em tabela (planilha)'),
        ('valores', 'Só os valores'),
    ]

    name   = models.CharField('Nome', max_length=60, unique=True)
    fields = models.JSONField('Campos de cada passageiro', default=list, blank=True)
    totals = models.JSONField('Totais da lista', default=list, blank=True)
    format = models.CharField('Formato', max_length=10, choices=FORMATOS, default='linhas')
    # A ordem em que aparecem na barra do pop-up: o preset mais usado da casa
    # deve ser o primeiro, e ordem alfabética não sabe disso.
    order  = models.IntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'name']
        verbose_name = 'Preset de cópia'
        verbose_name_plural = 'Presets de cópia'

    def __str__(self):
        return self.name


class ConfigLanguage(models.Model):
    name = models.CharField('Nome', max_length=100, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Idioma'

    def __str__(self):
        return self.name


class ConfigCountry(models.Model):
    name      = models.CharField('Nome', max_length=100, unique=True)
    # Nome sem acento e em minúsculas, para a busca casar "mexico" com "México".
    # A cidade já tinha o dela; o país e o estado não, e por isso procurar
    # "porto portugal" não achava nada — o termo do país batia numa coluna
    # acentuada. Ver CityViewSet.
    name_ascii = models.CharField(max_length=100, blank=True, default='', db_index=True)
    code      = models.CharField('Código ISO', max_length=10, blank=True)
    continent = models.ForeignKey('ConfigContinent', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='countries', verbose_name='Continente')

    def save(self, *args, **kwargs):
        from .textsearch import normalize_text
        self.name_ascii = normalize_text(self.name)
        super().save(*args, **kwargs)

    # ONDE FICA, para o mapa. Calculado das cidades (ver
    # `config_api/pontosNoMapa.py`): o catálogo não recebe essa coordenada de
    # fonte nenhuma, e a lista de lugares precisa dela para mostrar a prévia no
    # mapa ao passar o mouse. `zoom` é o quanto se afasta para o lugar caber.
    latitude   = models.FloatField('Latitude',  null=True, blank=True)
    longitude  = models.FloatField('Longitude', null=True, blank=True)
    zoom       = models.PositiveSmallIntegerField('Zoom do mapa', null=True, blank=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'País'

    def __str__(self):
        return self.name


class ConfigState(models.Model):
    country = models.ForeignKey(ConfigCountry, on_delete=models.CASCADE, related_name='states')
    name    = models.CharField('Nome', max_length=100)
    name_ascii = models.CharField(max_length=100, blank=True, default='', db_index=True)
    code    = models.CharField('Código', max_length=20, blank=True)

    def save(self, *args, **kwargs):
        from .textsearch import normalize_text
        self.name_ascii = normalize_text(self.name)
        super().save(*args, **kwargs)

    # ONDE FICA, para o mapa. Calculado das cidades (ver
    # `config_api/pontosNoMapa.py`): o catálogo não recebe essa coordenada de
    # fonte nenhuma, e a lista de lugares precisa dela para mostrar a prévia no
    # mapa ao passar o mouse. `zoom` é o quanto se afasta para o lugar caber.
    latitude   = models.FloatField('Latitude',  null=True, blank=True)
    longitude  = models.FloatField('Longitude', null=True, blank=True)
    zoom       = models.PositiveSmallIntegerField('Zoom do mapa', null=True, blank=True)

    class Meta:
        ordering = ['name']
        unique_together = [('country', 'name')]
        verbose_name = 'Estado'

    def __str__(self):
        return f'{self.name} ({self.country.name})'


class ConfigPlaceName(models.Model):
    """UM NOME A MAIS de um lugar do catálogo — país, estado ou cidade.

    O catálogo guarda UM nome por lugar, e ele veio das fontes em inglês/local:
    "Munich", "Netherlands", "Florence". Quem trabalha aqui escreve "Munique",
    "Holanda", "Florença" — e não achava nada. Pior: a mesma cidade tem grafia
    diferente em cada lugar ("Kraków"/"Cracóvia"/"Krakow"), e quem digita não
    tem obrigação de saber qual delas o banco guardou.

    Cada linha aqui é UM nome alternativo. A busca casa por eles do mesmo jeito
    que casa pelo nome principal, então "Holanda" acha Netherlands na primeira
    tecla.

    · **O nome principal continua onde estava.** Esta tabela só ACRESCENTA: ela
      não renomeia, não substitui e não apaga nada. É o que garante que nenhum
      roteiro perca a cidade dele — os 13 vínculos que apontam para o catálogo
      continuam apontando para as mesmas linhas, com os mesmos ids.
    · **Um lugar por linha**: exatamente um dos três vínculos preenchido. A
      alternativa (uma coluna "tipo" + id solto) perderia a integridade — um
      apelido sobreviveria à cidade que descreve.
    · **O que se busca é o normalizado** (`name_ascii`): minúsculo, sem acento.
      Quem escreve "sao paulo" tem de achar "São Paulo".
    """
    FONTES = [
        ('manual', 'Escrito à mão'),
        ('geonames', 'GeoNames'),
        ('paises', 'Catálogo de países'),
        # O nome que o lugar TINHA antes de o catálogo passar para português
        # (ver `config_api/nomesEmPortugues.py`): "Brussels" continua achando
        # Bruxelas, e é por esta linha que se sabe como o lugar se chamava.
        ('renomeacao', 'Nome anterior do lugar'),
    ]

    country = models.ForeignKey('ConfigCountry', null=True, blank=True, on_delete=models.CASCADE,
                                related_name='outros_nomes', verbose_name='País')
    state   = models.ForeignKey('ConfigState', null=True, blank=True, on_delete=models.CASCADE,
                                related_name='outros_nomes', verbose_name='Estado')
    city    = models.ForeignKey('ConfigCity', null=True, blank=True, on_delete=models.CASCADE,
                                related_name='outros_nomes', verbose_name='Cidade')

    name       = models.CharField('Nome', max_length=150)
    name_ascii = models.CharField(max_length=150, blank=True, default='', db_index=True)
    #: De onde veio ('pt', 'en', 'es'…) quando a fonte informa. Só documenta.
    idioma     = models.CharField('Idioma', max_length=12, blank=True, default='')
    fonte      = models.CharField('Origem', max_length=12, choices=FONTES, default='manual')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Outro nome do lugar'
        verbose_name_plural = 'Outros nomes dos lugares'
        ordering = ['name']
        constraints = [
            # Exatamente UM vínculo. Sem isto, uma linha órfã (ou presa a dois
            # lugares) vira um apelido que aparece na busca de quem não pediu.
            models.CheckConstraint(
                name='nome_de_lugar_tem_um_dono',
                condition=(
                    models.Q(country__isnull=False, state__isnull=True, city__isnull=True)
                    | models.Q(country__isnull=True, state__isnull=False, city__isnull=True)
                    | models.Q(country__isnull=True, state__isnull=True, city__isnull=False)
                ),
            ),
            models.UniqueConstraint(fields=['country', 'name_ascii'], name='nome_unico_por_pais'),
            models.UniqueConstraint(fields=['state', 'name_ascii'], name='nome_unico_por_estado'),
            models.UniqueConstraint(fields=['city', 'name_ascii'], name='nome_unico_por_cidade'),
        ]

    def save(self, *args, **kwargs):
        from .textsearch import normalize_text
        self.name = (self.name or '').strip()
        self.name_ascii = normalize_text(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ConfigGender(models.Model):
    name = models.CharField('Nome', max_length=100, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Gênero'

    def __str__(self):
        return self.name


# Tipos de forma de pagamento. O tipo é o que diz ao sistema QUE configuração
# aquela forma tem por trás: "Cartão de crédito" abre bandeiras/gateways/taxas.
# Para dar configuração ao Pix amanhã, basta um painel novo atrelado à chave —
# a lista de formas em si continua sendo só nome + tipo.
PAYMENT_KINDS = [
    ('cartao_credito', 'Cartão de crédito'),
    ('cartao_debito',  'Cartão de débito'),
    ('pix',            'Pix'),
    ('boleto',         'Boleto'),
    ('transferencia',  'Transferência bancária'),
    ('dinheiro',       'Dinheiro'),
    ('cheque',         'Cheque'),
    ('link',           'Link de pagamento'),
    ('outro',          'Outro'),
]


class ConfigPaymentMethod(models.Model):
    name = models.CharField('Nome', max_length=100, unique=True)
    # Em branco = forma antiga, sem tipo declarado: continua funcionando como
    # sempre, só não abre painel nenhum.
    kind = models.CharField('Tipo', max_length=30, choices=PAYMENT_KINDS, blank=True, default='')

    class Meta:
        ordering = ['name']
        verbose_name = 'Forma de pagamento'

    def __str__(self):
        return self.name


class ConfigPaymentPlan(models.Model):
    """Modelo/sugestão de pagamento reutilizável: entrada (opcional, em R$ ou % do
    total) + nº de parcelas + forma de pagamento + agenda de vencimentos. Serve de
    base para os roteiros (que guardam uma CÓPIA) e, via roteiro, é sugerido no
    contrato com um botão de "aplicar" que preenche entrada e parcelas."""
    DOWN_PAYMENT_MODE_CHOICES = [('percent', '% do total'), ('valor', 'Valor em R$')]
    name                 = models.CharField('Nome', max_length=120)
    # À vista: pagamento único do total (ignora entrada/parcelas). O passo de
    # arredondamento do valor à vista é o das parcelas, agora vindo do roteiro.
    a_vista              = models.BooleanField('À vista', default=False)
    # Desconto aplicado quando o pagamento é à vista (interpretado por a_vista_discount_mode:
    # 'percent' → % do total; 'valor' → R$). 0 = sem desconto.
    a_vista_discount_mode  = models.CharField('Tipo do desconto à vista', max_length=10, choices=DOWN_PAYMENT_MODE_CHOICES, default='percent')
    a_vista_discount_value = models.DecimalField('Desconto à vista (valor ou %)', max_digits=12, decimal_places=2, default=0)
    has_down_payment     = models.BooleanField('Tem entrada', default=False)
    down_payment_mode    = models.CharField('Tipo da entrada', max_length=10, choices=DOWN_PAYMENT_MODE_CHOICES, default='percent')
    # Interpretado conforme down_payment_mode: 'percent' → % do total; 'valor' → R$.
    down_payment_value   = models.DecimalField('Entrada (valor ou %)', max_digits=12, decimal_places=2, default=0)
    # UMA forma (a principal) e a LISTA das aceitas. O modelo diz o que a
    # operadora aceita — "entrada no Pix ou no boleto" —, e quem fecha o contrato
    # escolhe uma. Antes disso, oferecer duas formas obrigava a duplicar o modelo
    # inteiro só para trocar a palavra.
    #
    # O campo antigo continua sendo a PRIMEIRA da lista (`save` mantém os dois em
    # dia): tudo o que já lia `down_payment_method` — contrato, revisão, lâmina —
    # continua lendo, sem saber que agora há uma lista.
    down_payment_method  = models.CharField('Forma de pagamento da entrada', max_length=100, blank=True)
    down_payment_methods = models.JSONField('Formas aceitas na entrada', default=list, blank=True)
    # HERANÇA: o arredondamento saiu do modelo e virou do ROTEIRO (aba Pagamentos),
    # com padrão em PaymentSettings. As duas colunas continuam aqui só para não
    # apagar o passo de quem já usava; nada lê mais elas (a API não as expõe, e o
    # serializer do roteiro carimba o valor efetivo em cima de cada modelo).
    down_payment_rounding = models.DecimalField('Arredondamento da entrada (R$)', max_digits=8, decimal_places=2, default=Decimal('0.01'))
    installments_count   = models.PositiveSmallIntegerField('Nº de parcelas', default=0)
    payment_method       = models.CharField('Forma de pagamento', max_length=100, blank=True)
    payment_methods      = models.JSONField('Formas aceitas nas parcelas', default=list, blank=True)
    # Idem: herança, ninguém lê. Ver o comentário em down_payment_rounding.
    installment_rounding = models.DecimalField('Arredondamento das parcelas (R$)', max_digits=8, decimal_places=2, default=Decimal('0.01'))
    # Juros por FAIXA de nº de parcelas. Lista de {up_to, rate}: aplica `rate`% ao
    # valor financiado (parcelas) quando o nº de parcelas ≤ up_to (up_to nulo = "acima").
    # Ex.: [{up_to:6, rate:0}, {up_to:8, rate:1}, {up_to:null, rate:10}].
    interest_tiers       = models.JSONField('Juros por faixa de parcelas', default=list, blank=True)
    first_due_days       = models.PositiveSmallIntegerField('1º vencimento (dias após aplicar)', default=30)
    interval_days        = models.PositiveSmallIntegerField('Intervalo entre parcelas (dias)', default=30)
    # Favorito: os modelos marcados entram AUTOMATICAMENTE em cada roteiro novo
    # (o usuário pode desmarcar/editar a cópia só no roteiro).
    is_favorite          = models.BooleanField('Favorito', default=False, db_index=True)
    # ── PARA QUE TIPO DE ROTEIRO ESTE MODELO SERVE ──────────────────────────
    # O mesmo pacote não se paga do mesmo jeito em toda parte: bloqueio de
    # parceiro costuma ter entrada maior e menos parcelas do que produto
    # próprio. Antes, "favorito" mandava o modelo para TODO roteiro novo e
    # quem montava apagava na mão o que não servia.
    #
    # Os valores são os MESMOS do roteiro (`Itinerary.PRODUCT_KIND_CHOICES` e
    # `PRODUCT_ORIGIN_CHOICES`) — é o que permite casar um com o outro.
    # LISTA VAZIA = serve a qualquer um: é o padrão, e é o que mantém os
    # modelos que já existiam funcionando como antes.
    product_kinds        = models.JSONField('Modalidades atendidas', default=list, blank=True)
    product_origins      = models.JSONField('Origens atendidas', default=list, blank=True)
    created_at           = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at           = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        ordering = ['-is_favorite', 'name']
        verbose_name = 'Modelo de pagamento'

    def __str__(self):
        return self.name

    @staticmethod
    def _formas(lista, principal):
        """Lista limpa (sem vazio, sem repetido, na ordem escolhida) começando
        pela principal — é ela que os lugares antigos leem."""
        nomes = [str(x).strip() for x in (lista or []) if str(x).strip()]
        if principal and principal.strip() and principal.strip() not in nomes:
            nomes.insert(0, principal.strip())
        vistos, limpa = set(), []
        for n in nomes:
            if n.lower() not in vistos:
                vistos.add(n.lower())
                limpa.append(n)
        return limpa

    def save(self, *args, **kwargs):
        # Os dois lados sempre em dia: a lista manda, e o campo antigo é a
        # primeira dela. Quem gravar só o campo antigo (cliente velho, importação
        # de CSV) ganha a lista com um item.
        for lista_campo, campo in (('payment_methods', 'payment_method'),
                                   ('down_payment_methods', 'down_payment_method')):
            formas = self._formas(getattr(self, lista_campo, None), getattr(self, campo, ''))
            setattr(self, lista_campo, formas)
            setattr(self, campo, formas[0] if formas else '')
        super().save(*args, **kwargs)


class ConfigExchangeRate(models.Model):
    """Taxa de conversão entre duas moedas — usada para preencher automaticamente
    o câmbio e o total em BRL nos contratos (ver app `contracts`).

    `rate` é a taxa EFETIVA (usada nos contratos) = base_rate × (1 + markup_percent/100).
    `base_rate` é a taxa de mercado (digitada ou puxada da internet); `markup_percent`
    é o acréscimo que a operadora soma por cima."""
    from_currency = models.CharField('De', max_length=10, default='USD')
    to_currency   = models.CharField('Para', max_length=10, default='BRL')
    base_rate     = models.DecimalField('Taxa de mercado', max_digits=12, decimal_places=4, null=True, blank=True)
    # Dois acréscimos sobre a MESMA taxa de mercado: um pra compra à vista e outro
    # pra parcelado. Geram duas taxas efetivas (rate = à vista, rate_installment).
    markup_percent = models.DecimalField('Acréscimo à vista (%)', max_digits=6, decimal_places=2, default=0)
    markup_percent_installment = models.DecimalField('Acréscimo parcelado (%)', max_digits=6, decimal_places=2, default=0)
    rate          = models.DecimalField('Taxa à vista', max_digits=12, decimal_places=4)
    rate_installment = models.DecimalField('Taxa parcelado', max_digits=12, decimal_places=4, default=0)
    # Atualização automática diária a partir da internet.
    auto_update   = models.BooleanField('Atualizar automaticamente', default=False)
    is_favorite   = models.BooleanField('Favorito', default=False, db_index=True)
    # Link próprio (JSON) de onde puxar a taxa desta moeda; vazio = API global.
    source_url    = models.CharField('Link da taxa', max_length=500, blank=True)
    # Script Python (sandbox) que calcula a taxa de mercado — tem precedência sobre
    # o link. Ex.: pegar de 2 fontes, tirar a média e somar um percentual.
    script        = models.TextField('Script de cálculo (Python)', blank=True)
    # Horário específico desta moeda; vazio = usa o horário geral (singleton abaixo).
    update_time   = models.TimeField('Horário da atualização', null=True, blank=True)
    last_auto_update = models.DateField('Última atualização automática', null=True, blank=True)
    # Arredondamento opcional da taxa EFETIVA. `rounding_decimals` = nº de casas
    # (None = mantém o padrão de 4 casas, sem arredondar); `rounding_mode` = como
    # arredondar (mais próximo / pra cima / pra baixo).
    ROUNDING_MODE_CHOICES = [('nearest', 'Mais próximo'), ('up', 'Pra cima'), ('down', 'Pra baixo')]
    rounding_decimals = models.PositiveSmallIntegerField('Casas do arredondamento', null=True, blank=True)
    rounding_mode     = models.CharField('Modo do arredondamento', max_length=8, choices=ROUNDING_MODE_CHOICES, default='nearest')
    # Histórico curto da taxa (últimos ~7 dias, 1 ponto por dia) — alimenta o
    # mini-gráfico de câmbio na Visão Geral. Cada item: {"d": "AAAA-MM-DD", "r": 5.3}.
    rate_history  = models.JSONField('Histórico da taxa', default=list, blank=True)
    # Quando a TAXA mudou de fato pela última vez. `updated_at` (auto_now) muda a
    # cada save (estrelar favorito, mexer no markup…), então não serve pra mostrar
    # "quando o câmbio atualizou". Este campo só avança quando `rate` muda mesmo.
    rate_updated_at = models.DateTimeField('Taxa atualizada em', null=True, blank=True)
    # Última vez que a cotação foi VERIFICADA/puxada da fonte (mesmo que o valor
    # tenha vindo igual). Avança em toda atualização manual/automática — é o que
    # mostramos na linha como "Atualizado …" pra confirmar que a ação rodou.
    rate_checked_at = models.DateTimeField('Cotação verificada em', null=True, blank=True)
    updated_at    = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        ordering = ['from_currency', 'to_currency']
        verbose_name = 'Câmbio'
        verbose_name_plural = 'Câmbio'
        unique_together = ('from_currency', 'to_currency')

    def save(self, *args, **kwargs):
        from decimal import Decimal
        from django.utils import timezone
        # Sem taxa de mercado informada, a própria taxa efetiva vira a base
        # (compatível com câmbios antigos e com importação que manda só `rate`).
        if self.base_rate is None:
            self.base_rate = self.rate
        markup = self.markup_percent or Decimal('0')
        markup_inst = self.markup_percent_installment or Decimal('0')
        # Um script de câmbio pode entregar as taxas à vista/parcelado prontas
        # (atributos voláteis _script_a_vista/_script_parcelado). Quando presentes,
        # têm precedência sobre o acréscimo; senão, aplica o markup sobre a base.
        script_av = getattr(self, '_script_a_vista', None)
        script_pc = getattr(self, '_script_parcelado', None)
        new_rate = self._apply_rounding(
            script_av if script_av is not None
            else self.base_rate * (Decimal('1') + markup / Decimal('100')))
        self.rate_installment = self._apply_rounding(
            script_pc if script_pc is not None
            else self.base_rate * (Decimal('1') + markup_inst / Decimal('100')))
        # Só mexe no histórico e na data da taxa quando a taxa EFETIVA realmente
        # muda — senão estrelar favorito ou abrir/salvar o câmbio sem alterar nada
        # falsearia a "última atualização" e achataria o gráfico da Visão Geral.
        old_rate = type(self).objects.filter(pk=self.pk).values_list('rate', flat=True).first() if self.pk else None
        self.rate = new_rate
        rate_changed = old_rate is None or old_rate != new_rate
        # É uma VERIFICAÇÃO da taxa (atualização manual/automática) quando o save
        # inclui rate_checked_at — nesse caso registra um ponto no histórico SEMPRE,
        # mesmo que o valor venha igual (assim o gráfico mostra cada coleta, várias
        # no mesmo dia inclusive). rate_updated_at só avança quando a taxa muda.
        uf = kwargs.get('update_fields')
        is_check = uf is not None and 'rate_checked_at' in set(uf)
        extra_fields = set()
        if is_check or rate_changed:
            self._record_history_point()
            extra_fields.add('rate_history')
        if rate_changed:
            self.rate_updated_at = timezone.now()
            extra_fields.add('rate_updated_at')
        # Save parcial (update_fields): garante gravar a taxa recalculada + extras.
        if uf is not None:
            kwargs['update_fields'] = set(uf) | {'rate', 'rate_installment'} | extra_fields
        super().save(*args, **kwargs)

    def _apply_rounding(self, value):
        """Arredonda a taxa efetiva conforme `rounding_decimals`/`rounding_mode`.
        Sem casas definidas, mantém o padrão de 4 casas (sem arredondar de fato).
        O campo `rate` tem 4 casas, então o resultado é sempre re-quantizado a 4."""
        from decimal import Decimal, ROUND_HALF_UP, ROUND_UP, ROUND_DOWN
        if self.rounding_decimals is not None:
            modes = {'up': ROUND_UP, 'down': ROUND_DOWN, 'nearest': ROUND_HALF_UP}
            q = Decimal(1).scaleb(-int(self.rounding_decimals))   # ex.: 2 → 0.01
            value = value.quantize(q, rounding=modes.get(self.rounding_mode, ROUND_HALF_UP))
        return value.quantize(Decimal('0.0001'))

    def _record_history_point(self):
        """Registra UM ponto do histórico a cada verificação/atualização da taxa —
        MESMO que o valor venha igual —, com data e horário da captura. Assim o
        gráfico mostra cada coleta (inclusive várias no mesmo dia, ex.: no
        intervalo de 24h). Só evita duplicar o mesmíssimo instante (double-save da
        mesma operação). Mantém os últimos ~5000 pontos; o que passa disso é
        descartado (os mais antigos)."""
        from django.utils import timezone
        now = timezone.now()
        hist = list(self.rate_history or [])
        point = {'d': timezone.localdate().isoformat(), 'r': float(self.rate), 't': now.isoformat()}
        if not (hist and hist[-1].get('t') == point['t']):
            hist.append(point)
        self.rate_history = hist[-5000:]

    def __str__(self):
        return f'{self.from_currency} → {self.to_currency}: {self.rate}'


class ConfigExchangeSettings(models.Model):
    """Singleton com as configurações gerais de câmbio — por ora, o horário geral
    de atualização automática (usado pelas moedas que não têm horário próprio)."""
    default_update_time = models.TimeField('Horário geral de atualização', null=True, blank=True)
    updated_at          = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        verbose_name = 'Configurações de câmbio'
        verbose_name_plural = 'Configurações de câmbio'

    @classmethod
    def get(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj


class ConfigVaccine(models.Model):
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Vacina'

    def __str__(self):
        return self.name


class CustomDocType(models.Model):
    """Tipo de documento gerenciável pelo painel."""
    key       = models.SlugField('Chave', max_length=50, unique=True)
    label     = models.CharField('Nome', max_length=100)
    icon      = models.CharField('Ícone (emoji)', max_length=10, default='📄')
    color     = models.CharField('Cor', max_length=20, default='#475569')
    order     = models.PositiveIntegerField('Ordem', default=0)
    is_active = models.BooleanField('Ativo', default=True)
    # FRENTE E VERSO: RG e CNH só valem com os dois lados; passaporte e
    # comprovante de residência, não. Quem sabe disso é o tipo, e não quem está
    # com o telefone na mão na hora de fotografar — por isso a marca vive aqui,
    # em Configurações, e a tela de envio apenas obedece.
    two_sided = models.BooleanField('Frente e verso', default=False)

    class Meta:
        ordering = ['order', 'label']
        verbose_name = 'Tipo de documento'

    def __str__(self):
        return self.label


class CustomDocField(models.Model):
    """Campo de um tipo de documento."""
    from core.formatoDoCampo import CAIXAS as FORMATO_CAIXAS, CHARSETS as FORMATO_CHARSETS
    FIELD_TYPES = [
        ('text',       'Texto livre'),
        ('date',       'Data'),
        ('list',       'Lista suspensa'),
        ('country',    'País / Estado / Cidade'),
        ('language',   'Idioma'),
        ('profession', 'Profissão'),
        ('prof_card',  'Carteira profissional'),
    ]
    doc_type   = models.ForeignKey(CustomDocType, on_delete=models.CASCADE, related_name='fields')
    key        = models.SlugField('Chave', max_length=50)
    label      = models.CharField('Label', max_length=100)
    field_type = models.CharField('Tipo', max_length=20, choices=FIELD_TYPES, default='text')
    required   = models.BooleanField('Obrigatório', default=False)
    order      = models.PositiveIntegerField('Ordem', default=0)
    # Para campo tipo 'country': 'country_only' | 'country_state' | 'country_state_city'
    subtype    = models.CharField('Subtipo', max_length=30, blank=True, default='')

    # ── COMO O CAMPO DE TEXTO SE COMPORTA AO SER DIGITADO ──────────────────
    # Um número de passaporte é maiúsculo e sem espaço; um RG é só dígito; o
    # nome da mãe é livre. Sem dizer isso, o mesmo campo chegava de dez jeitos
    # ("ab 123 456", "AB123456 ", "12.345.678-9") na mesma coluna. A regra vale
    # na tela E no servidor (`core/formatoDoCampo.py`) — a página do link está
    # fora do sistema, e regra que só existe na tela não é regra.
    charset      = models.CharField('Caracteres aceitos', max_length=14,
                                    choices=FORMATO_CHARSETS, default='livre')
    allow_spaces = models.BooleanField('Aceita espaços', default=True)
    text_case    = models.CharField('Caixa', max_length=8, choices=FORMATO_CAIXAS, default='livre')
    # Teto de caracteres (None = sem teto). Vale sozinho e também é calculado
    # pelo desenho, quando ele existe.
    max_length   = models.PositiveSmallIntegerField('Máximo de caracteres', null=True, blank=True)
    # O DESENHO do campo: "2 números · espaço (ou nada) · números". Lista de
    # pedaços na ordem — ver `core/formatoDoCampo.py`. Vazia = sem desenho.
    pattern      = models.JSONField('Desenho do campo', default=list, blank=True)

    class Meta:
        ordering = ['order']
        unique_together = [('doc_type', 'key')]
        verbose_name = 'Campo de documento'

    def __str__(self):
        return f'{self.doc_type.label} / {self.label}'


class CustomDocFieldOption(models.Model):
    """Opção de um campo do tipo 'list'."""
    field = models.ForeignKey(CustomDocField, on_delete=models.CASCADE, related_name='options')
    value = models.CharField('Valor', max_length=200)
    order = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'value']
        verbose_name = 'Opção de campo'

    def __str__(self):
        return self.value


class ConfigProfCard(models.Model):
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Carteira profissional'

    def __str__(self):
        return self.name


class ConfigCity(models.Model):
    state = models.ForeignKey(ConfigState, on_delete=models.CASCADE, related_name='cities')
    name  = models.CharField('Nome', max_length=150)
    # Nome normalizado (minúsculo, sem acento) — usado na busca insensível a acento.
    name_ascii = models.CharField(max_length=150, blank=True, default='', db_index=True)
    # Apelidos PT normalizados (ex.: 'cidade do mexico' p/ 'Mexico City') — também
    # pesquisados, para achar cidades famosas pelo nome em português.
    aliases    = models.CharField(max_length=255, blank=True, default='', db_index=True)
    # ONDE A CIDADE FICA. O catálogo nasceu sem coordenada, e o mapa do roteiro
    # ia buscá-la fora (Nominatim) toda vez que alguém escolhia uma cidade — de
    # graça, mas com limite por segundo e sujeito à CSP do servidor: passava no
    # computador de quem desenvolve e falhava calado em produção. Guardada aqui,
    # a segunda vez (e a de todo mundo) não depende de ninguém.
    latitude   = models.FloatField('Latitude',  null=True, blank=True)
    longitude  = models.FloatField('Longitude', null=True, blank=True)
    # QUANTA GENTE MORA — o desempate da busca.
    #
    # Com o catálogo do mundo inteiro (3,4 milhões de lugares), procurar
    # "munique" passou a devolver Muñique, um povoado espanhol de trezentos
    # habitantes cujo nome, sem acento, é exatamente isso — e Munich ficava
    # atrás, porque o desempate era alfabético. Nome igual acontece o tempo
    # todo; o que separa um lugar do outro é o tamanho dele.
    populacao  = models.PositiveIntegerField('População', default=0, db_index=True)

    def save(self, *args, **kwargs):
        from .textsearch import normalize_text
        self.name_ascii = normalize_text(self.name)
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['name']
        unique_together = [('state', 'name')]
        verbose_name = 'Cidade'

    def __str__(self):
        return f'{self.name} ({self.state.name})'


class ConfigAccommodation(models.Model):
    name      = models.CharField('Nome', max_length=200)
    capacity  = models.PositiveIntegerField('Capacidade (pessoas)', default=1)
    is_couple = models.BooleanField('É para casal', default=False)
    # Vínculo OPCIONAL com um roteiro: null = tipo GLOBAL (catálogo padrão);
    # setado = tipo EXCLUSIVO daquele roteiro (personalização por-roteiro). Os
    # custos/blocos/linhas continuam apontando por FK (id) — sem refatoração.
    itinerary = models.ForeignKey('itineraries.Itinerary', null=True, blank=True, on_delete=models.CASCADE, related_name='+')

    class Meta:
        ordering = ['name']
        constraints = [
            # Nome único entre os GLOBAIS; e único dentro de cada roteiro.
            models.UniqueConstraint(fields=['name'], condition=models.Q(itinerary__isnull=True), name='uniq_global_accom_name'),
            models.UniqueConstraint(fields=['itinerary', 'name'], name='uniq_roteiro_accom_name'),
        ]
        verbose_name = 'Tipo de acomodação'
        verbose_name_plural = 'Tipos de acomodação'

    def __str__(self):
        return self.name


# Navio e trem andam juntos no sistema: são veículos com cabine, e o que muda é
# o rótulo. Ver o comentário em ConfigBoat.
TIPO_DE_VEICULO = [('navio', 'Navio'), ('trem', 'Trem')]


def cabin_photo_path(instance, filename):   # a foto do SETOR de cabines
    """Nome único (uuid) para a foto de uma categoria de cabine."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    return f'cabines/{uuid.uuid4().hex}.{ext}'


class ConfigBoatSector(models.Model):
    """Um SETOR de cabines do navio — "Balcão Juliet Inferior", "Cabine Externa".

    É a única divisão de cabine que pertence ao navio: o setor existe no barco,
    tem a foto do barco e não muda de roteiro para roteiro. As CATEGORIAS que
    moram dentro dele (Duplo Casal, Twin, Single) são decisão comercial e vêm do
    modelo padrão (Configurações › Cabines de navio) na hora em que o navio
    entra num roteiro — lá elas podem ser ajustadas roteiro a roteiro.

    A foto é do setor, não da categoria: as três cabines do "Balcão Juliet
    Superior" mostram todas a mesma. Um navio tem três ou quatro dessas.
    """
    boat  = models.ForeignKey('config_api.ConfigBoat', on_delete=models.CASCADE, related_name='sectors')
    name  = models.CharField('Setor', max_length=200)
    # Sem foto é comum: o setor nasce só com o nome e a foto vem depois.
    image = models.ImageField('Foto', upload_to=cabin_photo_path, storage=public_media_storage,
                              null=True, blank=True)
    # A CABINE DO CATÁLOGO que esta corresponde (Configurações › Cabines de
    # navio). Cada navio batiza a cabine do seu jeito — "Balcão Juliet Inferior"
    # num, "Varanda Inferior" noutro — e é isto que diz que as duas são a mesma
    # coisa na hora de vender: o roteiro passa a agrupá-las sob o nome do
    # catálogo, em vez de virar duas linhas de preço para o mesmo produto.
    equivalent = models.ForeignKey('config_api.ConfigShipCabin', null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Cabine equivalente')

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['boat', 'name'], name='uniq_setor_do_navio'),
            # Um navio não pode ter duas cabines valendo a mesma do catálogo:
            # a correspondência é de uma para uma dentro do barco.
            models.UniqueConstraint(fields=['boat', 'equivalent'],
                                    condition=models.Q(equivalent__isnull=False),
                                    name='uniq_equivalencia_no_navio'),
        ]
        verbose_name = 'Setor de cabines'
        verbose_name_plural = 'Setores de cabines'

    def __str__(self):
        return self.name


class ConfigShipCabin(models.Model):
    """Cabine de navio. Dois escopos, e a diferença importa:

      sem roteiro → o MODELO PADRÃO (Configurações › Cabines de navio): só os
                    NOMES das cabines (Interior, Externa, Varanda, Suíte), que é
                    a lista de onde um navio novo parte para montar os setores
                    dele. Aqui só `name` vale — `category`, `capacity` e
                    `is_couple` ficam no padrão e não são usados: ocupação
                    (Duplo Casal, Twin, Single) é tipo de ACOMODAÇÃO, não cabine;

      com roteiro → a cópia FIXA feita quando o navio entrou no roteiro: uma
                    linha por cabine do navio × acomodação — `category` é a
                    cabine ("Balcão Juliet Inferior") e `name`/`capacity`/
                    `is_couple` são a ocupação. É assim que o preço agrupa
                    (categoria + capacidade). Mexer no navio depois não mexe
                    aqui — roteiro vendido não muda sozinho.
    """
    # De qual VEÍCULO é esta cabine — o catálogo de trem não se mistura com o de
    # navio. Na cópia do roteiro ela nasce com o tipo do veículo que a trouxe.
    kind      = models.CharField('Tipo', max_length=10, choices=TIPO_DE_VEICULO, default='navio', db_index=True)
    category  = models.CharField('Categoria / setor', max_length=200, blank=True, default='', db_index=True)
    name      = models.CharField('Nome', max_length=200)
    capacity  = models.PositiveIntegerField('Capacidade (pessoas)', default=1)
    is_couple = models.BooleanField('É para casal', default=False)
    # Vínculo OPCIONAL com um roteiro (igual à acomodação): null = global; setado
    # = exclusivo do roteiro.
    itinerary = models.ForeignKey('itineraries.Itinerary', null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    # DE QUAL CABINE DO VEÍCULO esta linha veio (só na cópia do roteiro).
    #
    # Sem isso, o único vínculo entre a linha do roteiro e a cabine do navio era
    # o NOME — e nome muda. Renomear a cabine no catálogo deixava a linha do
    # roteiro órfã com o nome velho, e a cópia seguinte criava outra com o nome
    # novo: duas linhas para a mesma cabine no seletor de custo, e o valor
    # lançado preso na velha. Com o vínculo, renomear é renomear: a MESMA linha
    # muda de nome e o custo continua nela.
    source_sector = models.ForeignKey('config_api.ConfigBoatSector', null=True, blank=True,
                                      on_delete=models.SET_NULL, related_name='+',
                                      verbose_name='Cabine do veículo de origem')
    class Meta:
        ordering = ['kind', 'category', 'name']
        # Nome único dentro de cada escopo: no modelo padrão e, por setor,
        # dentro de cada roteiro.
        constraints = [
            models.UniqueConstraint(fields=['kind', 'category', 'name'],
                                    condition=models.Q(itinerary__isnull=True),
                                    name='uniq_global_cabin'),
            # O VEÍCULO faz parte da identidade: "Primeira classe · Duplo" do trem
            # e do navio são cabines diferentes no mesmo roteiro (o global, acima,
            # já era por `kind` — aqui faltava).
            models.UniqueConstraint(fields=['itinerary', 'kind', 'category', 'name'], name='uniq_roteiro_cabin'),
        ]
        verbose_name = 'Categoria de cabine'
        verbose_name_plural = 'Categorias de cabine'

    def __str__(self):
        return f'{self.category} - {self.name}' if self.category else self.name


class Airline(models.Model):
    name        = models.CharField('Nome', max_length=200, db_index=True)
    iata_code   = models.CharField('Código IATA', max_length=10, blank=True, db_index=True)
    country     = models.CharField('País', max_length=200, blank=True)
    is_favorite = models.BooleanField('Favorito', default=False, db_index=True)
    # Logo normalizada em 320×160 PNG (fundo transparente) — upload manual (com
    # recorte no front) ou baixada da Kiwi pelo código IATA.
    logo        = models.ImageField('Logo', upload_to=airline_logo_path, storage=public_media_storage, null=True, blank=True)

    class Meta:
        ordering            = ['name']
        verbose_name        = 'Companhia aérea'
        verbose_name_plural = 'Companhias aéreas'

    def __str__(self):
        parts = [self.iata_code, self.name]
        return ' — '.join(p for p in parts if p)


class AIConnector(models.Model):
    """Uma IA que a equipe usa junto com o sistema (ChatGPT, Claude, Gemini…).

    Os pop-ups de "… com IA" geram um PROMPT para o usuário colar numa IA de fora
    — este catálogo é o atalho: mostra as IAs cadastradas com logo e nome e abre o
    site da escolhida numa aba nova. Nada é enviado para elas pelo sistema; é só
    um link. Cadastrado em Configurações › Conectores de IA."""
    name        = models.CharField('Nome', max_length=120, db_index=True)
    url         = models.URLField('Link do site', max_length=2000)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    logo        = models.ImageField('Logo', upload_to=ai_logo_path, storage=public_media_storage,
                                    null=True, blank=True)
    is_favorite = models.BooleanField('Favorito', default=False, db_index=True)
    is_active   = models.BooleanField('Ativo', default=True, db_index=True)
    order       = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering            = ['-is_favorite', 'order', 'name']
        verbose_name        = 'Conector de IA'
        verbose_name_plural = 'Conectores de IA'

    def __str__(self):
        return self.name


class Airport(models.Model):
    name        = models.CharField('Nome', max_length=200, db_index=True)
    iata_code   = models.CharField('Código IATA', max_length=10, blank=True, db_index=True)
    city        = models.CharField('Cidade', max_length=200, blank=True, db_index=True)
    country     = models.CharField('País', max_length=200, blank=True)
    is_favorite = models.BooleanField('Favorito', default=False, db_index=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Aeroporto'
        verbose_name_plural = 'Aeroportos'

    def __str__(self):
        parts = [self.iata_code, self.name]
        return ' — '.join(p for p in parts if p)


def bus_media_path(instance, filename):
    """Nome único (uuid) para as fotos do ônibus, preservando a extensão."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    return f'buses/{uuid.uuid4().hex}.{ext}'


class BusMap(models.Model):
    """CADASTRO DE ÔNIBUS: a ficha do veículo e o mapa de assentos dele.

    Começou como só o mapa (fileira a fileira), e é por isso que a tabela se
    chama assim. Hoje guarda também o que o passageiro pergunta antes de
    escolher a poltrona — nome, site, classe, descrição, o que tem a bordo e as
    fotos —, do mesmo jeito que o navio e o trem (`ConfigBoat`). O mapa de
    assentos continua aqui, nas `rows`; na tela ele virou um pop-up de dentro do
    cadastro, porque é detalhe de layout, não a identidade do ônibus.
    """
    DECK_COUNT_CHOICES = [(1, 'Andar único'), (2, 'Dois andares')]

    key        = models.SlugField('Chave', max_length=60, unique=True)
    label      = models.CharField('Nome', max_length=100)
    order      = models.PositiveIntegerField('Ordem', default=0)
    is_active  = models.BooleanField('Ativo', default=True)
    deck_count = models.PositiveSmallIntegerField('Andares do ônibus', choices=DECK_COUNT_CHOICES, default=1)

    # False = ônibus criado dentro de um roteiro, que não entra no catálogo de
    # todo mundo (mesma ideia do `ConfigBoat.is_global`).
    is_global   = models.BooleanField('No catálogo geral', default=True, db_index=True)

    # ── A ficha do ônibus ────────────────────────────────────────────────────
    bus_class   = models.CharField('Classe', max_length=100, blank=True, default='')
    website     = models.CharField('Site', max_length=2000, blank=True, default='')  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    description = models.TextField('Descrição', blank=True, default='')
    attractions = models.JSONField('A bordo', default=list, blank=True)

    class Meta:
        ordering = ['order', 'label']
        verbose_name = 'Ônibus'
        verbose_name_plural = 'Ônibus'

    def __str__(self):
        return self.label


class BusMapRow(models.Model):
    """Fileira de assentos de um mapa de ônibus: N à esquerda do corredor, M à direita.
    Quando o mapa tem dois andares (BusMap.deck_count == 2), cada fileira pertence a um deles."""
    DECK_CHOICES = [(1, '1º andar'), (2, '2º andar')]

    bus_map      = models.ForeignKey(BusMap, on_delete=models.CASCADE, related_name='rows')
    deck         = models.PositiveSmallIntegerField('Andar', choices=DECK_CHOICES, default=1)
    order        = models.PositiveIntegerField('Ordem', default=0)
    left_seats   = models.PositiveSmallIntegerField('Assentos à esquerda', default=2)
    right_seats  = models.PositiveSmallIntegerField('Assentos à direita', default=2)
    left_labels  = models.JSONField('Numeração à esquerda', default=list, blank=True)
    right_labels = models.JSONField('Numeração à direita', default=list, blank=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Fileira de ônibus'
        verbose_name_plural = 'Fileiras de ônibus'

    def __str__(self):
        return f'{self.bus_map.label} · fileira {self.order + 1}'


class BusMapMedia(models.Model):
    """Foto ou vídeo de um ônibus — mesma receita das mídias do barco."""
    IMAGE = 'image'
    VIDEO = 'video'
    bus_map     = models.ForeignKey(BusMap, on_delete=models.CASCADE, related_name='media')
    file        = models.FileField('Arquivo', upload_to=bus_media_path, storage=public_media_storage)
    kind        = models.CharField('Tipo', max_length=10, default=IMAGE)
    order       = models.PositiveIntegerField('Ordem', default=0)
    uploaded_at = models.DateTimeField('Enviado em', auto_now_add=True)
    is_deleted  = models.BooleanField('Excluída', default=False, db_index=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Mídia de ônibus'
        verbose_name_plural = 'Mídias de ônibus'

    def __str__(self):
        return f'{self.bus_map_id} · {self.kind}'


class PermissionProfile(models.Model):
    name = models.CharField('Nome', max_length=100, unique=True)
    permissions = models.JSONField('Permissões', default=dict)
    # Perfil aplicado automaticamente aos USUÁRIOS DE AGÊNCIA ao criá-los. Só um
    # perfil pode ser o padrão de agência (garantido no serializer).
    is_agency_default = models.BooleanField('Perfil padrão dos usuários de agência', default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # ── Lixeira (soft-delete) — nunca é removido de fato do banco ──
    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Perfil de permissão'

    def __str__(self):
        return self.name


class ContractClause(models.Model):
    """Base para o futuro recurso de geração de contrato — ainda não usado em
    nenhum fluxo, só a tela de cadastro/edição das cláusulas em si.

    Exclusão é definitiva (sem lixeira): uma vez usada num contrato, o texto
    fica salvo no próprio contrato — apagar a cláusula-modelo depois não
    afeta contratos já gerados."""
    name       = models.CharField('Nome', max_length=200)
    content    = models.TextField('Texto', blank=True)  # HTML do editor rico
    is_default = models.BooleanField('Cláusula padrão', default=False, db_index=True)  # sempre entra no contrato
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Cláusula de contrato'
        verbose_name_plural = 'Cláusulas de contrato'

    def __str__(self):
        return self.name


class OperatingCompany(models.Model):
    """Singleton com os dados da própria UneWorld como operadora — pré-preenche
    automaticamente a seção 'Operadora' de todo contrato novo (ver app `contracts`)."""
    company_name   = models.CharField('Nome/Empresa', max_length=200, blank=True)
    cnpj           = models.CharField('CNPJ', max_length=20, blank=True)
    seller         = models.CharField('Vendedor', max_length=200, blank=True)
    phone          = models.CharField('Telefone fixo', max_length=20, blank=True)
    mobile         = models.CharField('Celular', max_length=20, blank=True)
    email          = models.EmailField('E-mail', blank=True)
    website        = models.CharField('Site', max_length=2000, blank=True)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    address        = models.CharField('Endereço', max_length=300, blank=True)
    # Convite automático ao criar agência: quando LIGADO, o usuário admin criado
    # junto com a agência recebe o e-mail de convite para definir a própria senha.
    # DESLIGADO (padrão), a conta é criada sem enviar e-mail — o convite pode ser
    # enviado depois manualmente pela tela de Usuários. Ver agencies/provisioning.py.
    agency_invite_email = models.BooleanField('Enviar convite por e-mail ao criar agência', default=False)
    # PIX da UneWorld — usado no contrato quando a agência marca "usar PIX da UneWorld".
    pix_key_type   = models.CharField('Tipo de chave PIX', max_length=20, blank=True)
    pix_key        = models.CharField('Chave PIX', max_length=200, blank=True)
    SIGNATURE_CHOICES = [('fisica', 'Física (imprimir e assinar)'), ('digital', 'Digital')]
    default_signature_type = models.CharField('Assinatura padrão dos contratos', max_length=10,
                                              choices=SIGNATURE_CHOICES, default='fisica')
    # Autenticação por SMS antes de assinar (2FA na Autentique): quando ligado,
    # todo contrato digital exige que o cliente/agência validem um código enviado
    # por SMS antes de conseguir assinar. Não se aplica ao CEO (assina via token).
    sms_verification = models.BooleanField('Exigir verificação por SMS ao assinar', default=False)
    # Assinatura digital automática do CEO: ele entra como signatário oficial e o
    # sistema assina por ele via API da Autentique (signDocument com o token dele).
    ceo_name              = models.CharField('CEO — nome', max_length=200, blank=True)
    ceo_email             = models.EmailField('CEO — e-mail (conta Autentique)', blank=True)
    ceo_autentique_token  = models.CharField('CEO — token de assinatura (Autentique)', max_length=255, blank=True)
    ceo_auto_sign         = models.BooleanField('Assinar automaticamente pelo CEO nos contratos digitais', default=False)
    # Imagem da assinatura do CEO — embutida no PDF FÍSICO (acima da linha da
    # Operadora). PNG com fundo transparente é o ideal.
    ceo_signature         = models.ImageField('CEO — assinatura (imagem)', upload_to=ceo_signature_path, null=True, blank=True)
    updated_at     = models.DateTimeField('Atualizado em', auto_now=True)

    @property
    def ceo_auto_sign_enabled(self):
        """Só habilita quando ligado E com e-mail + token do CEO preenchidos."""
        return bool(self.ceo_auto_sign and (self.ceo_email or '').strip() and (self.ceo_autentique_token or '').strip())

    class Meta:
        verbose_name = 'Dados da operadora'
        verbose_name_plural = 'Dados da operadora'

    def __str__(self):
        return self.company_name or 'Dados da operadora'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class TermsAndConditions(models.Model):
    """Singleton com o texto de termos e condições — todo usuário precisa
    aceitar no primeiro login; se o texto for editado depois, precisa
    aceitar de novo (comparado via updated_at)."""
    content    = models.TextField('Texto', blank=True)  # HTML do editor rico
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        verbose_name = 'Termos e condições'
        verbose_name_plural = 'Termos e condições'

    def __str__(self):
        return 'Termos e condições'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class InsuranceSteps(models.Model):
    """PASSO A PASSO DE ACIONAMENTO DO SEGURO — o texto da casa, escrito uma vez.

    Pedido do Fred (25/09/2026), junto com o combo pré-viagem: a folha que o
    guia leva impressa tem "o passo a passo de acionamento do seguro", e ele não
    existia em lugar nenhum — cada viagem reescrevia (ou esquecia) o que fazer
    quando alguém passa mal lá fora.

    É singleton, como os termos: a operadora contrata UM seguro por vez, e o
    texto é o mesmo para todas as viagens. Quando a seguradora muda, muda aqui e
    toda folha nova já sai certa.
    """
    content    = models.TextField('Passo a passo', blank=True, default='')  # HTML do editor rico
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        verbose_name = 'Acionamento do seguro'
        verbose_name_plural = 'Acionamento do seguro'

    def __str__(self):
        return 'Acionamento do seguro'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class SystemSettings(models.Model):
    """Singleton de configurações globais do sistema."""
    deadline_notification_emails = models.JSONField('E-mails de notificação de prazos', default=list, blank=True)
    # Usuários que recebem SEMPRE os avisos das listas de passageiros (prazos),
    # independentemente dos e-mails cadastrados em cada lista. É o "padrão do
    # grupo": entra em todo aviso, sem precisar repetir lista por lista.
    # Configurado pela engrenagem em Listas de Passageiros.
    list_notification_users = models.ManyToManyField(
        'auth.User', blank=True, related_name='+',
        verbose_name='Usuários que sempre recebem avisos das listas')

    # Opções globais de pagamento à vista (desconto único + forma sugerida). Usadas
    # quando o pagamento é à vista, independentemente do modelo de pagamento.
    A_VISTA_DISCOUNT_MODE_CHOICES = [('percent', '% do total'), ('valor', 'Valor em R$')]
    # Exigir o endereço no cadastro do passageiro. Ligado por padrão: contrato e
    # voucher costumam pedir endereço, e cobrar depois é pior do que na hora.
    # Desligado, o endereço vira opcional — serve para quem cadastra em massa,
    # ou para o grupo que chega com nome e documento e o resto vem depois.
    passenger_address_required = models.BooleanField('Endereço obrigatório no passageiro', default=True)
    a_vista_discount_mode  = models.CharField('Tipo do desconto à vista', max_length=10, choices=A_VISTA_DISCOUNT_MODE_CHOICES, default='percent')
    a_vista_discount_value = models.DecimalField('Desconto à vista (valor ou %)', max_digits=12, decimal_places=2, default=0)
    a_vista_payment_method = models.CharField('Forma de pagamento à vista', max_length=100, blank=True)

    # Ordem do SITE (vitrine pública) — regras automáticas da lista de roteiros.
    # A ordem é COMPUTADA (não fixa): próprios primeiro (opcional) → data de início.
    # Roteiros com pinned_position fixam a posição e sobrepõem a regra.
    site_order_own_first = models.BooleanField('Produtos próprios primeiro', default=True)
    SITE_ORDER_BY_CHOICES = [('start_date', 'Data de início'), ('name', 'Nome'), ('created_at', 'Cadastro')]
    site_order_by = models.CharField('Ordenar por', max_length=12, choices=SITE_ORDER_BY_CHOICES, default='start_date')
    SITE_ORDER_DIR_CHOICES = [('asc', 'Crescente'), ('desc', 'Decrescente')]
    site_order_dir = models.CharField('Direção', max_length=4, choices=SITE_ORDER_DIR_CHOICES, default='asc')

    # Logos configuráveis por lugar (branding). Vazio = usa o /logo.png padrão.
    logo_system   = models.ImageField('Logo do tema (sistema)', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)  # legado
    logo_sidebar  = models.ImageField('Logo da sidebar', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_topbar   = models.ImageField('Logo do topo (barra branca)', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_login    = models.ImageField('Logo das telas de login', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    favicon       = models.ImageField('Favicon (ícone do navegador)', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_site     = models.ImageField('Logo do site (vitrine)', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_pdf      = models.ImageField('Logo do PDF dos roteiros', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_contract = models.ImageField('Logo dos contratos', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_voucher  = models.ImageField('Logo dos vouchers', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_list     = models.ImageField('Logo do PDF da lista de passageiros', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    # O BANNER DE ASSINATURA DE E-MAIL tem logo PRÓPRIA (Fred, 02/10/2026): a
    # peça tem fundo branco e vai no rodapé do e-mail de todo mundo, então ela
    # costuma ser uma versão diferente da marca — e, antes disto, ela pegava
    # emprestada a do PDF dos roteiros, que é escolhida para papel.
    logo_email    = models.ImageField('Logo do banner de assinatura de e-mail', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    # Página que quem recebe um LINK PÚBLICO de documento vê — é a única tela do
    # sistema aberta a quem não tem conta, e a logo dela é a cara da operadora
    # para fora.
    logo_share    = models.ImageField('Logo da página de link público', upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    # Não-destrutivo: a imagem ORIGINAL de cada logo (para reabrir/desfazer o
    # enquadramento). Os dados do recorte ficam em `branding_crops` (slot → {u,v,du,dv,fw,fh}).
    logo_system_original   = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_sidebar_original  = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_topbar_original   = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_login_original    = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    favicon_original       = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_site_original     = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_pdf_original      = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_contract_original = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_voucher_original  = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_list_original     = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_email_original    = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    logo_share_original    = models.ImageField(upload_to=branding_logo_path, storage=public_media_storage, null=True, blank=True)
    branding_crops = models.JSONField('Recortes das logos', default=dict, blank=True)
    # Template GLOBAL padrão do voucher (blocos). Vazio = usa o padrão do código
    # (vouchers.models.DEFAULT_VOUCHER_BLOCKS). Cada lista pode ter o seu próprio.
    voucher_template = models.JSONField('Template padrão do voucher', default=list, blank=True)
    # Título da aba do navegador. Vazio = usa o nome da operadora.
    browser_title = models.CharField('Título da aba do navegador', max_length=120, blank=True, default='')
    # Cores do tema (hex). Vazio = usa a cor padrão do sistema.
    color_primary   = models.CharField('Cor principal', max_length=9, blank=True, default='')
    color_secondary = models.CharField('Cor secundária', max_length=9, blank=True, default='')

    # ── Padrão de formatação do texto dos roteiros ───────────────────────────
    # Como o texto do roteiro (dia a dia, informações, observações) se apresenta
    # por padrão: a fonte, o corpo, o alinhamento e a entrelinha. Vale para o
    # editor, para a prévia e para tudo o que é escrito ali — sem nada gravado
    # em cada parágrafo, então mudar aqui muda o passado junto.
    #
    # Continua dando para mudar uma palavra dentro do roteiro (cor, tamanho,
    # negrito): o que se define aqui é o PONTO DE PARTIDA, não uma trava.
    text_font_family = models.CharField('Fonte padrão do texto', max_length=120, blank=True, default='')
    text_font_size   = models.PositiveSmallIntegerField('Corpo do texto (px)', default=15)
    TEXT_ALIGN_CHOICES = [('left', 'À esquerda'), ('justify', 'Justificado'),
                          ('center', 'Centralizado'), ('right', 'À direita')]
    text_align       = models.CharField('Alinhamento padrão', max_length=8, choices=TEXT_ALIGN_CHOICES, default='left')
    # Entrelinha em CENTÉSIMOS (160 = 1,6) — inteiro evita o arredondamento de
    # decimal viajando entre banco, JSON e CSS.
    text_line_height = models.PositiveSmallIntegerField('Entrelinha (×100)', default=160)
    # Cor da letra e marca-texto padrão (hex, ex.: '#1f2937'). VAZIO é o normal
    # e quer dizer "acompanha o tema": no claro o texto sai escuro, no escuro
    # sai claro. Escolher uma cor fixa aqui vale nos dois temas — é o preço de
    # querer uma cor específica, e por isso o padrão de fábrica é vazio.
    text_color     = models.CharField('Cor padrão da letra', max_length=9, blank=True, default='')
    text_highlight = models.CharField('Marca-texto padrão', max_length=9, blank=True, default='')

    class Meta:
        verbose_name = 'Configurações do sistema'
        verbose_name_plural = 'Configurações do sistema'

    def __str__(self):
        return 'Configurações do sistema'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class PaymentSettings(models.Model):
    """Singleton do ARREDONDAMENTO padrão dos roteiros.

    O arredondamento morava em cada modelo de pagamento (Configurações › Modelos
    de pagamento): quem montava um roteiro herdava o passo de cada modelo, e
    mudar o jeito de arredondar exigia abrir modelo por modelo. Ele é uma decisão
    do ROTEIRO — "neste pacote as parcelas fecham em R$ 5" —, não do modelo.

    Aqui fica o PADRÃO; cada roteiro herda daqui enquanto não mexer, e passa a
    ter o seu no instante em que alguém mexe (Itinerary.*_rounding). Mudar o
    padrão depois não mexe em roteiro que já tem o dele — a mesma regra dos
    percentuais de reserva.

    O arredondamento é de UM LADO só: ou a entrada, ou as parcelas. O outro
    absorve a diferença, para o total contratado não mudar (utils/parcelamento).
    """
    # Passo em R$ (0.01 = centavos, ou seja, "sem arredondar").
    down_payment_rounding = models.DecimalField('Arredondamento da entrada (R$)', max_digits=8, decimal_places=2, default=Decimal('0.01'))
    installment_rounding  = models.DecimalField('Arredondamento das parcelas (R$)', max_digits=8, decimal_places=2, default=Decimal('0.01'))

    class Meta:
        verbose_name = 'Configurações de pagamento'
        verbose_name_plural = 'Configurações de pagamento'

    def __str__(self):
        return 'Configurações de pagamento'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj



class ReservationSettings(models.Model):
    """Singleton de configurações de reserva.

    Guarda os percentuais usados ao criar uma reserva. São três tipos, cada um
    com o seu percentual: reserva online, pagamento imediato e a reserva
    exclusiva — este último só a operadora pode marcar."""
    reserva_online_percent      = models.DecimalField('Reserva online (%)',      max_digits=6, decimal_places=2, default=0)
    pagamento_imediato_percent  = models.DecimalField('Pagamento imediato (%)',  max_digits=6, decimal_places=2, default=0)
    reserva_operadora_percent   = models.DecimalField('Reserva exclusiva da operadora (%)', max_digits=6, decimal_places=2, default=0)
    # Prazo (em horas) até uma reserva SEM pagamento imediato expirar ("cair").
    deadline_hours              = models.PositiveIntegerField('Prazo da reserva sem pagamento (horas)', default=48)

    class Meta:
        verbose_name = 'Configurações de reserva'
        verbose_name_plural = 'Configurações de reserva'

    def __str__(self):
        return 'Configurações de reserva'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ConfigItineraryCategory(models.Model):
    """Categoria do roteiro (ex: Grupos Internacionais, Grupos Nacionais).

    Cadastro ÚNICO: era dividido em dois — este e `ConfigListCategory`, que a
    tela chamava de "Categoria de Acomodações" e alimentava a categoria da lista
    de passageiros. Os dois classificavam a mesma coisa (a viagem), com nomes
    diferentes e conteúdos que divergiam; a lista, aliás, nasce do roteiro e já
    herdava a categoria dele. A migração `config_api/0121` juntou os nomes aqui.
    """
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Categoria do Roteiro'

    def __str__(self):
        return self.name


class ConfigContinent(models.Model):
    name = models.CharField('Nome', max_length=100, unique=True)

    # ONDE FICA, para o mapa. Calculado das cidades (ver
    # `config_api/pontosNoMapa.py`): o catálogo não recebe essa coordenada de
    # fonte nenhuma, e a lista de lugares precisa dela para mostrar a prévia no
    # mapa ao passar o mouse. `zoom` é o quanto se afasta para o lugar caber.
    latitude   = models.FloatField('Latitude',  null=True, blank=True)
    longitude  = models.FloatField('Longitude', null=True, blank=True)
    zoom       = models.PositiveSmallIntegerField('Zoom do mapa', null=True, blank=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Continente'

    def __str__(self):
        return self.name


class ConfigMaritimeCompany(models.Model):
    """Companhia marítima / de cruzeiro (ex.: MSC, Costa, Royal Caribbean)."""
    name    = models.CharField('Nome', max_length=200, unique=True)
    website = models.URLField('Site', max_length=2000, blank=True)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.

    class Meta:
        ordering = ['name']
        verbose_name = 'Companhia Marítima'
        verbose_name_plural = 'Companhias Marítimas'

    def __str__(self):
        return self.name


class ConfigCostCategory(models.Model):
    """Categoria de custo do roteiro (aba Valores). Cadastrada nas Configurações e
    escolhida em cada item de custo."""
    name = models.CharField('Nome', max_length=80, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Categoria de custo'
        verbose_name_plural = 'Categorias de custo'

    def __str__(self):
        return self.name



class ConfigTrainingCategory(models.Model):
    """Categoria do treinamento (Treinamentos › cadastro). Cadastrada nas
    Configurações e escolhida num campo de seleção, como toda lista da casa.

    Pedido do Fred (29/09/2026): *"essa categoria tem que ser gerada lá nas
    configurações do sistema, e daí aqui vai ser um dropdown no padrão do
    sistema, que daí eu escolho"*. Era um campo de texto livre — e campo de
    texto livre vira o que todo campo de texto livre vira: "Vendas", "vendas",
    "Venda " e "Vendas (2024)" convivendo na mesma lista, sem que a tela do
    site consiga agrupar nada.
    """
    name = models.CharField('Nome', max_length=80, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Categoria de treinamento'
        verbose_name_plural = 'Categorias de treinamento'

    def __str__(self):
        return self.name


class ConfigSpeaker(models.Model):
    """Palestrante do treinamento. Mesma história da categoria: era texto livre
    no cadastro, e a mesma pessoa aparecia como "João Silva", "joão silva" e
    "Joao Silva" — três palestrantes para quem lê a tela do site.

    Pedido do Fred (29/09/2026): *"o cadastro de palestrantes tem que ser um
    cadastro também que vem lá nas listas de configurações, só que eu tenho que
    poder adicionar ele por aqui"*. Daí a lista ser editável TAMBÉM de dentro do
    formulário do treinamento (é ali, ao procurar e não achar, que se descobre
    que a pessoa ainda não está cadastrada).
    """
    name = models.CharField('Nome', max_length=150, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Palestrante'
        verbose_name_plural = 'Palestrantes'

    def __str__(self):
        return self.name


class ConfigFlightSegment(models.Model):
    """Trecho/tipo de voo do custo aéreo (aba Valores › Aéreo): ex. Voo total,
    Voo do guia, Ida, Volta. Cadastrado nas Configurações."""
    name = models.CharField('Nome', max_length=80, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Trecho aéreo'
        verbose_name_plural = 'Trechos aéreos'

    def __str__(self):
        return self.name


class ConfigFlightClass(models.Model):
    """Classe da passagem aérea (aba Valores › Aéreo): ex. Econômica, Premium
    Economy, Executiva, Primeira Classe. Cadastrada nas Configurações.
    Pode ser personalizada por roteiro (FK itinerary opcional, igual à
    acomodação/cabine): null = global; setado = exclusiva do roteiro."""
    name = models.CharField('Nome', max_length=80)
    # A classe PADRÃO — a estrelinha da lista. Uma só por escopo (o cadastro
    # geral tem a sua; um roteiro com classes próprias tem a dele): é ela que já
    # vem preenchida ao lançar um custo aéreo, porque quase todo roteiro vende
    # sempre na mesma classe e escolher de novo a cada custo é digitação à toa.
    is_default = models.BooleanField('Classe padrão', default=False, db_index=True)
    itinerary = models.ForeignKey('itineraries.Itinerary', null=True, blank=True, on_delete=models.CASCADE, related_name='+')

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['name'], condition=models.Q(itinerary__isnull=True), name='uniq_global_flightclass'),
            models.UniqueConstraint(fields=['itinerary', 'name'], name='uniq_roteiro_flightclass'),
        ]
        verbose_name = 'Classe aérea'
        verbose_name_plural = 'Classes aéreas'

    def __str__(self):
        return self.name


class ConfigInclusion(models.Model):
    """Item que pode estar INCLUSO num pacote/roteiro (ex.: Café da manhã, Traslados,
    Seguro viagem). Cadastrado em Configurações e escolhido nos roteiros."""
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Incluso'
        verbose_name_plural = 'Inclusos'

    def __str__(self):
        return self.name


class ConfigSpecialDate(models.Model):
    """Data especial de um pacote/roteiro (ex.: Réveillon, Carnaval, Natal,
    Semana Santa). Cadastrada em Configurações e escolhida nos roteiros."""
    name = models.CharField('Nome', max_length=200, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Data especial'
        verbose_name_plural = 'Datas especiais'

    def __str__(self):
        return self.name


class ConfigCurrency(models.Model):
    """Moeda como LISTA de referência (código ISO-4217 + símbolo). Criada para
    substituir, no futuro, o choices fixo EUR/USD/BRL. IMPORTANTE: NÃO altera
    o campo Itinerary.base_currency (choices), preservado por compatibilidade —
    esta tabela apenas disponibiliza o cadastro para uso posterior."""
    code   = models.CharField('Código ISO', max_length=3, unique=True, validators=[
        RegexValidator(r'^[A-Z]{3}$', 'Use o código ISO-4217 com 3 letras maiúsculas (ex.: USD).'),
    ])
    name   = models.CharField('Nome', max_length=100)
    symbol = models.CharField('Símbolo', max_length=8, blank=True)

    class Meta:
        ordering = ['code']
        verbose_name = 'Moeda'
        verbose_name_plural = 'Moedas'

    def __str__(self):
        return f'{self.code} — {self.name}'


class AIPrompt(models.Model):
    """O TEXTO de um prompt de IA, quando a operadora quis mudar o padrão.

    Todo prompt do sistema (montar o roteiro, importar hotéis, pontos do mapa,
    lâmina, slides…) nasce com um texto escrito no código — é ele que produz o
    resultado que o sistema espera de volta. Esta tabela guarda SÓ a versão
    editada: sem linha aqui, vale o padrão. É o que permite mexer no texto sem
    mexer no sistema, e voltar atrás apagando a linha ("Restaurar padrão").

    `key` é a chave do prompt no catálogo do front (`utils/promptsDaIA.js`) —
    prompt que sai do catálogo simplesmente para de ser usado, e a linha órfã
    não atrapalha ninguém.
    """
    key        = models.CharField('Prompt', max_length=60, unique=True)
    text       = models.TextField('Texto')
    updated_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+', verbose_name='Alterado por')
    updated_at = models.DateTimeField('Alterado em', auto_now=True)

    class Meta:
        ordering = ['key']
        verbose_name = 'Prompt de IA'
        verbose_name_plural = 'Prompts de IA'

    def __str__(self):
        return self.key


class ConfigBank(models.Model):
    """Banco — a lista do campo "Banco" das contas bancárias da agência
    (Agências › Dados bancários). O nome já traz o código COMPE quando há
    ("341 — Itaú Unibanco"): é como se procura e como aparece na conta."""
    name = models.CharField('Nome', max_length=150, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Banco'
        verbose_name_plural = 'Bancos'

    def __str__(self):
        return self.name


class ConfigBankAccountType(models.Model):
    """Tipo de conta bancária (corrente, poupança, de pagamento…) — a lista do
    campo "Tipo de conta" das contas bancárias da agência."""
    name = models.CharField('Nome', max_length=80, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Tipo de conta bancária'
        verbose_name_plural = 'Tipos de conta bancária'

    def __str__(self):
        return self.name




class ConfigHotelCategory(models.Model):
    """Categoria de hotel (ex.: 5 estrelas, Resort, Boutique). Gerida direto no
    pop-up de hotéis das Configurações."""
    name = models.CharField('Nome', max_length=150, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Categoria de hotel'
        verbose_name_plural = 'Categorias de hotel'

    def __str__(self):
        return self.name


class ConfigHotel(models.Model):
    """Catálogo global de hotéis (Configurações)."""
    name        = models.CharField('Nome', max_length=300, db_index=True)
    city        = models.ForeignKey(ConfigCity, null=True, blank=True, on_delete=models.SET_NULL, related_name='hotels')
    categories  = models.ManyToManyField(ConfigHotelCategory, blank=True, related_name='hotels')
    website     = models.CharField('Site', max_length=2000, blank=True)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    phone       = models.CharField('Telefone', max_length=40, blank=True)
    description = models.TextField('Descrição', blank=True, default='')
    # False = hotel criado só para um roteiro (não aparece no catálogo geral).
    is_global   = models.BooleanField('No catálogo geral', default=True, db_index=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Hotel'
        verbose_name_plural = 'Hotéis'

    def __str__(self):
        return self.name


def boat_media_path(instance, filename):
    """Nome único (uuid) para imagens/vídeos do barco, preservando a extensão."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    return f'boats/{uuid.uuid4().hex}.{ext}'


def hotel_media_path(instance, filename):
    """Nome único (uuid) para imagens/vídeos do hotel, preservando a extensão."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    return f'hotels/{uuid.uuid4().hex}.{ext}'


class ConfigHotelMedia(models.Model):
    """Imagem ou vídeo de um hotel."""
    IMAGE = 'image'
    VIDEO = 'video'
    hotel       = models.ForeignKey(ConfigHotel, on_delete=models.CASCADE, related_name='media')
    file        = models.FileField('Arquivo', upload_to=hotel_media_path, storage=public_media_storage)
    kind        = models.CharField('Tipo', max_length=10, default=IMAGE)
    order       = models.PositiveIntegerField('Ordem', default=0)
    uploaded_at = models.DateTimeField('Enviado em', auto_now_add=True)
    # Soft-delete: "excluir" só marca — o arquivo/registro ficam, e o roteiro pode
    # RESTAURAR (preservando o id) ao reverter as "Alterações pendentes".
    is_deleted  = models.BooleanField('Excluída', default=False, db_index=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Mídia de hotel'
        verbose_name_plural = 'Mídias de hotel'

    def __str__(self):
        return f'{self.hotel_id} · {self.kind}'


class ConfigBoat(models.Model):
    """Catálogo de navios E TRENS (Configurações). Nome, site, descrição e mídias.

    Trem e navio são a mesma coisa para o sistema: um veículo com cabines, que
    entra no roteiro com data de embarque e cujas cabines viram linha de preço.
    Em vez de duplicar tabela, serializer, tela e — pior — as FKs de preço,
    contrato e reserva que apontam para a cabine, o que muda é o `kind`. Quem
    lista filtra por ele; o resto do sistema nem precisa saber.
    """
    kind        = models.CharField('Tipo', max_length=10, choices=TIPO_DE_VEICULO, default='navio', db_index=True)
    name        = models.CharField('Nome', max_length=300, db_index=True)
    website     = models.CharField('Site', max_length=2000, blank=True)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    description = models.TextField('Descrição', blank=True, default='')
    # False = barco criado só para um roteiro (não aparece no catálogo geral).
    is_global   = models.BooleanField('No catálogo geral', default=True, db_index=True)

    # ── A ficha do navio ─────────────────────────────────────────────────────
    # O que o passageiro pergunta antes de escolher a cabine: o que tem a bordo,
    # de quando é o navio (e de quando é a última reforma — num navio de 1998
    # reformado ano passado, a reforma conta mais que o ano de construção),
    # quanta gente leva e quantos decks tem.
    attractions      = models.JSONField('Atrações', default=list, blank=True)
    built_year       = models.PositiveSmallIntegerField('Ano de construção', null=True, blank=True)
    refurbished_year = models.PositiveSmallIntegerField('Ano da última reforma', null=True, blank=True)
    capacity         = models.PositiveIntegerField('Capacidade (passageiros)', null=True, blank=True)
    decks            = models.PositiveSmallIntegerField('Decks', null=True, blank=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Navio/trem'
        verbose_name_plural = 'Navios e trens'

    def __str__(self):
        return self.name


class ConfigBoatMedia(models.Model):
    """Imagem ou vídeo de um barco."""
    IMAGE = 'image'
    VIDEO = 'video'
    boat        = models.ForeignKey(ConfigBoat, on_delete=models.CASCADE, related_name='media')
    file        = models.FileField('Arquivo', upload_to=boat_media_path, storage=public_media_storage)
    kind        = models.CharField('Tipo', max_length=10, default=IMAGE)
    order       = models.PositiveIntegerField('Ordem', default=0)
    uploaded_at = models.DateTimeField('Enviado em', auto_now_add=True)
    # Soft-delete: igual ao hotel — excluir só marca, e o roteiro pode RESTAURAR
    # pelo id ao reverter (o diff limpa de verdade).
    is_deleted  = models.BooleanField('Excluída', default=False, db_index=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Mídia de barco'
        verbose_name_plural = 'Mídias de barco'

    def __str__(self):
        return f'{self.boat_id} · {self.kind}'


class ConfigTerrestreCompany(models.Model):
    """Empresa/transportadora terrestre (Configurações) — usada nos trechos da
    aba Terrestre do roteiro (equivalente à Companhia Aérea dos voos)."""
    name        = models.CharField('Nome', max_length=200, unique=True)
    is_favorite = models.BooleanField('Favorito', default=False, db_index=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Empresa terrestre'
        verbose_name_plural = 'Empresas terrestres'

    def __str__(self):
        return self.name


class DocumentTemplateConfig(models.Model):
    """Calibração/configuração de um gabarito de documento gerado pelo sistema
    (central "Modelos de documentos"). Uma linha por (document_type, model_code).

    Guarda RASCUNHO e PUBLICADO separados: o rascunho só é visto na tela admin e não
    afeta os PDFs de produção; ao PUBLICAR, o rascunho vira publicado, a versão sobe e
    a versão anterior entra no histórico (rollback). O JSON só contém números
    sobrescrevíveis (margens/gaps/dimensões/padding/offset) validados por whitelist —
    nunca código, HTML, caminho ou URL. Padrão de código = published vazio ({})."""
    from django.contrib.auth.models import User as _User

    document_type = models.CharField('Tipo de documento', max_length=40, default='label')
    model_code    = models.CharField('Modelo', max_length=80)   # ex.: 'pimaco-a4356'

    draft_json     = models.JSONField('Rascunho', default=dict, blank=True)
    published_json = models.JSONField('Publicado', default=dict, blank=True)
    version        = models.PositiveIntegerField('Versão publicada', default=0)
    # Histórico imutável (append-only): [{version, config, published_by, published_at, note}]
    history        = models.JSONField('Histórico', default=list, blank=True)

    updated_by   = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    published_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at   = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['document_type', 'model_code'], name='uniq_doc_template'),
        ]
        verbose_name = 'Configuração de modelo de documento'
        verbose_name_plural = 'Configurações de modelos de documento'

    def __str__(self):
        return f'{self.document_type}:{self.model_code} v{self.version}'


# ── Cartão: bandeiras aceitas, gateways e as taxas de cada um ────────────────

class CardBrand(models.Model):
    """Bandeira de cartão que a operadora aceita (Visa, Mastercard, Elo…).

    É cadastro, e não uma lista fixa no código, porque quem aceita o quê muda de
    operadora para operadora e de contrato de adquirência para contrato."""
    name      = models.CharField('Bandeira', max_length=60, unique=True)
    is_active = models.BooleanField('Aceita', default=True)
    order     = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'name']
        verbose_name = 'Bandeira de cartão'
        verbose_name_plural = 'Bandeiras de cartão'

    def __str__(self):
        return self.name


class PaymentGateway(models.Model):
    """Quem processa o cartão — a adquirente/gateway (Stone, Cielo, Getnet…).

    A mesma empresa pode aparecer mais de uma vez quando cobra diferente por
    canal ("Cielo Máquina" e "Cielo Link" são contratos distintos, com tabelas
    distintas): o que identifica aqui é a TABELA de taxas, não a marca."""
    name      = models.CharField('Gateway', max_length=80, unique=True)
    is_active = models.BooleanField('Em uso', default=True)
    notes     = models.TextField('Observações', blank=True, default='')
    order     = models.PositiveIntegerField('Ordem', default=0)

    # QUANDO O DINHEIRO CAI. Na venda no cartão quem define a data não é a
    # agência: a adquirente repassa a 1ª parcela ~30 dias depois da compra e as
    # seguintes de 30 em 30 — e cada contrato de adquirência tem o seu prazo.
    # Sem estes dois números, o contrato pedia ao vendedor uma data que ele não
    # tem como saber, e o Financeiro mostrava um recebível na data errada.
    first_settlement_days    = models.PositiveSmallIntegerField('Repasse da 1ª parcela (dias após a compra)', default=30)
    settlement_interval_days = models.PositiveSmallIntegerField('Intervalo entre repasses (dias)', default=30)

    class Meta:
        ordering = ['order', 'name']
        verbose_name = 'Gateway de pagamento'
        verbose_name_plural = 'Gateways de pagamento'

    def __str__(self):
        return self.name


class GatewayFee(models.Model):
    """A taxa que um gateway cobra por bandeira e número de parcelas.

    `installments = 0` é o débito/à vista sem parcelamento — a linha "0" das
    tabelas das adquirentes, que cobra bem menos que a de 1 parcela e não pode
    ser confundida com ela."""
    gateway      = models.ForeignKey(PaymentGateway, on_delete=models.CASCADE, related_name='fees', verbose_name='Gateway')
    brand        = models.ForeignKey(CardBrand, on_delete=models.CASCADE, related_name='fees', verbose_name='Bandeira')
    installments = models.PositiveSmallIntegerField('Parcelas')
    percent      = models.DecimalField('Taxa (%)', max_digits=6, decimal_places=3)

    class Meta:
        ordering = ['gateway__order', 'gateway__name', 'installments', 'brand__order', 'brand__name']
        constraints = [
            models.UniqueConstraint(fields=['gateway', 'brand', 'installments'], name='uniq_gateway_brand_parcela'),
        ]
        verbose_name = 'Taxa do gateway'
        verbose_name_plural = 'Taxas dos gateways'

    def __str__(self):
        return f'{self.gateway} · {self.brand} · {self.installments}x = {self.percent}%'


class ConfigPricingSkeleton(models.Model):
    """O ESQUELETO DE VALORES — a aba Valores já montada, antes de existir preço.

    Precificar um roteiro começava sempre da mesma folha em branco: alguém tinha
    de lembrar quais custos existem (dois hotéis, o guia local, o transfer), em
    que moeda se cota, qual a quantidade-base, quanto é o markup — e digitar as
    mesmas taxas de sempre, com os mesmos valores de sempre. Quem esquecia um
    custo, vendia sem ele; quem esquecia a taxa, vendia sem a taxa.

    O esqueleto é essa folha PREENCHIDA pela metade. Ele traz os custos já
    DESCRITOS (o "Hotel 1" está lá, esperando o nome do hotel e o valor) e o que
    já se sabe de cor com valor e tudo (a taxa de serviço é sempre a mesma). A
    pessoa que vai cotar não pergunta mais "o que eu preciso preencher?": está
    escrito na tela, linha por linha.

    PARA QUE TIPO DE ROTEIRO ELE SERVE é o que os quatro eixos dizem — categoria,
    tipo (aéreo/rodoviário/marítimo/ferroviário), modalidade e origem. Lista vazia quer dizer "qualquer um". Um roteiro pode
    ter mais de um esqueleto que lhe sirva (dois jeitos de montar um europeu
    aéreo próprio), e é por isso que quem cria escolhe num dropdown: os que
    servem vêm primeiro, mas dá para pegar qualquer outro.

    ELE É COPIADO, NUNCA LIGADO. É a regra da casa em todo cadastro que alimenta
    roteiro (modelos de pagamento, taxas padrão antes dele): mexer no esqueleto
    vale para os roteiros criados daí em diante, e nunca reescreve o que já foi
    cotado ou vendido.
    """
    FREE_MODE_CHOICES = [('absorbed', 'Absorvidos no rateio'), ('excluded', 'Fora do rateio')]
    MARGIN_MODE_CHOICES = [('percent', 'Percentual (%)'), ('decimal', 'Fator (0,x)')]

    name = models.CharField('Nome do esqueleto', max_length=120)

    # ── Para que roteiro ele serve (vazio = qualquer um) ──
    categories = models.JSONField('Categorias atendidas', default=list, blank=True)
    #: O TIPO do roteiro (aéreo, rodoviário, marítimo, ferroviário). Entrou
    #: junto dos outros três porque é o eixo que mais muda o que se cota: um
    #: rodoviário não tem bloqueio aéreo nem taxa de emissão, e um marítimo tem
    #: cabine onde o aéreo tem quarto.
    trip_types = models.JSONField('Tipos atendidos', default=list, blank=True)
    product_kinds = models.JSONField('Modalidades atendidas', default=list, blank=True)
    product_origins = models.JSONField('Origens atendidas', default=list, blank=True)

    # ── O que ele define no roteiro novo ──
    #: Vazio = não mexe na moeda do roteiro (que nasce com a moeda do sistema).
    base_currency = models.CharField('Moeda base', max_length=8, blank=True, default='')

    base_pax = models.PositiveIntegerField('Quantidade-base de passageiros', default=15)
    free_pax = models.PositiveIntegerField('Passageiros gratuitos', default=0)
    free_mode = models.CharField('Tratamento dos gratuitos', max_length=12,
                                 choices=FREE_MODE_CHOICES, default='absorbed')
    margin_mode = models.CharField('Tipo do markup', max_length=10,
                                   choices=MARGIN_MODE_CHOICES, default='percent')
    margin_percent = models.DecimalField('Markup (valor)', max_digits=10, decimal_places=4, default=80)
    final_fee_percent = models.DecimalField('Taxa final (%)', max_digits=6, decimal_places=3, default=0)

    #: Percentuais de reserva — `null` mantém a herança de Configurações › Reservas,
    #: que é o que um esqueleto que não quer opinar sobre isso deve fazer.
    reserva_online_percent = models.DecimalField('Reserva online (%)', max_digits=6, decimal_places=3,
                                                 null=True, blank=True)
    pagamento_imediato_percent = models.DecimalField('Pagamento imediato (%)', max_digits=6, decimal_places=3,
                                                     null=True, blank=True)
    reserva_operadora_percent = models.DecimalField('Exclusiva da operadora (%)', max_digits=6, decimal_places=3,
                                                    null=True, blank=True)
    reservation_deadline_hours = models.PositiveIntegerField('Prazo da reserva (horas)', null=True, blank=True)

    notes = models.TextField('Observações', blank=True, default='')
    is_active = models.BooleanField('Ativo', default=True)
    order = models.PositiveIntegerField('Ordem', default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'name']
        verbose_name = 'Esqueleto de valores'
        verbose_name_plural = 'Esqueletos de valores'

    def __str__(self):
        return self.name

    #: Os campos que viram a configuração do cálculo do roteiro
    #: (`ItineraryPricingConfig`). O nome é o mesmo dos dois lados de propósito:
    #: renomear um sem o outro é como o padrão some do roteiro sem aviso.
    CAMPOS_DO_CALCULO = (
        'base_pax', 'free_pax', 'free_mode',
        'margin_mode', 'margin_percent', 'final_fee_percent',
        'reserva_online_percent', 'pagamento_imediato_percent',
        'reserva_operadora_percent', 'reservation_deadline_hours',
    )

    def valores_do_calculo(self):
        """O que gravar no `ItineraryPricingConfig` do roteiro novo."""
        return {campo: getattr(self, campo) for campo in self.CAMPOS_DO_CALCULO}


class ConfigPricingSkeletonItem(models.Model):
    """UMA LINHA DO ESQUELETO — o custo já descrito, com ou sem valor.

    É o espelho do `ItineraryCostItem` reduzido ao que faz sentido ANTES de o
    roteiro existir. O que fica de fora é tudo o que só nasce dentro dele —
    saída, acomodação, cabine, trecho aéreo, prazos de pagamento: um roteiro
    recém-criado ainda não tem nada disso, e chutar aqui faria o custo nascer
    preso a um escopo que ninguém escolheu.

    O VALOR É OPCIONAL, e é esse o ponto: "Hotel 1" entra sem valor nenhum,
    esperando a cotação; a taxa de serviço entra com o valor que ela sempre tem.
    """
    COST_TYPE_CHOICES = [('per_person', 'Por pessoa'), ('group', 'Do grupo')]
    RATEIO_CHOICES = [('base', 'Pela quantidade-base'), ('none', 'Sem rateio')]
    BASIS_CHOICES = [
        ('per_person', 'Por pessoa'), ('per_person_night', 'Por pessoa / noite'),
        ('per_room', 'Por quarto'), ('per_room_night', 'Por quarto / noite'),
        ('block_total', 'Total do bloco'),
    ]

    skeleton = models.ForeignKey(ConfigPricingSkeleton, on_delete=models.CASCADE, related_name='items')
    # Nem a descrição é obrigatória: quem escreve o esqueleto às vezes ainda
    # não sabe o nome do que vai cotar. Quem dá nome à linha em branco no
    # roteiro é `core/esqueletoDeValores.custo_da_linha`.
    description = models.CharField('Descrição', max_length=200, blank=True, default='')
    category = models.CharField('Categoria', max_length=80, blank=True, default='Outros')
    supplier = models.CharField('Fornecedor', max_length=160, blank=True, default='')
    cost_type = models.CharField('Tipo de custo', max_length=12, choices=COST_TYPE_CHOICES, default='per_person')
    currency = models.CharField('Moeda', max_length=8, blank=True, default='')
    #: Zero é um valor legítimo aqui: quer dizer "ainda não sei".
    unit_value = models.DecimalField('Valor unitário', max_digits=18, decimal_places=6, default=0)
    quantity = models.DecimalField('Quantidade', max_digits=12, decimal_places=3, default=1)
    basis = models.CharField('Base do cálculo', max_length=20, choices=BASIS_CHOICES, default='per_person')
    occupancy = models.PositiveIntegerField('Ocupação', default=1)
    nights = models.PositiveIntegerField('Noites', default=1)
    rateio_rule = models.CharField('Regra de rateio', max_length=12, choices=RATEIO_CHOICES, default='base')
    is_fee = models.BooleanField('É taxa (cobrada à parte)', default=False)
    included_in_price = models.BooleanField('Entra no preço', default=True)

    # Os campos de ESCOPO que vêm de catálogo, e por isso existem antes do
    # roteiro: o tipo de acomodação (Duplo, Single), a categoria de cabine e a
    # classe aérea. O que NÃO entra aqui é o que só nasce dentro do roteiro —
    # saída, trecho, prazos de pagamento —, porque um roteiro recém-criado não
    # tem nada disso e o custo nasceria preso a um escopo que ninguém escolheu.
    accommodation_type = models.PositiveIntegerField('Tipo de acomodação', null=True, blank=True)
    accommodation_capacity = models.PositiveIntegerField('Capacidade da acomodação', null=True, blank=True)
    ship_cabin = models.PositiveIntegerField('Cabine', null=True, blank=True)
    flight_class = models.PositiveIntegerField('Classe aérea', null=True, blank=True)
    optional_label = models.CharField('Opcional', max_length=160, blank=True, default='')
    tax_kind = models.CharField('Tipo da taxa', max_length=10, blank=True, default='')
    tax_value = models.DecimalField('Valor da taxa', max_digits=12, decimal_places=4, null=True, blank=True)
    tax_name = models.CharField('Nome da taxa', max_length=120, blank=True, default='')
    fee_capacities = models.JSONField('Capacidades da taxa', default=list, blank=True)
    notes = models.TextField('Observações', blank=True, default='')
    is_active = models.BooleanField('Ativo', default=True)
    order = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Linha do esqueleto'
        verbose_name_plural = 'Linhas do esqueleto'

    def __str__(self):
        return self.description
