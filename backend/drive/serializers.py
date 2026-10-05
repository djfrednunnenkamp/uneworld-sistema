from rest_framework import serializers
from django.contrib.auth.models import User
from .models import DriveNode


def _user_label(u):
    name = f'{u.first_name} {u.last_name}'.strip()
    return name or u.username or u.email or f'#{u.id}'


class DriveUserMiniSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'name', 'email', 'avatar_url']

    def get_name(self, obj):
        return _user_label(obj)

    def get_avatar_url(self, obj):
        perms = getattr(obj, 'permissions', None)
        return perms.avatar.url if (perms and perms.avatar) else None


class DriveNodeSerializer(serializers.ModelSerializer):
    is_image      = serializers.BooleanField(read_only=True)
    download_url  = serializers.SerializerMethodField()
    preview_url   = serializers.SerializerMethodField()
    thumb_url     = serializers.SerializerMethodField()
    ext           = serializers.SerializerMethodField()
    editable      = serializers.SerializerMethodField()
    doc_kind      = serializers.SerializerMethodField()
    shared_with_data = DriveUserMiniSerializer(source='shared_with', many=True, read_only=True)
    owner_name    = serializers.SerializerMethodField()
    is_owner      = serializers.SerializerMethodField()
    public_url    = serializers.SerializerMethodField()
    can_edit      = serializers.SerializerMethodField()
    public_expires_at = serializers.SerializerMethodField()
    # Como o arquivo se chama ao ser baixado: o título que a pessoa vê, com a
    # extensão garantida (`core/nomesDeDownload.py`). Era `original_name` — o
    # nome do dia do envio, que renomear deixava velho.
    download_name = serializers.SerializerMethodField()

    class Meta:
        model  = DriveNode
        fields = ['id', 'kind', 'name', 'parent', 'download_name', 'file_size',
                  'mime_type', 'is_image', 'ext', 'editable', 'doc_kind',
                  'download_url', 'preview_url', 'thumb_url',
                  'shared_with', 'shared_with_data', 'share_levels', 'owner', 'owner_name',
                  'is_owner', 'public_url', 'public_expires_at', 'scope', 'can_edit', 'created_at', 'updated_at', 'deleted_at']
        read_only_fields = ['owner', 'scope', 'file_size', 'mime_type',
                            'created_at', 'updated_at', 'deleted_at', 'share_levels']
        extra_kwargs = {'file': {'write_only': True}, 'shared_with': {'required': False}}

    def get_can_edit(self, obj):
        """A tela precisa saber, POR ITEM, se dá para renomear/mover/excluir: nos
        Documentos da empresa todo mundo vê tudo, mas mexer no que outra pessoa
        subiu depende de documentos_empresa_edit_any. Sem isto, o menu ofereceria
        ações que o servidor recusa."""
        req = self.context.get('request')
        return bool(req and obj.can_edit(req.user))

    def get_public_expires_at(self, obj):
        """Quando o link ativo expira, ou None quando vale para sempre (o padrão)."""
        if obj.kind != 'file':
            return None
        link = next((l for l in obj.public_links.all() if l.ativo), None)
        return link.expires_at if link else None

    def get_public_url(self, obj):
        """O endereço público ATIVO deste arquivo, ou None. É o que faz o menu
        oferecer "Copiar link" em vez de "Criar link" — e mostrar que o arquivo
        está aberto para fora."""
        if obj.kind != 'file':
            return None
        link = next((l for l in obj.public_links.all() if l.ativo), None)
        if not link:
            return None
        # O MESMO endereço que a action devolve — a página do front, não o
        # arquivo cru. Duplicar a montagem aqui já fez a tela mostrar um link
        # diferente do que o botão "Criar" tinha acabado de devolver.
        from .views import _url_publica
        req = self.context.get('request')
        return _url_publica(req, link) if req else f'/p/{link.token}'

    def get_download_name(self, obj):
        if obj.kind != 'file':
            return None
        from core.nomesDeDownload import nome_de_arquivo_do_drive
        return nome_de_arquivo_do_drive(obj)

    def get_download_url(self, obj):
        return f'/api/drive/{obj.id}/download/' if obj.kind == 'file' else None

    def get_preview_url(self, obj):
        return f'/api/drive/{obj.id}/preview/' if obj.kind == 'file' else None

    def get_thumb_url(self, obj):
        """Miniatura do conteúdo p/ Word/Excel/PPT/PDF. ?v muda com o conteúdo
        (edit_key) p/ o navegador buscar de novo após uma edição."""
        from itineraries import onlyoffice
        if obj.kind == 'file' and onlyoffice.doc_kind(obj.name or '') in ('word', 'excel', 'powerpoint', 'pdf'):
            return f'/api/drive/{obj.id}/thumb/?v={obj.edit_key or "0"}'
        return None

    def get_ext(self, obj):
        import os
        nome_no_disco = getattr(obj.file, 'name', '') or ''
        return (os.path.splitext(obj.name or nome_no_disco or '')[1] or '').lower().lstrip('.')

    def get_editable(self, obj):
        """True se dá para abrir no editor OnlyOffice (Word/Excel/PPT/PDF/txt…)."""
        from itineraries import onlyoffice
        return bool(obj.kind == 'file' and onlyoffice.office_document_type(obj.name or ''))

    def get_doc_kind(self, obj):
        """Categoria p/ ícone: word|excel|powerpoint|pdf|other (ou None se pasta)."""
        from itineraries import onlyoffice
        return onlyoffice.doc_kind(obj.name or '') if obj.kind == 'file' else None

    def get_owner_name(self, obj):
        return _user_label(obj.owner) if obj.owner_id else ''

    def get_is_owner(self, obj):
        req = self.context.get('request')
        return bool(req and obj.owner_id == req.user.id)
