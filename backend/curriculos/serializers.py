from rest_framework import serializers

from .models import Curriculo

# Teto do arquivo. Currículo é uma ou duas páginas; 5 MB já cobre PDF com foto
# e sobra. O limite existe menos contra o candidato distraído e mais porque
# esta é uma porta ABERTA: sem teto, um upload de 2 GB é um jeito barato de
# encher o disco do servidor.
TAMANHO_MAXIMO = 5 * 1024 * 1024

# Tipo conferido pelos BYTES, nunca pela extensão nem pelo `content_type` que o
# navegador declara — os dois são escolhidos por quem envia. É a mesma regra
# que o Drive aplica na leitura (drive/views.py) e pelo mesmo motivo: um
# arquivo com bytes de HTML servido na origem da API é XSS armazenado.
ASSINATURAS = {
    b'%PDF-': 'PDF',
    b'PK\x03\x04': 'DOCX',                          # docx/odt são zip
    b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1': 'DOC',     # .doc antigo (OLE2)
}


def tipo_do_arquivo(arquivo):
    """O tipo real, pelo começo do arquivo. `None` = não é nenhum dos aceitos."""
    try:
        arquivo.seek(0)
        cabeca = arquivo.read(8)
        arquivo.seek(0)
    except Exception:
        return None
    for assinatura, nome in ASSINATURAS.items():
        if cabeca.startswith(assinatura):
            return nome
    return None


class CurriculoSerializer(serializers.ModelSerializer):
    """Leitura e triagem do currículo DENTRO da intranet. Campos listados
    explicitamente (regra do projeto)."""
    responsavel_nome = serializers.SerializerMethodField()
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    areas_lista = serializers.SerializerMethodField()
    tem_arquivo = serializers.SerializerMethodField()

    class Meta:
        model = Curriculo
        fields = [
            'id', 'nome', 'email', 'telefone', 'cidade',
            'areas', 'areas_lista', 'mensagem',
            'arquivo_nome', 'arquivo_bytes', 'tem_arquivo',
            'status', 'status_label', 'responsavel', 'responsavel_nome', 'observacoes',
            'ip', 'user_agent',
            'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]
        # Como nos leads: o que o candidato mandou é histórico. Quem tria muda
        # situação, assume e anota — não reescreve a candidatura.
        read_only_fields = [
            'nome', 'email', 'telefone', 'cidade', 'areas', 'mensagem',
            'arquivo_nome', 'arquivo_bytes', 'ip', 'user_agent',
            'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]

    def get_responsavel_nome(self, obj):
        u = obj.responsavel
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    def get_areas_lista(self, obj):
        return obj.areas_lista()

    def get_tem_arquivo(self, obj):
        return bool(obj.arquivo)

    # `arquivo` NÃO está em `fields`: a URL crua do FileField apontaria para o
    # storage e daria um caminho de leitura fora da view autenticada. Quem
    # quiser o arquivo pede em /api/curriculos/<id>/arquivo/.


class CurriculoPublicoSerializer(serializers.Serializer):
    """O que o SITE pode mandar.

    Serializer simples, não ModelSerializer, pelo mesmo motivo do lead: esta é
    uma porta aberta ao mundo, e a lista de campos precisa ser fechada por
    construção — um campo novo no modelo não pode entrar aqui sozinho.
    """

    nome = serializers.CharField(max_length=200)
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True, default='')
    telefone = serializers.CharField(max_length=40, required=False, allow_blank=True, default='')
    cidade = serializers.CharField(max_length=120, required=False, allow_blank=True, default='')
    mensagem = serializers.CharField(max_length=2000, required=False, allow_blank=True, default='')
    areas = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    arquivo = serializers.FileField(required=False, allow_null=True)
    website = serializers.CharField(required=False, allow_blank=True, default='')

    def validate_nome(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O nome é obrigatório.')
        return v

    def validate_areas(self, v):
        """Só os slugs da lista fechada entram, e sem repetição. O campo chega
        como texto do navegador: sem esta peneira, `areas` viraria depósito de
        qualquer string de até 200 caracteres."""
        validas = {chave for chave, _ in Curriculo.AREAS}
        escolhidas = [a.strip().lower() for a in (v or '').split(',')]
        return ','.join(dict.fromkeys(a for a in escolhidas if a in validas))

    def validate_arquivo(self, arquivo):
        if arquivo is None:
            return arquivo
        if arquivo.size > TAMANHO_MAXIMO:
            raise serializers.ValidationError(
                f'O arquivo passa de {TAMANHO_MAXIMO // (1024 * 1024)} MB.'
            )
        if arquivo.size == 0:
            raise serializers.ValidationError('O arquivo está vazio.')
        if tipo_do_arquivo(arquivo) is None:
            raise serializers.ValidationError('Envie o currículo em PDF, DOC ou DOCX.')
        return arquivo

    def validate(self, dados):
        if not (dados.get('email') or '').strip() and not (dados.get('telefone') or '').strip():
            raise serializers.ValidationError(
                'Informe ao menos um e-mail ou um telefone para contato.'
            )
        return dados

    def create(self, dados):
        dados.pop('website', None)
        arquivo = dados.pop('arquivo', None)

        curriculo = Curriculo(
            ip=self.context.get('ip'),
            user_agent=self.context.get('user_agent', ''),
            **{k: (v or '') if isinstance(v, str) else v for k, v in dados.items()},
        )
        if arquivo is not None:
            # O nome original fica no campo de texto; o que vai para o disco é
            # o uuid de `secure_curriculo_path`.
            curriculo.arquivo_nome = (getattr(arquivo, 'name', '') or '')[:255]
            curriculo.arquivo_bytes = arquivo.size
            curriculo.arquivo = arquivo
        curriculo.save()
        return curriculo
