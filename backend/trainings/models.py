import uuid

from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada

from core.storages import public_media_storage


def secure_training_cover_path(instance, filename):
    """Nome de arquivo seguro (uuid) — descarta o nome enviado pelo cliente,
    mesmo padrão de itineraries/models.py (evita path traversal e colisão)."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"trainings/cover/{uuid.uuid4().hex}.{ext}" if ext else f"trainings/cover/{uuid.uuid4().hex}"


def secure_training_video_path(instance, filename):
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"trainings/video/{uuid.uuid4().hex}.{ext}" if ext else f"trainings/video/{uuid.uuid4().hex}"


class Training(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('title', 'category', 'speaker',)

    """Treinamento/palestra exibido na página pública `/treinamentos-uneworld`
    do site (item #44 do checklist 19/08). O vídeo pode ser um ARQUIVO
    hospedado (`video_file`) ou um LINK não listado do YouTube/Vimeo
    (`video_url`) — o site trata os dois sem saber a diferença; cadastro
    preenche só um dos dois."""
    title    = models.CharField('Título', max_length=200)
    category = models.CharField('Categoria', max_length=100, blank=True, default='')
    speaker  = models.CharField('Palestrante', max_length=150, blank=True, default='')
    date     = models.DateField('Data', null=True, blank=True)

    cover_image = models.ImageField(
        'Imagem de capa', upload_to=secure_training_cover_path,
        storage=public_media_storage, null=True, blank=True,
    )
    video_file = models.FileField(
        'Vídeo (arquivo)', upload_to=secure_training_video_path,
        storage=public_media_storage, null=True, blank=True,
    )
    video_url = models.URLField('Vídeo (link do YouTube/Vimeo)', max_length=500, blank=True, default='')

    # Visibilidade pública, igual ao padrão dos roteiros: cadastrar não é
    # publicar — o site só mostra o que estiver marcado aqui.
    is_published = models.BooleanField('Publicado no site', default=False, db_index=True)
    order = models.PositiveIntegerField('Ordem', default=0)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='trainings_created',
    )
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    # Soft-delete (mesmo mixin do resto do sistema — ver core/soft_delete.py).
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Treinamento'
        verbose_name_plural = 'Treinamentos'
        ordering = ['order', '-date', '-created_at']

    def __str__(self):
        return self.title
