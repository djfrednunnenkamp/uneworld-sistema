import uuid

from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada

from core.storages import public_media_storage


def secure_contact_photo_path(instance, filename):
    """Nome de arquivo seguro (uuid) — mesmo padrão de itineraries/trainings."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"contacts/photo/{uuid.uuid4().hex}.{ext}" if ext else f"contacts/photo/{uuid.uuid4().hex}"


class ContactDepartment(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name',)

    """Departamento da página pública `/contato` do site — agrupa as pessoas
    de contato (ex.: "TIME DE FIT", "TIME DE COMERCIAL", "GESTORES")."""
    name = models.CharField('Nome', max_length=150)
    order = models.PositiveIntegerField('Ordem', default=0)
    is_active = models.BooleanField('Ativo', default=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Departamento de contato'
        verbose_name_plural = 'Departamentos de contato'
        ordering = ['order', 'name']

    def __str__(self):
        return self.name


class ContactPerson(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name', 'role', 'email',)

    """Uma pessoa de contato, dentro de um departamento.

    ===== A PESSOA É O USUÁRIO (05/09/2026) =====
    O Frederico pediu que esta tela pare de ser um cadastro paralelo: a foto e o
    cargo têm que sair do cadastro de **Usuários**, e o togglezinho "No site"
    (`UserPermissions.show_on_site`) tem que ser respeitado. Era o que estava
    errado na prática — as 20 pessoas daqui vinham com `photo` e `role` VAZIOS,
    então a `/contato` do site mostrava iniciais em vez de rosto.

    O que NÃO dá para tirar do usuário é o **time** (TIME DE FIT, TIME DE
    COMERCIAL, GESTORES…): ele não existe no cadastro de Usuários e não sai do
    cargo — "VENDAS- NACIONAL E INTERNACIONAL" não diz "TIME DE FIT". Por isso o
    departamento continua morando aqui, e o que este modelo guarda passa a ser
    só a COMPOSIÇÃO do time: quem está nele, em que ordem, com que região.

    `role` fica como reserva para quem não tem usuário vinculado (é o caso do
    Artur Fernando). Quando há vínculo, quem manda é o cargo do usuário — ver
    `ContactPersonSerializer`."""
    department = models.ForeignKey(ContactDepartment, on_delete=models.CASCADE, related_name='people', verbose_name='Departamento')
    # SET_NULL e não CASCADE: desligar o usuário não deve apagar a composição do
    # time — a pessoa continua na lista, só sem foto/cargo, e alguém decide o que
    # fazer com ela.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='contact_entries', verbose_name='Usuário',
    )
    name  = models.CharField('Nome', max_length=150)
    role  = models.CharField('Cargo ou região', max_length=200, blank=True, default='')
    # ===== A REGIÃO GANHOU CAMPO PRÓPRIO =====
    # Ela morava dentro de `role` ("RS e SC", "PR e MT", "SP 1 (Sul,Oeste,Leste)
    # GRU e Vale do Paraíba"), e é dali que o site monta o filtro por estado
    # (`getStates` em components/ContatosApp.tsx procura siglas de UF no texto).
    # Com `role` passando a vir do cargo do usuário, esse texto perderia a casa e
    # o filtro por UF morreria — território não é cargo, são duas informações.
    region = models.CharField('Região de atuação', max_length=200, blank=True, default='')
    email = models.EmailField('E-mail', blank=True, default='')
    phone = models.CharField('Telefone', max_length=30, blank=True, default='')
    # Vazio = o site usa o telefone (sem pontuação) como número do WhatsApp.
    whatsapp_number = models.CharField('WhatsApp (se diferente do telefone)', max_length=30, blank=True, default='')
    photo = models.ImageField('Foto', upload_to=secure_contact_photo_path, storage=public_media_storage, null=True, blank=True)
    order = models.PositiveIntegerField('Ordem', default=0)
    is_active = models.BooleanField('Ativo', default=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Pessoa de contato'
        verbose_name_plural = 'Pessoas de contato'
        ordering = ['order', 'name']

    def __str__(self):
        return f'{self.name} ({self.department.name})' if self.department_id else self.name
