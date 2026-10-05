import os
import uuid
from django.db import models
from django.contrib.auth.models import User


def drive_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"drive/{instance.owner_id}/{uuid.uuid4().hex}{ext}"


def drive_thumb_path(instance, filename):
    return f"drive/thumbs/{instance.owner_id}/{uuid.uuid4().hex}.png"


def drive_version_path(instance, filename):
    node = instance.node
    ext = os.path.splitext(node.file.name)[1].lower() if (node and node.file) else '.dat'
    owner = node.owner_id if node else 0
    return f"drive/versions/{owner}/{uuid.uuid4().hex}{ext}"


def drive_changes_path(instance, filename):
    owner = instance.node.owner_id if instance.node else 0
    return f"drive/changes/{owner}/{uuid.uuid4().hex}.zip"


class DriveNode(models.Model):
    """Um item do "Drive" do usuário: uma PASTA ou um ARQUIVO. Cada nó pertence a
    um dono e pode estar dentro de uma pasta (parent). PRIVADO por padrão — só o
    dono vê — mas pode ser compartilhado com outros usuários (shared_with) e, se
    DRIVE_SUPERUSER_ACCESS estiver ligado, o superusuário vê tudo."""
    KIND_CHOICES = [('folder', 'Pasta'), ('file', 'Arquivo')]
    # Onde o item mora. 'pessoal' é o Drive de quem criou (privado, o padrão de
    # sempre). 'empresa' é o espaço COMUM: quem tem documentos_empresa_view
    # enxerga tudo o que está lá, independentemente de quem subiu. O dono
    # continua registrado — é ele que responde pelo arquivo e é o único que
    # compartilha ou gera link — mas deixa de ser quem decide quem vê.
    SCOPE_CHOICES = [('pessoal', 'Pessoal'), ('empresa', 'Da empresa')]
    scope  = models.CharField('Espaço', max_length=8, choices=SCOPE_CHOICES,
                              default='pessoal', db_index=True)

    owner  = models.ForeignKey(User, on_delete=models.CASCADE, related_name='drive_nodes')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='children')
    kind   = models.CharField(max_length=10, choices=KIND_CHOICES)
    name   = models.CharField(max_length=255)

    file          = models.FileField(upload_to=drive_upload_path, null=True, blank=True)
    # NÃO HÁ CÓPIA DO NOME ORIGINAL. `name` é o título que a pessoa vê e
    # renomeia — ele é o serviço aqui, e é dele que o download sai
    # (`core/nomesDeDownload.py::nome_de_arquivo_do_drive`). A cópia
    # (`original_name`) era o nome do arquivo no dia do envio: ficava velha no
    # primeiro "renomear" e era justamente ela que o download usava, então
    # renomear não mudava o arquivo baixado.
    file_size     = models.PositiveBigIntegerField(default=0)
    mime_type     = models.CharField(max_length=150, blank=True)
    # Miniatura (snapshot da 1ª página) gerada sob demanda pelo OnlyOffice.
    # Invalidada (apagada) sempre que o conteúdo muda.
    thumb         = models.FileField(upload_to=drive_thumb_path, null=True, blank=True)

    shared_with = models.ManyToManyField(User, blank=True, related_name='drive_shared_with_me')
    # Nível de acesso por usuário compartilhado: {"<user_id>": "view"|"comment"|"edit"}.
    # Ausente/desconhecido = "view". Herdado pelas pastas-filhas (ver share_level_for).
    share_levels = models.JSONField('Níveis de compartilhamento', default=dict, blank=True)

    # Muda a cada salvamento vindo do OnlyOffice → invalida o cache do editor.
    edit_key = models.CharField(max_length=40, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Lixeira: excluir manda o nó (e a subárvore) para os "Excluídos". Fica 30 dias
    # e é apagado de vez pelo expurgo automático. Não some do banco nem dos arquivos
    # até o expurgo — dá pra restaurar nesse meio-tempo.
    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    class Meta:
        # Pastas antes de arquivos ('folder' > 'file' → -kind), depois por nome.
        ordering = ['-kind', 'name']

    def __str__(self):
        return f'{self.get_kind_display()}: {self.name}'

    @property
    def is_image(self):
        return (self.mime_type or '').startswith('image/')

    def can_access(self, user):
        """O usuário pode ver/abrir este nó? Dono, ou compartilhado com ele (direto
        ou por uma pasta-mãe compartilhada), ou superusuário com acesso liberado.

        No espaço DA EMPRESA a regra é outra: quem tem documentos_empresa_view vê
        tudo o que está lá, sem precisar de compartilhamento — é esse o sentido
        do espaço comum."""
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        if self.owner_id == user.id:
            return True
        if self.scope == 'empresa':
            from users_api.permissions import has_any_perm
            if has_any_perm(user, 'documentos_empresa_view'):
                return True
        # Painel de Usuários › Arquivos: quem tem users_files_view abre o Drive
        # de qualquer pessoa (e por isso baixa/pré-visualiza os arquivos dela).
        # É a mesma régua de `drive/arquivos_de_usuario.py`, aplicada aqui para
        # que download/preview/miniatura sigam pelo caminho normal do Drive.
        from users_api.permissions import has_any_perm as _tem_perm
        if _tem_perm(user, 'users_files_view'):
            return True
        from django.conf import settings
        if getattr(user, 'is_superuser', False) and getattr(settings, 'DRIVE_SUPERUSER_ACCESS', False):
            return True
        node = self
        seen = 0
        while node is not None and seen < 100:
            if node.shared_with.filter(pk=user.id).exists():
                return True
            node = node.parent
            seen += 1
        return False

    def can_edit(self, user):
        """O usuário pode MEXER neste nó (renomear, mover, editar, excluir)?

        Ver e mexer são coisas diferentes no espaço da empresa: todo mundo com
        acesso enxerga tudo, mas mexer no arquivo que OUTRA pessoa subiu exige
        documentos_empresa_edit_any. Sem essa separação, qualquer um poderia
        apagar o documento de qualquer um."""
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        if self.owner_id == user.id:
            return True
        from users_api.permissions import has_any_perm
        if self.scope == 'empresa':
            return has_any_perm(user, 'documentos_empresa_edit_any')
        from django.conf import settings
        if getattr(user, 'is_superuser', False) and getattr(settings, 'DRIVE_SUPERUSER_ACCESS', False):
            return True
        # Fora do espaço da empresa, mexer é para quem recebeu o nível 'edit'.
        return self.share_level_for(user) == 'edit'

    def share_level_for(self, user):
        """Nível de acesso deste nó via compartilhamento: 'edit' | 'comment' | 'view'.
        Dono → 'edit'. Sobe pelos pais até achar um nó compartilhado com o usuário
        (herança de pasta); o nível vem do share_levels do nó onde foi concedido."""
        if not user or not getattr(user, 'is_authenticated', False):
            return 'view'
        if self.owner_id == user.id:
            return 'edit'
        node = self
        seen = 0
        while node is not None and seen < 100:
            if node.shared_with.filter(pk=user.id).exists():
                lvl = (node.share_levels or {}).get(str(user.id))
                return lvl if lvl in ('view', 'comment', 'edit') else 'view'
            node = node.parent
            seen += 1
        return 'view'


class DriveNodeVersion(models.Model):
    """Snapshot de uma versão de um arquivo do Drive (histórico estilo Google Docs).
    Guardado a cada salvamento vindo do editor (e na criação/upload), com quem
    editou e quando. Permite restaurar o arquivo para aquele ponto."""
    node       = models.ForeignKey(DriveNode, on_delete=models.CASCADE, related_name='versions')
    file       = models.FileField(upload_to=drive_version_path)
    file_size  = models.PositiveBigIntegerField(default=0)
    edited_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='drive_versions')
    edited_by_name = models.CharField(max_length=255, blank=True)   # nome no momento (caso o usuário suma)
    note       = models.CharField(max_length=255, blank=True)       # ex.: "Criado", "Restaurado da versão de …"
    # Suporte ao histórico NATIVO do OnlyOffice (realce das mudanças no documento):
    doc_key        = models.CharField(max_length=40, blank=True)    # chave única/estável desta versão p/ o DS
    server_version = models.CharField(max_length=40, blank=True)    # serverVersion informado pelo OnlyOffice
    changes_file   = models.FileField(upload_to=drive_changes_path, null=True, blank=True)  # zip de mudanças (changesurl)
    changes_json   = models.JSONField(default=list, blank=True)     # metadados das mudanças (autor/data)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'v{self.id} de {self.node_id}'


def novo_token_publico():
    """Token do link público: 43 caracteres de 32 bytes aleatórios.

    O token É a autorização — quem tem a URL abre o arquivo, sem login. Por isso
    vem de `secrets` (imprevisível, sem relação com o id do arquivo nem com a
    hora) e é longo o bastante para não ser descoberto por tentativa."""
    import secrets
    return secrets.token_urlsafe(32)


class DrivePublicLink(models.Model):
    """Um endereço que abre UM arquivo do Drive sem pedir login.

    É a saída para mandar um documento ou uma foto para fora do sistema — um
    fornecedor, um passageiro, um WhatsApp. Diferente do compartilhamento
    interno (`shared_with`), aqui não há usuário do outro lado: quem tiver o
    endereço abre. Por isso o link nasce só por decisão do DONO do arquivo, é
    registrado na auditoria e pode ser desligado a qualquer momento.

    Desligar não apaga a linha: `revoked_at` marcado deixa o histórico de que
    aquele endereço existiu, quem criou e quantas vezes foi aberto. Criar um
    link novo depois de desligar gera um token DIFERENTE — o endereço antigo
    não volta a funcionar.
    """
    node       = models.ForeignKey(DriveNode, on_delete=models.CASCADE, related_name='public_links',
                                   verbose_name='Arquivo')
    token      = models.CharField('Token', max_length=64, unique=True, db_index=True,
                                  default=novo_token_publico)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='drive_public_links', verbose_name='Criado por')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    revoked_at = models.DateTimeField('Desligado em', null=True, blank=True)
    # Prazo OPCIONAL. Nulo = vale para sempre, e é o padrão: um link que morre
    # sozinho sem ninguém ter pedido é pior do que um que fica — quem mandou o
    # endereço para um cliente descobre que ele parou de funcionar pelo cliente.
    # Quando preenchido, passada a data o link responde igual a um desligado.
    expires_at = models.DateTimeField('Expira em', null=True, blank=True)
    # Quantas vezes o endereço foi aberto, e quando foi a última. É o que permite
    # ao dono perceber que um link vazou mais do que devia.
    opens          = models.PositiveIntegerField('Aberturas', default=0)
    last_opened_at = models.DateTimeField('Última abertura', null=True, blank=True)
    # SENHA OPCIONAL — guardada como HASH, nunca em claro.
    #
    # O link sozinho é "quem tem o endereço, abre", e isso basta para uma foto
    # que já ia por WhatsApp. Não basta para a pasta da viagem, que leva o
    # passaporte de quarenta pessoas: um endereço encaminhado por engano abre
    # tudo. Com senha, o endereço deixa de ser suficiente.
    #
    # É HASH pelo motivo de sempre: um vazamento do banco não pode entregar a
    # senha. É o `senha_hash` que CONFERE quem digita, e ele não mudou.
    senha_hash = models.CharField('Senha (hash)', max_length=256, blank=True,
                                  default='', db_default='')
    # ...E UMA CÓPIA QUE DÁ PARA LER DE VOLTA, cifrada (ver `core/segredo.py`).
    #
    # Aqui a casa abriu uma exceção, pedida pelo Fred (28/09/2026): *"se eu já
    # gerei a senha do link, ela tem que aparecer, para não precisar ficar
    # regenerando o link toda hora que eu esqueci a senha"*. A senha do link não
    # é credencial de ninguém — é uma palavra combinada entre a operadora e o
    # guia, gerada pelo sistema, que viaja por um caminho diferente do endereço.
    # Quem a definiu precisa repeti-la ao telefone três dias depois; não poder
    # lê-la fazia TROCAR a senha (e avisar o guia de novo) a cada esquecimento.
    #
    # Cifrada com chave derivada da SECRET_KEY: o banco sozinho não entrega. E
    # ela é só para MOSTRAR a quem já pode mandar o link — a porta continua
    # conferindo pelo hash.
    senha_guardada = models.TextField('Senha (cifrada, para mostrar ao dono)',
                                      blank=True, default='', db_default='')

    # QUEM É VOCÊ? — o material do guia pede o CPF e a data de nascimento.
    #
    # Preenchido, este link é o de uma lista de viagem e só abre para quem se
    # identificar como GUIA dela (ver `drive/identificacao.py`). É o material
    # mais pesado que sai do sistema — passaporte e aéreo de quarenta pessoas
    # — e a senha, sozinha, viaja na mesma conversa em que o link viaja.
    #
    # Guarda-se a LISTA, e não uma cópia dos CPFs: a conferência é contra o
    # cadastro vivo, então trocar o guia da viagem troca quem abre. Uma cópia
    # congelada deixaria o guia novo do lado de fora.
    #
    # `SET_NULL`: se a lista for apagada, o link não some junto — ele perde a
    # porta e vira um link comum, que o dono revoga quando quiser.
    lista_do_guia = models.ForeignKey('trips.PassengerList', null=True, blank=True,
                                      on_delete=models.SET_NULL, related_name='+',
                                      verbose_name='Só os guias desta lista abrem')

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Link público de documento'
        verbose_name_plural = 'Links públicos de documentos'

    def __str__(self):
        return f'link de {self.node_id}'

    @property
    def exige_senha(self):
        return bool(self.senha_hash)

    @property
    def exige_identificacao(self):
        """Este link pede CPF e data de nascimento do guia?"""
        return self.lista_do_guia_id is not None

    # Os dois campos da senha andam SEMPRE juntos — quem salva um salva o
    # outro, senão o que se mostra na tela deixa de ser o que a porta confere.
    CAMPOS_DA_SENHA = ['senha_hash', 'senha_guardada']

    def definir_senha(self, texto):
        """Guarda a senha (ou tira a proteção, com vazio/None)."""
        from django.contrib.auth.hashers import make_password
        from core.segredo import guardar_segredo
        texto = (texto or '').strip()
        self.senha_hash = make_password(texto) if texto else ''
        self.senha_guardada = guardar_segredo(texto)

    @property
    def senha_visivel(self):
        """A senha em texto, para mostrar a quem PODE mandar o link.

        Vazio quando não há senha — e também quando a cópia cifrada não abre
        (link de antes desta cópia existir, ou SECRET_KEY trocada). Aí a tela
        diz que há senha e que ela não pode mais ser lida, em vez de mentir
        dizendo que não há.
        """
        from core.segredo import ler_segredo
        return ler_segredo(self.senha_guardada)

    def confere_senha(self, texto):
        """A senha digitada abre este link?

        Sem senha cadastrada, qualquer chamada aqui é NÃO: quem não exige senha
        não valida senha nenhuma — e responder "sim" abriria uma porta onde não
        havia porta."""
        from django.contrib.auth.hashers import check_password
        return bool(self.senha_hash) and check_password((texto or '').strip(), self.senha_hash)

    @property
    def expirado(self):
        """Passou do prazo? Sem prazo (o padrão), nunca."""
        from django.utils import timezone
        return self.expires_at is not None and self.expires_at <= timezone.now()

    @property
    def ativo(self):
        """Um link vale enquanto não foi desligado, não passou do prazo (quando
        há um) e o arquivo continua lá.

        Mandar o arquivo para a lixeira derruba o link junto, de propósito: quem
        exclui um documento espera que ele pare de ser acessível, e não que siga
        aberto para o mundo por mais 30 dias até o expurgo."""
        return self.revoked_at is None and not self.expirado and not self.node.is_deleted
