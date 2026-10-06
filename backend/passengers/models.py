import uuid
import os
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada
from django.contrib.auth.models import User

from core.storages import public_media_storage


# O NOME DO ARQUIVO NO DISCO É SORTEADO, e só a extensão vem de fora
# (regra em `core/nomesDeDownload.py`). Era um `upload_to` de texto: o Django
# então grava o arquivo com o NOME QUE O CLIENTE MANDOU, e esse nome fica no
# banco dentro do caminho — "passengers/IMG_20260114_093512.jpg". Além de inútil,
# o caminho virava adivinhável: quem soubesse o nome do arquivo acertava a URL.
def passenger_photo_path(instance, filename):
    """A foto do passageiro: `passengers/<uuid>.<ext>` (a extensão real é
    quase sempre .webp — todo upload passa pelo `core.images`)."""
    ext = os.path.splitext(filename)[1].lower() or '.webp'
    return f'passengers/{uuid.uuid4().hex}{ext}'


def secure_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"passenger_docs/{instance.passenger_id}/{uuid.uuid4().hex}{ext}"


def staging_upload_path(instance, filename):
    """A foto que ainda está esperando o formulário. Mesmo storage privado dos
    documentos (não é servida por URL nenhuma) e nome sorteado — quem souber o
    caminho de um não adivinha o do outro.

    A PASTA DIZ DE QUEM É A ESPERA. São duas portas: a do LINK (presa a um
    pedido) e a de DENTRO (presa a um passageiro). Só o pedido entrava no
    caminho, então tudo o que vinha da agência caía numa pasta chamada
    literalmente "None" — um monte de foto de documento junta, sem dizer de
    quem, e impossível de conferir a olho quando alguém pergunta o que está
    guardado ali (Fred, 24/09/2026).
    """
    ext = os.path.splitext(filename)[1].lower()
    dono = f'pedido-{instance.request_id}' if instance.request_id else f'passageiro-{instance.passenger_id}'
    return f"doc_staging/{dono}/{uuid.uuid4().hex}{ext}"


class Passenger(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('full_name', 'first_name', 'last_name', 'email', 'cpf', 'rg', 'passport', 'phone1', 'mobile', 'city',)

    GENDER_CHOICES = []  # sem choices — aceita qualquer valor da lista de gêneros configurável
    STATUS_CHOICES = [
        ('active',   'Ativo'),
        ('inactive', 'Inativo'),
        ('rascunho', 'Rascunho'),
    ]
    SEAT_CHOICES = [
        ('corredor', 'Corredor'),
        ('janela',   'Janela'),
        ('meio',     'Meio'),
    ]
    STATE_CHOICES = [
        ('AC','AC'),('AL','AL'),('AP','AP'),('AM','AM'),('BA','BA'),('CE','CE'),
        ('DF','DF'),('ES','ES'),('GO','GO'),('MA','MA'),('MT','MT'),('MS','MS'),
        ('MG','MG'),('PA','PA'),('PB','PB'),('PR','PR'),('PE','PE'),('PI','PI'),
        ('RJ','RJ'),('RN','RN'),('RS','RS'),('RO','RO'),('RR','RR'),('SC','SC'),
        ('SP','SP'),('SE','SE'),('TO','TO'),
    ]

    # ── Dados básicos ──────────────────────────────────────────────
    first_name  = models.CharField('Primeiro nome', max_length=100, blank=True)
    last_name   = models.CharField('Sobrenome', max_length=100, blank=True)
    full_name   = models.CharField('Nome completo', max_length=200, blank=True, db_index=True)
    # null=True para permitir rascunho sem e-mail (vários NULL não colidem no unique).
    email             = models.EmailField('E-mail', unique=True, null=True, blank=True)
    email_emergency1  = models.EmailField('E-mail contato de emergência 1', blank=True)
    email_emergency2  = models.EmailField('E-mail contato de emergência 2', blank=True)
    native_language   = models.CharField('Língua materna', max_length=100, blank=True)
    other_languages   = models.TextField('Outras línguas', blank=True)
    birth_date  = models.DateField('Data de nascimento', null=True, blank=True)
    birth_place = models.CharField('Local de nascimento', max_length=200, blank=True)
    # NASCE VAZIA (Fred, 24/09/2026: "o Brasil não pode vir pré-preenchido").
    # O campo vinha com 'BRASILEIRA' de fábrica, então todo passageiro criado
    # sem passar por ele — importação, cadastro rápido, link do passageiro —
    # nascia com uma nacionalidade que ninguém informou. Num campo de
    # IDENTIDADE isso é pior do que vazio: vazio a tela cobra (é obrigatório e
    # tem estrela), preenchido sozinho passa por conferido.
    nationality        = models.CharField('Nacionalidade principal', max_length=100, blank=True)
    other_nationalities= models.TextField('Outras nacionalidades', blank=True)
    gender      = models.CharField('Gênero', max_length=100, blank=True)  # armazena nome completo (ex: "Feminino")
    profession  = models.CharField('Profissão', max_length=200, blank=True)
    is_foreign  = models.BooleanField('Estrangeiro', default=False)
    is_verified = models.BooleanField('Cadastro verificado', default=False)
    is_guide    = models.BooleanField('Guia acompanhante', default=False)
    agencies    = models.ManyToManyField(
        'agencies.Agency',
        blank=True, verbose_name='Agências', related_name='passengers'
    )
    # Necessidades especiais (catálogo em Configurações). Multi-seleção.
    special_needs = models.ManyToManyField(
        'config_api.ConfigSpecialNeed',
        blank=True, verbose_name='Necessidades especiais', related_name='passengers'
    )
    # Alergias (catálogo em Configurações). Multi-seleção, lista à parte das
    # necessidades especiais: necessidade é o que se PROVIDENCIA, alergia é o
    # que se EVITA, e quem lê cada uma costuma ser gente diferente.
    allergies = models.ManyToManyField(
        'config_api.ConfigAllergy',
        blank=True, verbose_name='Alergias', related_name='passengers'
    )

    # ── Documentos ─────────────────────────────────────────────────
    cpf              = models.CharField('CPF', max_length=20, blank=True, db_index=True)
    rg               = models.CharField('RG', max_length=30, blank=True)
    rg_issue_date    = models.DateField('Expedição do RG', null=True, blank=True)
    rg_issuer        = models.CharField('Órgão expedidor do RG', max_length=50, blank=True)
    passport          = models.CharField('Passaporte', max_length=50, blank=True)
    passport_country  = models.CharField('País do passaporte', max_length=10, blank=True)
    passport_issue    = models.DateField('Data de emissão do passaporte', null=True, blank=True)
    passport_expiry   = models.DateField('Validade do passaporte', null=True, blank=True)
    passport2         = models.CharField('Segundo passaporte', max_length=50, blank=True)
    passport2_country = models.CharField('País do 2º passaporte', max_length=10, blank=True)
    rne              = models.CharField('RNE', max_length=50, blank=True)
    rne_expiry       = models.DateField('Validade do RNE', null=True, blank=True)
    rne_issue        = models.DateField('Data de emissão do RNE', null=True, blank=True)

    # ── Telefones ──────────────────────────────────────────────────
    # O QUE CADA UM É NA TELA (e o nome aqui é histórico, de quando eram três
    # telefones quaisquer): `phone1` é o CELULAR da pessoa — o número dela, o
    # único obrigatório —, e os outros dois são os CONTATOS DE EMERGÊNCIA 1 e
    # 2. Renomear a coluna custaria uma migração e não mudaria nada; o que
    # importa é que a ficha, o log e a conferência falem a mesma língua
    # (`utils/camposDaConferencia.js`, `audit/tracking.py::FIELD_LABELS`).
    phone1  = models.CharField('Telefone 1', max_length=30, blank=True)
    phone2  = models.CharField('Telefone 2', max_length=30, blank=True)
    mobile  = models.CharField('Celular', max_length=30, blank=True)

    # ── Preferências ───────────────────────────────────────────────
    FLIGHT_CLASS_CHOICES = [
        ('economy',         'Classe Econômica'),
        ('premium_economy', 'Econômica Premium'),
        ('business',        'Classe Executiva (Business)'),
        ('first',           'Primeira Classe'),
    ]
    flight_class    = models.CharField('Classe de voo', max_length=20, choices=FLIGHT_CLASS_CHOICES, blank=True)
    seat_preference = models.CharField('Preferência de assento', max_length=20, choices=SEAT_CHOICES, blank=True)
    seat_position   = models.CharField('Posição no avião', max_length=10,
                          choices=[('frente','Frente'),('meio','Meio'),('fundo','Fundo')], blank=True)
    diet_type       = models.CharField('Tipo de alimentação', max_length=100, blank=True)
    diet_notes      = models.TextField('Observações alimentares', blank=True)
    receives_mail   = models.BooleanField('Receber mala direta impressa', default=False)

    # ── Endereço ───────────────────────────────────────────────────
    cep          = models.CharField('CEP', max_length=10, blank=True)
    street       = models.CharField('Endereço', max_length=200, blank=True)
    number       = models.CharField('Número', max_length=20, blank=True)
    complement   = models.CharField('Complemento', max_length=100, blank=True)
    neighborhood = models.CharField('Bairro', max_length=100, blank=True)
    city         = models.CharField('Cidade', max_length=100, blank=True)
    state        = models.CharField('Estado', max_length=2, choices=STATE_CHOICES, blank=True)
    country      = models.CharField('País', max_length=100, default='Brasil', blank=True)

    # ── Sistema ────────────────────────────────────────────────────
    status     = models.CharField('Status', max_length=10, choices=STATUS_CHOICES, default='active')
    notes      = models.TextField('Observações', blank=True)
    photo      = models.ImageField('Foto', upload_to=passenger_photo_path, storage=public_media_storage, null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='passengers_created', verbose_name='Criado por')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    # ── Lixeira (soft-delete) — nunca é removido de fato do banco ──
    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    class Meta:
        verbose_name        = 'Passageiro'
        verbose_name_plural = 'Passageiros'
        ordering            = ['full_name']
        constraints = [
            # UM CPF, UM CADASTRO — a trava no banco, que vale para qualquer
            # caminho (tela, API, importação de planilha). Só o que é cadastro
            # DE VERDADE entra: o excluído está na lixeira e pode carregar o
            # CPF de quem ficou, o rascunho é meio cadastro e o vazio é o
            # estrangeiro, que não tem CPF. O `save()` canoniza a forma, senão
            # "069.309.480-04" e "06930948004" passariam como dois documentos.
            models.UniqueConstraint(
                fields=['cpf'],
                condition=~models.Q(cpf='') & models.Q(is_deleted=False) & ~models.Q(status='rascunho'),
                name='uniq_cpf_de_passageiro_ativo',
            ),
        ]

    def save(self, *args, **kwargs):
        """O NOME É GRAVADO EM MAIÚSCULAS, venha de onde vier.

        Aqui e não no serializer de propósito: a tela, a importação de planilha
        e a API passam todas por este ponto, e o que não passar por ele não
        grava passageiro nenhum. Fazer isso só na tela deixaria a importação
        entrar por baixo — e são justamente as importações que trazem nome
        digitado por outra pessoa, em outro lugar, com outra convenção."""
        from core.nomeDePassageiro import nome_de_passageiro
        # O CPF TAMBÉM TEM UMA FORMA SÓ, pelo mesmo motivo: o campo guardava o
        # que foi digitado, e o mesmo documento entrava como "069.309.480-04"
        # por uma porta e "06930948004" por outra. Duas formas do mesmo CPF são
        # duas pessoas para qualquer conferência — inclusive para o índice
        # único do banco (ver `passengers/cpf_unico.py`).
        from .cpf_unico import canonico as _cpf_canonico
        self.cpf = _cpf_canonico(self.cpf)
        self.first_name = nome_de_passageiro(self.first_name)
        self.last_name = nome_de_passageiro(self.last_name)
        if self.first_name or self.last_name:
            self.full_name = f"{self.first_name} {self.last_name}".strip()
        self.full_name = nome_de_passageiro(self.full_name)
        # E SE ALGUÉM SALVAR SÓ O PRIMEIRO NOME?
        #
        # `update_fields` diz ao banco quais colunas gravar. Passando
        # `['first_name']`, o recálculo acima acontece mas NÃO É GRAVADO: o
        # `full_name` — o campo por onde toda busca procura — congela no valor
        # antigo, e a pessoa some do seletor com o nome novo. Hoje nenhum ponto
        # do sistema faz isso; basta um dia alguém fazer, e o sintoma seria
        # exatamente "renomeei e agora não acho".
        campos = kwargs.get('update_fields')
        if campos is not None:
            campos = set(campos)
            if campos & {'first_name', 'last_name'}:
                kwargs['update_fields'] = campos | {'full_name'}
        super().save(*args, **kwargs)

    def __str__(self):
        return self.full_name


class PassengerDocument(models.Model):
    DOC_TYPE_CHOICES = [
        ('passport',    'Passaporte'),
        ('rg',          'Carteira de Identidade (RG)'),
        ('cnh',         'Carteira de Motorista (CNH)'),
        ('visa',        'Visto'),
        ('birth_cert',  'Certidão de Nascimento'),
        ('cpf_card',    'Cartão CPF'),
        ('voter_id',    'Título de Eleitor'),
        ('work_permit', 'Autorização de Trabalho'),
        ('residence',   'Comprovante de Residência'),
        ('vaccine',     'Vacina'),
        ('other',       'Outro'),
    ]

    passenger     = models.ForeignKey(Passenger, on_delete=models.CASCADE, related_name='documents')
    doc_type      = models.CharField('Tipo', max_length=50)  # sem choices para suportar tipos customizados
    label         = models.CharField('Nome personalizado', max_length=200, blank=True)
    file          = models.FileField('Arquivo', upload_to=secure_upload_path)
    # O NOME QUE O CLIENTE DEU AO ARQUIVO NÃO É GUARDADO (regra em
    # `core/nomesDeDownload.py`): "IMG_20260114.jpg" não diz de quem é nem do
    # que é, e o download monta o nome dos DADOS — tipo, pessoa e validade.
    file_size     = models.PositiveIntegerField('Tamanho (bytes)', default=0)
    mime_type     = models.CharField('Tipo MIME', max_length=100, blank=True)
    doc_number    = models.CharField('Número do documento', max_length=100, blank=True)
    doc_model     = models.CharField('Modelo do documento', max_length=20, blank=True)
    doc_category  = models.CharField('Categoria / Classe', max_length=20, blank=True)  # ex: classe da CNH
    issued_date   = models.DateField('Data de emissão', null=True, blank=True)
    expiry_date   = models.DateField('Validade', null=True, blank=True)
    issued_by     = models.CharField('Emissor / Órgão', max_length=200, blank=True)
    # OS CAMPOS QUE A CASA CRIOU. O tipo de documento é configurável
    # (Configurações › Tipos de documento): quem cadastra pode acrescentar
    # "Nome do passageiro", "Nome da mãe", "Número da via". Para esses não há
    # coluna — e não pode haver, porque eles nascem depois do banco. Ficam aqui,
    # por chave: {'nome_do_passageiro': 'MARIA SOUZA'}. Sem isto, o campo novo
    # aparecia no cadastro, era digitado pelo cliente e o sistema o descartava
    # em silêncio na hora de gravar.
    # `db_default`: servidor com código antigo ainda insere documentos sem saber
    # desta coluna (ver a regra em docs/SYSTEM_DESIGN_GUIDE.md).
    extra_fields  = models.JSONField('Campos personalizados', default=dict, blank=True, db_default={})
    notes         = models.TextField('Notas', blank=True)
    # ONDE A FRENTE TERMINA, quando o arquivo traz os dois lados empilhados.
    # É o que permite endireitar UM LADO só: a foto da frente sai deitada e a de
    # trás não, e girar a imagem inteira consertaria uma quebrando a outra.
    # Nulo = um lado só (ou documento guardado antes desta marca existir).
    divisao_y     = models.PositiveIntegerField('Fim da frente (px)', null=True, blank=True)
    # O ENQUADRAMENTO, e não a imagem cortada (Fred, 24/09/2026: "cortar não
    # pode ser destrutivo"). Um retângulo em frações da imagem
    # ({x, y, w, h}, 0 a 1 — o mesmo vocabulário do front); vazio = imagem
    # inteira. Quem expõe o documento corta na hora de servir (`core/recorte.py`
    # guarda o resultado, então o corte acontece uma vez só), e o arquivo do
    # disco continua sendo a foto completa: desfazer é apagar este campo.
    # `db_default`: servidor com código antigo ainda insere documento sem saber
    # desta coluna (ver a regra em docs/SYSTEM_DESIGN_GUIDE.md).
    recorte       = models.JSONField('Recorte da imagem', default=dict, blank=True, db_default={})
    uploaded_at   = models.DateTimeField('Enviado em', auto_now_add=True)

    # ── A MARCA DA TENTATIVA, para repetir sem duplicar ──────────────────────
    # Quando a resposta não volta, quem enviou não sabe se o documento foi
    # guardado: a conexão caiu depois de os bytes subirem, o proxy desistiu de
    # esperar, a aba foi fechada. Mandar de novo criava a SEGUNDA cópia; não
    # mandar arriscava ficar sem nenhuma. Por isso quem envia carimba a
    # tentativa com um número sorteado: chegando o mesmo carimbo de novo, o
    # servidor devolve o documento que já gravou em vez de criar outro — e
    # repetir passa a ser seguro, que é o que torna a subida confiável numa
    # rede ruim.
    #
    # Nulo nos documentos guardados antes disto (e em quem não manda carimbo):
    # vários nulos convivem com `unique`, um mesmo carimbo não.
    upload_uid    = models.CharField('Carimbo do envio', max_length=64,
                                     null=True, blank=True, default=None, unique=True)

    #: O que a view `preview` sabe servir inline (ela confere os BYTES; aqui é
    #: só quem vale a pena tentar).
    PREVIA_SERVIVEL = ('image/', 'application/pdf')

    @property
    def preview_url(self):
        """O endereço da prévia — foto e PDF. `None` no que o navegador não
        desenha: prometer prévia de um .docx daria uma caixa quebrada na tela.

        Vive aqui porque quem mostra o documento é mais de um lugar (a ficha do
        passageiro e a lista de passageiros), e a regra tem de ser a mesma."""
        if (self.mime_type or '').startswith(self.PREVIA_SERVIVEL):
            # A MARCA VAI NA URL, e ela conta o ARQUIVO E O ENQUADRAMENTO.
            #
            # O endereço da prévia é fixo e a resposta fica uma hora no
            # navegador — então tudo o que muda a imagem precisa mudar o
            # endereço, senão a tela mostra o que já foi trocado.
            #
            # A marca só olhava o recorte. Um documento SEM corte, girado,
            # mantinha o mesmo endereço: girar grava um arquivo novo (de
            # propósito, para não deixar cache servindo a versão torta) e a
            # marca não via isso. A foto deitada ficava na tela até o prazo
            # vencer. Agora ela sai dos dois — ver `core/recorte.selo_da_previa`.
            from core.recorte import selo_da_previa
            return (f'/api/passengers/documents/{self.id}/preview/'
                    f'?r={selo_da_previa(self.file.name if self.file else "", self.recorte)}')
        return None

    # ── De onde veio, e se já foi conferido ──────────────────────────────────
    # O documento pode chegar por duas portas: a agência anexa (como sempre) ou
    # o PRÓPRIO CLIENTE manda pelo link que recebeu. O que vem de fora não vale
    # sozinho: chega como 'pending' e alguém da agência confere a foto e os
    # dados antes. Foto ilegível e número digitado errado são o caso comum, e
    # descobrir isso no balcão do aeroporto é tarde demais.
    ORIGIN_CHOICES = [('agencia', 'Enviado pela agência'), ('cliente', 'Enviado pelo cliente')]
    REVIEW_CHOICES = [('pending', 'Aguardando conferência'), ('approved', 'Conferido'), ('rejected', 'Recusado')]
    origin        = models.CharField('Origem', max_length=10, choices=ORIGIN_CHOICES, default='agencia')
    # Vazio = não passa por conferência (o caminho de sempre, da agência).
    review_status = models.CharField('Conferência', max_length=10, choices=REVIEW_CHOICES, blank=True, default='')
    reviewed_by   = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name='+', verbose_name='Conferido por')
    reviewed_at   = models.DateTimeField('Conferido em', null=True, blank=True)
    review_note   = models.CharField('Motivo da recusa', max_length=300, blank=True, default='')

    class Meta:
        verbose_name        = 'Documento'
        verbose_name_plural = 'Documentos'
        ordering            = ['-uploaded_at']

    def __str__(self):
        label = self.label or dict(self.DOC_TYPE_CHOICES).get(self.doc_type, self.doc_type)
        return f'{label} — {self.passenger}'


class DocumentRequest(models.Model):
    """PEDIDO DE DOCUMENTO AO CLIENTE — a porta que ele usa para mandar o
    passaporte sem ter conta no sistema.

    A agência precisa do documento e não o tem; em vez de pedir por WhatsApp e
    receber uma foto tremida por e-mail, ela gera um endereço (ou um QR para o
    próprio cliente ler com o celular) que abre uma página só de envio: a foto
    enquadrada, os campos do documento e pronto. O que chega entra no cadastro
    como `origin='cliente'` e `review_status='pending'` — ver PassengerDocument.

    É a SEGUNDA porta do sistema aberta a quem não tem conta, e a primeira que
    ESCREVE. Vale a mesma doutrina do link público do Drive (ver o guia), mais o
    que só um endereço de escrita exige:

    · **O token é a autorização** — `secrets.token_urlsafe(32)`, sem relação com
      o id do passageiro nem com a hora.
    · **Segundo fator:** a data de nascimento do cadastro. Link encaminhado no
      WhatsApp, print de tela ou histórico do navegador não bastam para abrir.
      Cadastro sem data cai no modo só-token (a tela avisa ao gerar).
    · **Cinco erros QUEIMAM o pedido** (`failed_checks`), como o desafio de 2FA:
      o limite duro é por pedido, não por IP — um escritório inteiro sai pelo
      mesmo IP, e um atacante troca de IP.
    · **Uso único e 48h.** Chegou o documento, o endereço fecha (`used_at`).
      Foto ruim? A agência gera outro — é um clique, e um endereço que continua
      aberto é um endereço que vaza.
    · **Tudo o que nega, nega com 404**: expirado, usado, revogado, queimado ou
      inexistente respondem igual. Um 403 confirmaria que aquele endereço
      existiu.
    · **Revogar não apaga a linha** (`revoked_at`): fica o histórico de que o
      pedido existiu, quem o criou e quantas vezes foi aberto.
    """
    passenger  = models.ForeignKey(Passenger, on_delete=models.CASCADE, related_name='document_requests')
    # VÁRIOS documentos no mesmo endereço: quem precisa do RG e do passaporte
    # manda um link só, e o cliente resolve tudo numa sentada. Lista de chaves de
    # tipo (`CustomDocType.key`), na ordem em que serão pedidos.
    doc_types  = models.JSONField('Documentos pedidos', default=list)
    token      = models.CharField('Token', max_length=64, unique=True, db_index=True)
    # Falso quando o cadastro não tem data de nascimento: sem ela não há o que
    # conferir, e exigir um dado que não existe travaria o cliente para sempre.
    requires_birth_date = models.BooleanField('Pede data de nascimento', default=True)
    created_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+', verbose_name='Criado por')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    expires_at = models.DateTimeField('Expira em')
    opens         = models.PositiveIntegerField('Aberturas', default=0)
    failed_checks = models.PositiveIntegerField('Erros na conferência', default=0)
    used_at    = models.DateTimeField('Documento recebido em', null=True, blank=True)
    revoked_at = models.DateTimeField('Fechado em', null=True, blank=True)
    documents  = models.ManyToManyField(PassengerDocument, blank=True, related_name='+',
                                       verbose_name='Documentos recebidos')

    ERROS_ATE_QUEIMAR = 5

    class Meta:
        ordering            = ['-created_at']
        verbose_name        = 'Pedido de documento'
        verbose_name_plural = 'Pedidos de documento'

    def __str__(self):
        return f'{", ".join(self.doc_types or [])} — {self.passenger}'

    def faltando(self):
        """Os tipos que ainda não chegaram. É o que a página do cliente pede em
        seguida, e o que decide quando o endereço fecha: uso único quer dizer
        'até completar o pedido', não 'até o primeiro arquivo'."""
        recebidos = {d.doc_type for d in self.documents.all()}
        return [t for t in (self.doc_types or []) if t not in recebidos]

    @property
    def queimado(self):
        return self.failed_checks >= self.ERROS_ATE_QUEIMAR

    @property
    def aberto(self):
        """Ainda dá para enviar por aqui? Uma pergunta só, para as três telas e
        os três endpoints não divergirem no que consideram 'aberto'."""
        from django.utils import timezone
        return (self.revoked_at is None and self.used_at is None
                and not self.queimado and self.expires_at > timezone.now())
        # (used_at só é marcado quando o ÚLTIMO documento pedido chega — ver
        #  `faltando`; até lá o endereço segue aberto para o cliente continuar.)

    @property
    def situacao(self):
        """Para a tela da agência dizer o que houve, em uma palavra."""
        if self.used_at:    return 'recebido'
        if self.revoked_at: return 'fechado'
        if self.queimado:   return 'queimado'
        from django.utils import timezone
        if self.expires_at <= timezone.now(): return 'expirado'
        return 'aberto'


class DocumentUploadStaging(models.Model):
    """A FOTO QUE JÁ SUBIU, ESPERANDO O RESTO DO FORMULÁRIO.

    Quem preenche está no celular, muitas vezes numa conexão ruim: subir a foto
    só no "Enviar" deixava a pessoa olhando um botão travado sem saber se estava
    acontecendo alguma coisa — e, no 3G do interior, uma foto de 4 MB demora o
    bastante para ela achar que o site quebrou e fechar a página.

    Agora a foto começa a subir assim que é confirmada, enquanto a pessoa digita
    o número e as datas. Ela fica AQUI, presa ao pedido, sem virar documento de
    ninguém: o documento só nasce quando o formulário chega.

    O que protege esta porta:
      · o arquivo passa pela MESMA validação do envio final (assinatura do
        conteúdo, não a extensão) e volta re-encodado em WebP — sem EXIF e sem
        GPS, que numa foto de documento é a casa da pessoa;
      · ela só existe enquanto o pedido está aberto, e some junto com ele
        (CASCADE) ou quando o documento é criado;
      · desistiu (fechou a aba, recarregou), a página avisa e o arquivo é
        apagado na hora; o que escapar disso morre na varredura por idade;
      · é UMA por lado de cada tipo do pedido: mandar de novo substitui, então
        ninguém acumula arquivo no servidor tentando.
    """
    LADOS = [('frente', 'Frente'), ('verso', 'Verso')]

    """DUAS PORTAS, UMA ÁREA DE ESPERA.

    A espera nasceu para o LINK (o passageiro manda a própria foto, sem estar
    logado) e é presa ao pedido. O cadastro feito DE DENTRO do sistema tem o
    mesmo problema — quem está na agência também fotografa o documento e também
    esperava o "Enviar" para a foto começar a subir —, mas não tem pedido
    nenhum: tem um passageiro e alguém logado.

    Então quem identifica a espera muda conforme a porta:
      · pelo link  → o PEDIDO (`request`), que já limita o que pode ser mandado
                     e quando;
      · por dentro → o PASSAGEIRO mais o CARIMBO daquele envio
                     (`utils/carimboDoEnvio`), que é o que separa dois
                     cadastros abertos ao mesmo tempo, por duas pessoas, para o
                     mesmo passageiro.

    Uma área só, e não duas parecidas: a validação do arquivo, a substituição ao
    mandar de novo, a limpeza por idade e o apagar ao desistir valem para as
    duas portas sem ninguém precisar lembrar de copiar.
    """

    request   = models.ForeignKey(DocumentRequest, on_delete=models.CASCADE, related_name='stagings',
                                  null=True, blank=True)
    passenger = models.ForeignKey('Passenger', on_delete=models.CASCADE, related_name='stagings',
                                  null=True, blank=True)
    carimbo   = models.CharField('Carimbo do envio', max_length=64, blank=True, default='')
    doc_type  = models.CharField('Tipo do documento', max_length=30)
    lado      = models.CharField('Lado', max_length=6, choices=LADOS, default='frente')
    file      = models.FileField('Arquivo', upload_to=staging_upload_path)
    file_size = models.PositiveIntegerField('Tamanho', default=0)
    mime_type = models.CharField('Tipo MIME', max_length=100, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Uma foto por lado de cada tipo, em cada porta: mandar de novo
            # (endireitou, tirou outra) SUBSTITUI, em vez de acumular arquivo
            # no servidor a cada tentativa.
            models.UniqueConstraint(fields=['request', 'doc_type', 'lado'],
                                    condition=models.Q(request__isnull=False),
                                    name='espera_unica_por_pedido'),
            models.UniqueConstraint(fields=['passenger', 'carimbo', 'doc_type', 'lado'],
                                    condition=models.Q(passenger__isnull=False),
                                    name='espera_unica_por_carimbo'),
            # Ou é de um pedido, ou é de um passageiro — nunca as duas coisas,
            # nunca nenhuma. Uma linha órfã aqui seria um arquivo que ninguém
            # apaga e ninguém usa.
            models.CheckConstraint(
                condition=(models.Q(request__isnull=False, passenger__isnull=True)
                           | models.Q(request__isnull=True, passenger__isnull=False)),
                name='espera_de_uma_porta_so'),
        ]
        verbose_name = 'Foto em espera'
        verbose_name_plural = 'Fotos em espera'

    def __str__(self):
        onde = f'pedido {self.request_id}' if self.request_id else f'passageiro {self.passenger_id}'
        return f'{self.doc_type}/{self.lado} do {onde}'

    def apagar_com_arquivo(self):
        """Some com o registro — e o arquivo vai junto.

        Quem apaga o arquivo é a limpeza central do sistema
        (`core/file_cleanup.py`, registrada em `dashboard/apps.py`), a mesma dos
        documentos e dos contratos: ela cobre o CASCADE e o `delete()` de
        conjunto, não apaga um arquivo que outro registro ainda aponta, e regista
        a falha em vez de engoli-la. Um sinal próprio aqui seria esse trabalho de
        novo, pior."""
        self.delete()


class DocumentInProgress(models.Model):
    """ESTÁ SENDO FEITO — a pessoa disse que vai entregar, e até quando.

    A coluna do documento e a do visto, na lista de passageiros, respondem uma
    pergunta binária: a pessoa está com o papel certo? Quando a resposta é não,
    o selo fica vermelho — e ficava vermelho igual nos dois casos que pedem
    ações opostas:

      · *ninguém falou com ela ainda* — é preciso ligar e cobrar;
      · *já falamos, ela está no Poli Federal e prometeu para o dia 20* — é
        preciso ESPERAR, e cobrar no dia 21.

    Quem olhava a lista não tinha como separar os dois, então ou cobrava de
    novo quem já tinha prometido, ou deixava passar quem prometeu e sumiu. Esta
    marca é a diferença: alguém registra o que a pessoa disse, e a coluna passa
    a mostrar três estados em vez de dois — falta (✕ vermelho), está sendo
    feito (↻ azul) e prometeu e furou (⏰ vermelho).

    DA PESSOA, E NÃO DA VIAGEM (escolha do Fred, 06/10/2026). Refazer o
    passaporte é um fato dela: quem está em três listas está refazendo UM
    passaporte, com UM prazo. Marcar nas três seria três vezes o mesmo trabalho
    e três prazos para desencontrar — e o aviso de atraso sai para os
    responsáveis de CADA lista em que ela estiver, que é o que se queria.

    MORRE SOZINHA. Chegando um documento daquele tipo (a pessoa mandou pelo
    link, ou alguém cadastrou), a marca se fecha: ver `_baixa_automatica` no
    fim deste arquivo. Ela não é apagada — fica com `resolved_at`, para o
    histórico poder dizer que existiu, de quando até quando.
    """
    passenger   = models.ForeignKey(Passenger, on_delete=models.CASCADE,
                                    related_name='documentos_em_andamento',
                                    verbose_name='Passageiro')
    # O MESMO vocabulário de `PassengerDocument.doc_type` (sem `choices` pelo
    # mesmo motivo: os tipos são configuráveis). É ele que diz em qual coluna a
    # marca aparece — 'visa' na do visto, o resto na do documento da viagem.
    doc_type    = models.CharField('Tipo de documento', max_length=50)
    # O PAÍS, quando ele importa. Um visto é sempre de um país (ver
    # `trips/documentos.py`), e quem está tirando o dos Estados Unidos não está
    # resolvendo a viagem que pede o do Japão. Vazio = vale para qualquer país.
    country     = models.CharField('País do documento', max_length=120, blank=True)
    deadline    = models.DateField('Prazo prometido')
    notes       = models.TextField('Observações', blank=True)
    created_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+', verbose_name='Marcado por')
    created_at  = models.DateTimeField('Marcado em', auto_now_add=True)
    # ── O fim da marca ───────────────────────────────────────────────────────
    resolved_at = models.DateTimeField('Resolvido em', null=True, blank=True)
    # Nulo quando a marca caiu SOZINHA (chegou o documento) — é assim que o
    # histórico distingue "o documento chegou" de "alguém desmarcou na mão".
    resolved_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+', verbose_name='Baixado por')
    resolved_document = models.ForeignKey(PassengerDocument, null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name='+',
                                          verbose_name='Documento que resolveu')

    class Meta:
        ordering            = ['deadline', 'created_at']
        verbose_name        = 'Documento em andamento'
        verbose_name_plural = 'Documentos em andamento'
        constraints = [
            # UMA ABERTA POR VEZ. Duas marcas do mesmo documento para a mesma
            # pessoa seriam dois prazos para o mesmo fato, e a coluna teria de
            # escolher um. As resolvidas não entram na conta: o histórico pode
            # ter quantas forem (quem já refez o passaporte duas vezes).
            models.UniqueConstraint(
                fields=['passenger', 'doc_type', 'country'],
                condition=models.Q(resolved_at__isnull=True),
                name='um_documento_em_andamento_por_vez',
            ),
        ]

    def __str__(self):
        return f'{self.passenger} — {self.doc_type} até {self.deadline}'

    @property
    def aberto(self):
        return self.resolved_at is None

    def dias_de_atraso(self, hoje=None):
        """Quantos dias passaram do prazo (0 = em dia ou ainda no prazo).

        O dia do prazo NÃO está atrasado: quem prometeu "até dia 20" tem o dia
        20 inteiro. O atraso começa no 21.
        """
        from datetime import date
        if not self.aberto or not self.deadline:
            return 0
        hoje = hoje or date.today()
        return max(0, (hoje - self.deadline).days)

    def atrasado(self, hoje=None):
        return self.dias_de_atraso(hoje) > 0
