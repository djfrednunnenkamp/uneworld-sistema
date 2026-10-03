import os
import uuid

from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada
from core.storages import public_media_storage

from .normalize import (
    STATUS_CHOICES, CATEGORY_CHOICES, CATEGORY_LABELS,
    only_digits, normalize_airline_abbr, format_cpf, format_cnpj,
)


class Fornecedor(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name', 'company_name', 'cpf', 'cnpj', 'airline_abbr', 'supplier_network',
                       'cost_category', 'city', 'country',
                       # O que vem no CARTÃO também se procura: muita gente volta
                       # do evento lembrando do nome da pessoa, não da empresa.
                       'contact_name', 'email', 'phone', 'met_at',)

    """Cadastro de fornecedor (operadoras, receptivos, hotéis, cias aéreas,
    locadoras, etc.). Fornecedores internacionais podem não ter CPF/CNPJ.

    Soft-delete via is_deleted/deleted_at (o mixin do viewset cuida do excluir).
    Auditado automaticamente (audit/tracking.py TRACKED_MODELS['Fornecedor']).
    """
    STATUS_CHOICES = STATUS_CHOICES
    CATEGORY_CHOICES = CATEGORY_CHOICES
    PERSON_TYPE_CHOICES = [('juridica', 'Pessoa Jurídica'), ('fisica', 'Pessoa Física')]
    # O LEAD MORA NO MESMO CADASTRO (Fred, 02/10/2026: *"eu volto do evento com
    # um monte de cartão e preciso de um lugar para anotar"*). Dois cadastros
    # fariam a mesma empresa existir duas vezes — e, no dia em que o lead vira
    # fornecedor, obrigariam a redigitar tudo o que já estava escrito. Aqui
    # "virar fornecedor" é trocar uma palavra, e a busca sempre achou os dois.
    TIPO_CHOICES = [('fornecedor', 'Fornecedor'), ('lead', 'Lead')]

    # Identificação
    name          = models.CharField('Nome', max_length=200, db_index=True)
    status        = models.CharField('Status', max_length=10, choices=STATUS_CHOICES,
                                      default='ativo', db_index=True)
    category      = models.CharField('Categoria', max_length=20, choices=CATEGORY_CHOICES,
                                      blank=True, default='', db_index=True)
    # Documento unificado: o tipo escolhe CPF (física) ou CNPJ (jurídica).
    person_type   = models.CharField('Tipo de pessoa', max_length=10, choices=PERSON_TYPE_CHOICES,
                                      default='juridica')
    airline_abbr  = models.CharField('Abreviatura Cia', max_length=10, blank=True, default='')
    tipo          = models.CharField('Tipo', max_length=12, choices=TIPO_CHOICES,
                                      default='fornecedor', db_default='fornecedor', db_index=True)

    # ── O CARTÃO DE VISITA ────────────────────────────────────────────────────
    # O cadastro nasceu sem nenhum campo de contato: dava para guardar o CNPJ de
    # uma operadora e não o telefone de quem atende. Num cartão de evento é o
    # contrário — a pessoa e o telefone são tudo o que existe.
    contact_name  = models.CharField('Pessoa de contato', max_length=150, blank=True, default='', db_default='')
    contact_role  = models.CharField('Cargo', max_length=120, blank=True, default='', db_default='')
    email         = models.EmailField('E-mail', blank=True, default='', db_default='')
    phone         = models.CharField('Telefone', max_length=40, blank=True, default='', db_default='')
    website       = models.CharField('Site', max_length=200, blank=True, default='', db_default='')

    # ── ONDE ESTE CONTATO APARECEU ────────────────────────────────────────────
    # "WTM Latin America 2026", "Feira de Gramado". É o que se lembra primeiro
    # quando se procura um cartão meses depois — e vira filtro.
    met_at        = models.CharField('Onde conheci', max_length=200, blank=True, default='', db_default='')
    met_on        = models.DateField('Quando conheci', null=True, blank=True)

    # ── ONDE A EMPRESA FICA, PELO CATÁLOGO ────────────────────────────────────
    # Os campos de texto abaixo continuam (import antigo, exportação, busca), mas
    # quem responde "quero só os do Peru" é o catálogo: texto livre escreve
    # "Peru", "PERU" e "Perú" e o filtro vira três linhas diferentes. Escolhida a
    # cidade, o estado e o país vêm junto dela — é o mesmo caminho do roteiro.
    city_ref      = models.ForeignKey('config_api.ConfigCity', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='fornecedores', verbose_name='Cidade (catálogo)')
    state_ref     = models.ForeignKey('config_api.ConfigState', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='fornecedores', verbose_name='Estado (catálogo)')
    country_ref   = models.ForeignKey('config_api.ConfigCountry', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='fornecedores', verbose_name='País (catálogo)')

    # Localização (texto livre, como nas agências; país reaproveita o catálogo no front)
    city          = models.CharField('Cidade', max_length=120, blank=True, default='')
    country       = models.CharField('País', max_length=120, blank=True, default='')

    # Documentos (armazenados SÓ com dígitos; exibidos formatados)
    cpf           = models.CharField('CPF', max_length=11, blank=True, default='', db_index=True)
    cnpj          = models.CharField('CNPJ', max_length=14, blank=True, default='', db_index=True)
    company_name  = models.CharField('Razão Social', max_length=200, blank=True, default='')

    # Compatibilidade com o sistema antigo
    supplier_network = models.CharField('Rede Fornecedor', max_length=200, blank=True, default='')

    # Em que CATEGORIA DE CUSTO os custos deste fornecedor costumam cair
    # (Hospedagem, Receptivo, Aéreo… o cadastro livre de Configurações). Guarda o
    # NOME da categoria, como o próprio custo faz.
    #
    # A `category` acima é outra coisa: é o tipo do fornecedor (Operadora, Hotel,
    # Cia Aérea) — uma lista curta e fixa, que não diz onde o dinheiro entra no
    # roteiro. Traduzir uma na outra só funciona nos casos óbvios; aqui é a
    # operadora que diz, uma vez, e o sistema repete sozinho depois.
    cost_category = models.CharField('Categoria de custo padrão', max_length=120, blank=True, default='')

    notes         = models.TextField('Observações', blank=True, default='')

    # Auditoria (mesmos campos das agências)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='fornecedores_created')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    # Soft-delete
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Fornecedor'
        verbose_name_plural = 'Fornecedores'
        ordering = ['name']
        indexes = [
            models.Index(fields=['status', 'category'], name='forn_status_cat_idx'),
            models.Index(fields=['name'], name='forn_name_idx'),
        ]

    def save(self, *args, **kwargs):
        # Blindagem: garante dígitos-only e abreviatura em maiúsculas mesmo em
        # gravações fora do serializer (ex.: shell, migrações de dados).
        self.cpf = only_digits(self.cpf)
        self.cnpj = only_digits(self.cnpj)
        self.airline_abbr = normalize_airline_abbr(self.airline_abbr)
        # Documento unificado: limpa o que não corresponde ao tipo de pessoa.
        if self.person_type == 'fisica':
            self.cnpj = ''
        elif self.person_type == 'juridica':
            self.cpf = ''
        # O CATÁLOGO MANDA NO TEXTO. Escolhida a cidade, `city`/`country` passam
        # a ser cópia dela — é o que a busca indexa, o que a exportação leva e o
        # que as telas antigas leem. Sem isto haveria duas verdades sobre onde a
        # empresa fica, e um dia elas discordariam.
        if self.city_ref_id:
            self.city = self.city_ref.name
            if not self.state_ref_id:
                self.state_ref = self.city_ref.state
        if self.state_ref_id and not self.country_ref_id:
            self.country_ref = self.state_ref.country
        if self.country_ref_id:
            self.country = self.country_ref.name
        super().save(*args, **kwargs)

    @property
    def cpf_display(self):
        return format_cpf(self.cpf) if self.cpf else ''

    @property
    def cnpj_display(self):
        return format_cnpj(self.cnpj) if self.cnpj else ''

    @property
    def category_label(self):
        return CATEGORY_LABELS.get(self.category, '')

    @property
    def document_display(self):
        return self.cnpj_display or self.cpf_display or ''

    def __str__(self):
        return self.name or f'Fornecedor {self.pk}'


def secure_fornecedor_cartao_path(instance, filename):
    """Nome de arquivo seguro (uuid): descarta o nome enviado pelo cliente —
    cartão vem do celular, com nome tipo `IMG_20261002_0001.jpg`, e nome de
    cliente em caminho de storage é colisão e path traversal."""
    ext = os.path.splitext(filename)[1].lower()
    return f'fornecedores/cartoes/{uuid.uuid4().hex}{ext}'


class FornecedorCartao(models.Model):
    """A FOTO DO CARTÃO (ou do folder, ou do crachá) de um fornecedor.

    São VÁRIAS de propósito: cartão tem frente e verso, e de uma empresa grande
    voltam três cartões de três pessoas diferentes. Guardar só uma obrigaria a
    escolher qual delas se perde.

    Vive aqui, e não na Galeria, porque não é material de venda: é a prova do
    que estava escrito no papel, e some junto com o cadastro (`CASCADE`).
    """
    fornecedor = models.ForeignKey(Fornecedor, on_delete=models.CASCADE, related_name='cartoes')
    image      = models.ImageField('Imagem', upload_to=secure_fornecedor_cartao_path,
                                   storage=public_media_storage)
    caption    = models.CharField('Legenda', max_length=200, blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField('Enviado em', auto_now_add=True)

    class Meta:
        verbose_name = 'Cartão do fornecedor'
        verbose_name_plural = 'Cartões do fornecedor'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'Cartão de {self.fornecedor_id}'
