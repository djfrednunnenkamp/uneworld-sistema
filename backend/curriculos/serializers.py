import zipfile

from rest_framework import serializers

from .models import EXTENSOES, Curriculo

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
    b'PK\x03\x04': 'DOCX',                          # conferido por dentro abaixo
    b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1': 'DOC',     # .doc antigo (OLE2)
}


def _e_docx(arquivo):
    """O zip é mesmo um documento do Word?

    `PK\\x03\\x04` é o começo de QUALQUER zip — .jar, .apk, um zip de
    executáveis. Parar na assinatura aceitaria todos como "DOCX". O que faz de
    um zip um .docx é ter `word/document.xml` dentro.

    `namelist()` lê só o diretório central (o índice no fim do zip) e não
    descompacta nada, então um zip-bomba não explode aqui; e o arquivo já
    passou pelo teto de 5 MB antes de chegar nesta função."""
    try:
        arquivo.seek(0)
        with zipfile.ZipFile(arquivo) as z:
            return 'word/document.xml' in z.namelist()
    except Exception:
        # Zip corrompido, truncado ou que só finge ser zip.
        return False
    finally:
        try:
            arquivo.seek(0)
        except Exception:
            pass


def tipo_do_arquivo(arquivo):
    """O tipo real, pelo conteúdo do arquivo. `None` = não é nenhum dos aceitos."""
    try:
        arquivo.seek(0)
        cabeca = arquivo.read(8)
        arquivo.seek(0)
    except Exception:
        return None
    for assinatura, nome in ASSINATURAS.items():
        if cabeca.startswith(assinatura):
            if nome == 'DOCX' and not _e_docx(arquivo):
                return None
            return nome
    return None


class CurriculoSerializer(serializers.ModelSerializer):
    """Leitura e triagem do currículo DENTRO da intranet. Campos listados
    explicitamente (regra do projeto)."""
    responsavel_nome = serializers.SerializerMethodField()
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    areas_lista = serializers.SerializerMethodField()
    tem_arquivo = serializers.SerializerMethodField()
    # COMO O ARQUIVO SE CHAMA — calculado, não guardado: é o mesmo nome que o
    # botão Baixar devolve (`core/nomesDeDownload.py`). A tela mostra este nome
    # na coluna "Currículo" e tira dele a extensão para escolher o visualizador.
    arquivo_nome = serializers.SerializerMethodField()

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
            'arquivo_bytes', 'ip', 'user_agent',
            'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]

    def get_responsavel_nome(self, obj):
        u = obj.responsavel
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    def validate_responsavel(self, usuario):
        # Só equipe interna tria currículo (ver users_api/equipe.py).
        from users_api.equipe import validar_responsavel
        return validar_responsavel(self, usuario)

    def get_areas_lista(self, obj):
        return obj.areas_lista()

    def get_tem_arquivo(self, obj):
        return bool(obj.arquivo)

    def get_arquivo_nome(self, obj):
        if not obj.arquivo:
            return ''
        from core.nomesDeDownload import nome_de_curriculo
        return nome_de_curriculo(obj)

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
        tipo = tipo_do_arquivo(arquivo)
        if tipo is None:
            raise serializers.ValidationError('Envie o currículo em PDF, DOC ou DOCX.')
        # Guardado para o `create`: é daqui, e não do nome enviado, que sai a
        # extensão do arquivo no disco.
        self._tipo_do_arquivo = tipo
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
            # O nome que o candidato deu ao arquivo não é guardado; o que vai
            # para o disco é o uuid de `secure_curriculo_path`, e o nome do
            # download nasce dos dados dele.
            curriculo.arquivo_bytes = arquivo.size
            # A extensão no disco é a do tipo CONFERIDO pelos bytes. Vinda do
            # nome, um PDF chamado "cv.html" iria parar no disco como .html —
            # e qualquer coisa que um dia servir ou abrir o arquivo pela
            # extensão confiaria numa escolha de quem enviou.
            tipo = getattr(self, '_tipo_do_arquivo', None) or tipo_do_arquivo(arquivo)
            arquivo.name = f'curriculo.{EXTENSOES[tipo]}'
            curriculo.arquivo = arquivo
        curriculo.save()
        return curriculo
