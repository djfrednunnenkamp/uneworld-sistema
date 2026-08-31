import uuid

from django.conf import settings
from django.db import models

from core.storages import public_media_storage


def secure_contact_photo_path(instance, filename):
    """Nome de arquivo seguro (uuid) — mesmo padrão de itineraries/trainings."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"contacts/photo/{uuid.uuid4().hex}.{ext}" if ext else f"contacts/photo/{uuid.uuid4().hex}"


class ContactDepartment(models.Model):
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


class ContactPerson(models.Model):
    """Uma pessoa de contato, dentro de um departamento.

    `role` guarda cargo OU região de atuação em texto livre (ex.: "RS e SC",
    "SP 1 (Sul,Oeste,Leste)", "Gestor de Produtos") — o site (uneworld-lp)
    já lê esse texto procurando siglas de UF pra montar o filtro por estado;
    não é um campo estruturado de propósito, é assim que a tela pronta espera."""
    department = models.ForeignKey(ContactDepartment, on_delete=models.CASCADE, related_name='people', verbose_name='Departamento')
    name  = models.CharField('Nome', max_length=150)
    role  = models.CharField('Cargo ou região', max_length=200, blank=True, default='')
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
