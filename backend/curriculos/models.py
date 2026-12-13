import uuid

from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada


# Tipo conferido pelos bytes (curriculos/serializers.py) → extensão no disco.
EXTENSOES = {'PDF': 'pdf', 'DOC': 'doc', 'DOCX': 'docx'}


def secure_curriculo_path(instance, filename):
    """Nome de arquivo seguro (uuid) — descarta o nome enviado pelo candidato,
    mesmo padrão de itineraries/models.py (evita path traversal e colisão).

    O nome original NÃO é guardado em lugar nenhum (regra de
    `core/nomesDeDownload.py`): o que a tela mostra e o que o download devolve é
    montado dos dados do candidato. Aqui o que importa é que nada vindo de fora
    vire caminho no disco — nem a extensão. Quem define o `filename` que
    chega aqui é o serializer, a partir do tipo conferido pelos bytes; e, se
    algum caminho futuro gravar o arquivo sem passar por ele, só as três
    extensões aceitas sobrevivem."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if ext not in EXTENSOES.values():
        ext = ''
    return f"curriculos/{uuid.uuid4().hex}.{ext}" if ext else f"curriculos/{uuid.uuid4().hex}"


class Curriculo(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('nome', 'email', 'telefone', 'cidade',)

    """Currículo enviado pelo "Trabalhe conosco" do site público.

    O formulário existia desde sempre e NUNCA enviou nada: o submit era um
    `setTimeout` de 1,2s que mostrava "Cadastro realizado com sucesso!" e
    jogava o arquivo fora. Quem se candidatou até aqui acha que se candidatou.

    Fica separado dos leads de propósito. Um lead é contato comercial: o time
    de vendas lê, liga, converte. Um currículo é assunto de quem contrata, tem
    campos que lead nenhum tem (o arquivo, a área pretendida) e um ciclo de
    vida diferente. Misturar os dois na mesma lista faria o comercial rolar
    por candidatos e o RH por clientes.

    ONDE O ARQUIVO MORA é a decisão que mais importa aqui. Ele NÃO usa
    `public_media_storage`, que é o storage dos roteiros e dos treinamentos e
    serve tudo com leitura pública: currículo tem nome, telefone, endereço e
    histórico de emprego de uma pessoa real, e uma URL adivinhável seria um
    vazamento de dado pessoal. Fica no storage `default` (privado) e só sai
    pela view de download, autenticada e com permissão — o mesmo caminho dos
    documentos de passageiro e dos arquivos do Drive (ver core/storages.py).
    """

    # As quatro do formulário do site. Guardadas como slugs separados por
    # vírgula, e não numa tabela à parte: são uma lista fechada que muda de ano
    # em ano, e `areas__icontains` já responde o filtro da tela.
    AREAS = [
        ('financeiro', 'Financeiro'),
        ('comercial', 'Comercial'),
        ('vendas', 'Vendas'),
        ('operacional', 'Operacional'),
    ]

    STATUS_CHOICES = [
        ('novo', 'Novo'),
        ('em_analise', 'Em análise'),
        ('aprovado', 'Aprovado'),
        ('arquivado', 'Arquivado'),
    ]

    nome     = models.CharField('Nome', max_length=200)
    email    = models.EmailField('E-mail', max_length=254, blank=True, default='')
    telefone = models.CharField('Telefone / WhatsApp', max_length=40, blank=True, default='')
    cidade   = models.CharField('Cidade / UF', max_length=120, blank=True, default='')
    areas    = models.CharField('Áreas pretendidas', max_length=200, blank=True, default='')
    mensagem = models.TextField('Mensagem', blank=True, default='')

    arquivo = models.FileField(
        'Currículo', upload_to=secure_curriculo_path, null=True, blank=True,
    )
    # O NOME QUE O CANDIDATO DEU AO ARQUIVO NÃO É GUARDADO. "cv final 2 (1).pdf"
    # não diz de quem é — e era justamente ele que descia para quem contrata. O
    # nome do download é montado dos dados (`core/nomesDeDownload.py`):
    # "Currículo - Rodrigo Alves - Financeiro.pdf".
    arquivo_bytes = models.PositiveIntegerField('Tamanho (bytes)', default=0)

    status = models.CharField('Situação', max_length=20, choices=STATUS_CHOICES,
                              default='novo', db_index=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='curriculos_avaliados', verbose_name='Responsável',
    )
    observacoes = models.TextField('Observações internas', blank=True, default='')

    ip = models.GenericIPAddressField('IP de origem', null=True, blank=True)
    user_agent = models.CharField('Navegador', max_length=300, blank=True, default='')

    created_at = models.DateTimeField('Recebido em', auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    # Soft-delete (mesmo mixin do resto do sistema — ver core/soft_delete.py).
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Currículo'
        verbose_name_plural = 'Currículos'
        ordering = ['-created_at']

    def __str__(self):
        return self.nome

    def areas_lista(self):
        return [a for a in (self.areas or '').split(',') if a]
