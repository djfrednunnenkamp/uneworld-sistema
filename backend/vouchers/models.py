import os
import uuid

from django.db import models

from core.storages import public_media_storage


def flight_confirmation_path(instance, filename):
    """Anexo de voo/seguro: nome sorteado. O `upload_to` de texto gravava o nome
    do cliente no disco e no banco — "vouchers/flight_confirmations/Captura de
    tela 2026-01-14.png" (regra em `core/nomesDeDownload.py`)."""
    ext = os.path.splitext(filename)[1].lower() or '.webp'
    return f'vouchers/flight_confirmations/{uuid.uuid4().hex}{ext}'

# Template PADRÃO do voucher (usado quando a lista não tem blocos próprios e como
# semente do template global em Configurações). Blocos flexíveis: o usuário
# monta/reordena. Tipos: title | text | day_by_day | inclusions | image.
DEFAULT_VOUCHER_BLOCKS = [
    {'id': 'b_title', 'type': 'title', 'text': 'Voucher de Viagem'},
    {'id': 'b_days',  'type': 'day_by_day', 'heading': 'Roteiro dia a dia'},
    {'id': 'b_text',  'type': 'text', 'content': ''},
    {'id': 'b_incl',  'type': 'inclusions', 'heading': 'O que inclui'},
]


class VoucherList(models.Model):
    """O "voucher" de uma Lista de Passageiros. É criado automaticamente junto com a
    lista (signals). Guarda só os blocos PRÓPRIOS desta lista — quando `blocks` é
    None, o voucher usa o template GLOBAL padrão (Configurações). Os vouchers por
    passageiro/casal são calculados na hora (não são gravados)."""
    STATUS_CHOICES = [
        ('em_edicao', 'Em edição'),
        ('publicado', 'Publicado'),
    ]
    passenger_list = models.OneToOneField('trips.PassengerList', on_delete=models.CASCADE,
                                          related_name='voucher')
    # None = herda o template global; lista = blocos próprios desta lista.
    blocks     = models.JSONField('Blocos do voucher', null=True, blank=True, default=None)
    # Etiquetas do KIT: escolha do ENDEREÇO por passageiro, salva por lista.
    # { "<passenger_id>": { "mode": "agency"|"home"|"custom", "custom": "<texto>" } }
    # mode ausente/'agency' = endereço da agência do passageiro (padrão).
    kit_addresses = models.JSONField('Endereços das etiquetas do kit', default=dict, blank=True)
    # Começa "em edição"; o usuário publica manualmente quando estiver pronto.
    status     = models.CharField('Status', max_length=20, choices=STATUS_CHOICES,
                                  default='em_edicao', db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Voucher da lista'
        verbose_name_plural = 'Vouchers das listas'

    def __str__(self):
        return f'Voucher: {self.passenger_list.name}'


class VoucherFlightConfirmation(models.Model):
    """ANEXO do voucher de um passageiro/casal — a confirmação do VOO ou o SEGURO.

    O nome da classe é histórico (nasceu só para o voo, 07/2026) e fica: o log de
    auditoria guarda `model_name='VoucherFlightConfirmation'` nos eventos já
    gravados, e renomear cortaria o histórico pela metade. O que ela é hoje está
    no `kind`.

    Cada passageiro/casal pode ter VÁRIOS anexos de cada tipo — cada um vira uma
    PÁGINA PRÓPRIA ao final do voucher daquele passageiro (na ordem `order`,
    primeiro os de voo e depois os de seguro). Se `title` estiver preenchido, ele
    entra como cabeçalho no topo da página; senão, só o anexo.

    `entry_key` é a chave do voucher (ex.: 'pax:123' ou 'room:Duplo Casal'), a
    mesma calculada em build.build_entries.

    O CAMPO ACEITA PDF, e não só imagem (24/09/2026). O voo costuma ser uma
    captura de tela, mas o seguro quase sempre chega como PDF da seguradora — e
    obrigar a pessoa a printar o PDF para poder anexá-lo é trabalho inventado
    (pedido do Fred). Por isso é um `FileField`: a conferência do conteúdo é a
    mesma dos outros anexos (`validate_document_file`), que aceita os dois e
    re-encoda a imagem; o PDF passa validado, sem conversão."""
    VOO, SEGURO = 'voo', 'seguro'
    KIND_CHOICES = [(VOO, 'Confirmação de voo'), (SEGURO, 'Seguro viagem')]

    voucher    = models.ForeignKey(VoucherList, on_delete=models.CASCADE, related_name='flight_confirmations')
    entry_key  = models.CharField('Voucher (passageiro/casal)', max_length=200, db_index=True)
    # DE QUEM É O ANEXO (24/09/2026). O voucher do CASAL é um só, mas o bilhete
    # aéreo e o seguro são de CADA UM: presos só ao `entry_key`, os dois
    # passageiros do quarto dividiam o mesmo anexo, e anexar o bilhete de um
    # fazia o outro parecer resolvido (relato do Fred). Fica anulável porque os
    # anexos criados antes disso não sabem de quem são — e ali eles valem para
    # o voucher inteiro, como sempre valeram.
    passenger  = models.ForeignKey('passengers.Passenger', null=True, blank=True,
                                   on_delete=models.CASCADE, related_name='+',
                                   verbose_name='De quem é')
    # Padrão no BANCO também: o container antigo do deploy insere sem esta coluna.
    kind       = models.CharField('Tipo', max_length=10, choices=KIND_CHOICES, default=VOO, db_default=VOO, db_index=True)
    image      = models.FileField('Anexo', upload_to=flight_confirmation_path, storage=public_media_storage)
    title      = models.CharField('Título', max_length=200, blank=True, default='')
    order      = models.PositiveIntegerField('Ordem', default=0, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Anexo do voucher (voo/seguro)'
        verbose_name_plural = 'Anexos do voucher (voo/seguro)'

    def __str__(self):
        return f'{self.get_kind_display()} · {self.voucher.passenger_list.name} · {self.entry_key}'

    @property
    def e_pdf(self):
        return (self.image.name or '').lower().endswith('.pdf')


class VoucherDownload(models.Model):
    """Registro de download do voucher de UM passageiro/casal (entry_key) por um
    usuário de AGÊNCIA — para a operadora ver o progresso (X% baixaram), quem
    baixou e quantas vezes. Um registro por (voucher, entry_key, user); `count`
    conta as vezes que aquele usuário baixou; downloaded_at = último download."""
    voucher       = models.ForeignKey(VoucherList, on_delete=models.CASCADE, related_name='downloads')
    entry_key     = models.CharField('Voucher (passageiro/casal)', max_length=200, db_index=True)
    user          = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    count         = models.PositiveIntegerField('Vezes baixado', default=1)
    downloaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('voucher', 'entry_key', 'user')]
        ordering = ['-downloaded_at']
        verbose_name = 'Download de voucher'
        verbose_name_plural = 'Downloads de vouchers'

    def __str__(self):
        return f'Download · {self.voucher.passenger_list.name} · {self.entry_key}'


class VoucherTemplate(models.Model):
    """Template REUTILIZÁVEL de voucher (biblioteca em Configurações). Vários, cada
    um com nome. Um é o PADRÃO (is_default) — listas novas herdam ele (VoucherList
    com blocks None cai no template padrão). blocks = mesma estrutura de blocos."""
    name       = models.CharField('Nome do template', max_length=200)
    blocks     = models.JSONField('Blocos', default=list, blank=True)
    is_default = models.BooleanField('Template padrão', default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', 'name']
        verbose_name = 'Template de voucher'
        verbose_name_plural = 'Templates de voucher'

    def __str__(self):
        return self.name


class ComboPreViagem(models.Model):
    """O COMBO JÁ MONTADO de uma lista — para não montar de novo a cada clique.

    Pedido do Fred (28/09/2026): *"toda vez que eu clico ali no botão ele tá
    regenerando os combos, mas eu geralmente só vou fazer isso uma vez"*. Montar
    o combo é caro (uma dúzia de PDFs desenhados no navegador, com foto), e o
    resultado é sempre o mesmo enquanto a viagem não muda — enquanto isso, o
    guia já está com o endereço na mão.

    Esta linha é a MEMÓRIA do que foi montado: qual pasta guarda os arquivos,
    QUAIS PEÇAS foram escolhidas e a IMPRESSÃO DIGITAL dos dados que entraram
    (passageiros, hotéis, roteiro, texto do seguro). A impressão é calculada no
    navegador — é lá que os PDFs são feitos, e portanto é lá que se sabe o que
    entra neles — e aqui ela é só guardada. Quando a pessoa abre o pop-up, o
    navegador recalcula a impressão com os dados de agora e compara: igual,
    mostra o combo que existe; diferente, avisa que a viagem mudou e oferece
    refazer.

    Os ARQUIVOS continuam no Drive (dono, lixeira, auditoria, link que se
    desliga, contagem de aberturas). Esta tabela não guarda arquivo nenhum.
    """
    passenger_list = models.OneToOneField('trips.PassengerList', on_delete=models.CASCADE,
                                          related_name='combo_pre_viagem',
                                          verbose_name='Lista')
    # A pasta some quando alguém a exclui de vez pelo Drive; a memória fica sem
    # pasta e o pop-up trata como "não há combo" — em vez de estourar.
    folder     = models.ForeignKey('drive.DriveNode', null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Pasta no Drive')
    impressao  = models.CharField('Impressão digital dos dados', max_length=64, blank=True, default='')
    pecas      = models.JSONField('Peças escolhidas', default=dict, blank=True)
    gerado_em  = models.DateTimeField('Gerado em', auto_now=True)
    gerado_por = models.ForeignKey('auth.User', null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Gerado por')

    class Meta:
        verbose_name = 'Combo pré-viagem'
        verbose_name_plural = 'Combos pré-viagem'

    def __str__(self):
        return f'Combo: {self.passenger_list.name}'
