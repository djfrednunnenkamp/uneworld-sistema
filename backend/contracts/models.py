import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada


def secure_signed_path(instance, filename):
    """Nome de arquivo seguro (UUID) — descarta o nome original enviado pelo
    usuário, mantendo só a extensão. Evita path traversal e colisões."""
    ext = os.path.splitext(filename)[1].lower()
    return f"contracts/signed/{uuid.uuid4().hex}{ext}"


def secure_receipt_path(instance, filename):
    """Nome seguro (UUID) para o comprovante/recibo de pagamento anexado junto
    com o contrato assinado."""
    ext = os.path.splitext(filename)[1].lower()
    return f"contracts/receipts/{uuid.uuid4().hex}{ext}"


class Contract(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('reservation_number', 'package_name',)

    """Contrato de viagem por adesão — replica a capa do modelo em PDF da UneWorld.
    Os dados da Operadora não ficam aqui: vêm de config_api.OperatingCompany
    (config única) no momento de gerar o PDF."""

    STATUS_CHOICES = [
        ('rascunho',  'Rascunho'),
        ('ativo',     'Ativo'),
        ('cancelado', 'Cancelado'),
    ]

    reservation_number = models.CharField('Reserva nº', max_length=50, blank=True)
    contract_date       = models.DateField('Data desta contratação', null=True, blank=True)

    # null=True permite salvar rascunho (autosave) antes de escolher a agência;
    # ao finalizar (status 'ativo') o serializer exige a agência.
    agency       = models.ForeignKey('agencies.Agency', on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='contracts', verbose_name='Agência de viagem')
    passenger_list = models.ForeignKey('trips.PassengerList', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='contracts', verbose_name='Lista de passageiros')
    # Roteiro de onde vêm nome do pacote e datas. Substitui a antiga vinculação à
    # Lista de Passageiros neste formulário (passenger_list fica só por
    # compatibilidade com contratos antigos).
    itinerary    = models.ForeignKey('itineraries.Itinerary', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='contracts', verbose_name='Roteiro')
    # Ponto de partida escolhido do roteiro (quando ele tem mais de uma saída —
    # o preço muda conforme a saída). Só um dos dois é preenchido (aéreo XOR terrestre).
    itinerary_flight_departure    = models.ForeignKey('itineraries.ItineraryDeparture', on_delete=models.SET_NULL,
                                                       null=True, blank=True, related_name='+', verbose_name='Partida (aéreo)')
    itinerary_terrestre_departure = models.ForeignKey('itineraries.ItineraryTerrestreDeparture', on_delete=models.SET_NULL,
                                                       null=True, blank=True, related_name='+', verbose_name='Partida (terrestre)')
    # Contratante pode ser um passageiro já cadastrado OU dados preenchidos à
    # mão (payer_*) quando quem paga não está cadastrado no sistema — inclusive
    # uma empresa (payer_type='juridica'), não necessariamente uma pessoa física.
    contratante  = models.ForeignKey('passengers.Passenger', on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='contracts_as_contratante', verbose_name='Contratante')
    PAYER_TYPE_CHOICES = [('fisica', 'Pessoa física'), ('juridica', 'Pessoa jurídica / Empresa')]
    payer_type     = models.CharField('Tipo', max_length=10, choices=PAYER_TYPE_CHOICES, blank=True)
    payer_name     = models.CharField('Nome completo / Razão social', max_length=200, blank=True)
    payer_document = models.CharField('CPF / CNPJ', max_length=20, blank=True)
    payer_birth_date = models.DateField('Data de nascimento', null=True, blank=True)
    payer_gender   = models.CharField('Sexo', max_length=50, blank=True)
    payer_email    = models.EmailField('E-mail', blank=True)
    payer_phone    = models.CharField('Celular', max_length=20, blank=True)
    payer_address  = models.CharField('Endereço', max_length=300, blank=True)

    # Pacote de viagem — snapshot editável, pré-preenchido a partir da passenger_list ao criar
    package_name     = models.CharField('Nome do pacote', max_length=300, blank=True)
    departure_date    = models.DateField('Data de início da viagem', null=True, blank=True)
    return_date        = models.DateField('Data de término da viagem', null=True, blank=True)
    departure_airport = models.CharField('Aeroporto de embarque', max_length=200, blank=True)
    observations      = models.TextField('Observações', blank=True)

    # Pagamento
    # Moeda base do contrato (em que estão os valores de acomodação/ajustes/total).
    # O total em BRL vem da conversão por exchange_rate. Vinda do roteiro quando há um.
    base_currency             = models.CharField('Moeda base', max_length=3, default='USD')
    PAYMENT_TYPE_CHOICES = [('a_vista', 'À vista'), ('parcelado', 'Parcelado')]
    payment_type              = models.CharField('Forma de pagamento', max_length=10, choices=PAYMENT_TYPE_CHOICES, default='parcelado')
    # Quando o contrato é pago com cartão, o financeiro escolhe por qual contrato
    # de adquirência a venda vai passar — é ele que determina a taxa descontada.
    # Fica vazio quando o pagamento não é com cartão.
    payment_gateway           = models.ForeignKey('config_api.PaymentGateway', on_delete=models.SET_NULL,
                                                  null=True, blank=True, related_name='contracts',
                                                  verbose_name='Gateway de pagamento')
    # A TABELA DE TAXAS congelada no momento em que o gateway foi escolhido.
    # A tabela das Configurações muda quando a operadora renegocia a adquirência;
    # sem esta foto, renegociar reescreveria o líquido de todos os contratos
    # antigos, e o Financeiro passaria a mostrar para uma venda de meses atrás
    # uma taxa que ela nunca teve. Formato:
    #   {'gateway_id', 'gateway_name', 'frozen_at', 'fees': {'12': {'Visa': '2.100', …}}}
    # Guarda a tabela INTEIRA daquele gateway (não só a taxa do plano contratado)
    # para o número de parcelas ainda poder mudar sem descongelar o resto.
    card_fee_snapshot         = models.JSONField('Taxas do cartão congeladas', null=True, blank=True, default=None)
    # O endereço onde ESTE cliente paga. A adquirente gera a cobrança por venda,
    # com o valor daquela venda — por isso o link é do contrato, não do gateway.
    payment_url               = models.URLField('Link de pagamento', max_length=500, blank=True, default='')
    total_usd                 = models.DecimalField('Soma total (USD)', max_digits=12, decimal_places=2, null=True, blank=True)
    total_brl                 = models.DecimalField('Total em (BRL)', max_digits=12, decimal_places=2, null=True, blank=True)
    exchange_rate             = models.DecimalField('Câmbio', max_digits=10, decimal_places=4, null=True, blank=True)
    # Snapshot do desconto à vista aplicado (calculado no _recalc_totals): valor em
    # USD já abatido do total + modo/valor da config, p/ exibir a linha no PDF e na tela.
    a_vista_discount_usd      = models.DecimalField('Desconto à vista (USD)', max_digits=12, decimal_places=2, default=0)
    a_vista_discount_mode     = models.CharField('Tipo do desconto à vista', max_length=10, blank=True, default='')
    a_vista_discount_value    = models.DecimalField('Desconto à vista (valor/%)', max_digits=12, decimal_places=2, default=0)
    received_down_payment_brl = models.DecimalField('Recebido na entrada (BRL)', max_digits=12, decimal_places=2, null=True, blank=True)
    received_installments_brl = models.DecimalField('Recebido a prazo (BRL)', max_digits=12, decimal_places=2, null=True, blank=True)
    # Snapshot da SUGESTÃO de pagamento aplicada (do roteiro): {down_payment_percent,
    # installments_count, payment_method, ...}. Gravado quando o usuário clica em
    # "aplicar sugestão". A revisão compara o que está no contrato com este snapshot
    # e sinaliza o que foi alterado depois (entrada, nº de parcelas, forma). null =
    # nenhuma sugestão foi aplicada.
    payment_plan_applied      = models.JSONField('Sugestão de pagamento aplicada', null=True, blank=True)

    # Arredondamento do total: arredonda o valor da moeda escolhida para o múltiplo
    # de round_step (0 = não arredonda); a outra moeda é derivada pelo câmbio.
    ROUND_CURRENCY_CHOICES = [('brl', 'Real (BRL)'), ('usd', 'Dólar (USD)')]
    ROUND_MODE_CHOICES     = [('nearest', 'Mais próximo'), ('up', 'Pra cima'), ('down', 'Pra baixo')]
    round_step     = models.PositiveIntegerField('Arredondar para múltiplo de', default=0)
    round_mode     = models.CharField('Direção do arredondamento', max_length=8, choices=ROUND_MODE_CHOICES, default='nearest')
    round_currency = models.CharField('Moeda do arredondamento', max_length=3, choices=ROUND_CURRENCY_CHOICES, default='brl')

    clauses = models.ManyToManyField('config_api.ContractClause', blank=True,
                                     related_name='contracts', verbose_name='Cláusulas')

    # Cláusulas escritas à mão só para este contrato (não ficam na lista global de
    # Configurações). Lista de {'name': str, 'content': HTML}.
    custom_clauses = models.JSONField('Cláusulas personalizadas', default=list, blank=True)

    # Forma de assinatura escolhida para este contrato (a assinatura digital em si
    # será implementada depois — por ora é só o modo, exibido no PDF).
    SIGNATURE_CHOICES = [('fisica', 'Física (imprimir e assinar)'), ('digital', 'Digital')]
    signature_type = models.CharField('Forma de assinatura', max_length=10, choices=SIGNATURE_CHOICES, default='fisica')

    # Ciclo de vida (NOVO fluxo): a assinatura acontece DEPOIS das conferências.
    #   em edição
    #     →(enviar p/ revisão) em revisão (operadora confere os dados)
    #     →(aprovar) verificação do financeiro (a_faturar)
    #     →(enviar p/ assinatura) enviado → (assinado)  ← etapa "Assinatura"
    #     →(assinatura completa) conferência do pagamento (conf_pagamento; o
    #        financeiro confere se o pagamento entrou)
    #     →(confirmar pagamento) em pagamento
    #     →(automático, após a última parcela vencer) pagos (faturado)
    # 'assinado' e 'aprovado' ficam como estados legados/intermediários.
    STAGE_CHOICES = [
        ('em_edicao', 'Em edição'),
        ('revisao', 'Em revisão'),
        ('a_faturar', 'Verificação do financeiro'),
        ('enviado', 'Para assinatura'),
        ('assinado', 'Assinado'),
        ('conf_pagamento', 'Conferência do pagamento'),
        ('em_pagamento', 'Em pagamento'),
        ('faturado', 'Pagos'),
        ('aprovado', 'Aprovado'),        # legado — aprovar já manda para 'a_faturar'
    ]
    stage       = models.CharField('Etapa', max_length=16, choices=STAGE_CHOICES, default='em_edicao', db_index=True)
    # Revisão da operadora (após a assinatura completa).
    review_note = models.TextField('Observação/motivo da revisão', blank=True, default='')
    reviewed_at = models.DateTimeField('Revisado em', null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='contracts_reviewed', verbose_name='Revisado por')
    # Pagante / rota do pagamento — escolhido na Verificação do financeiro. Vazio =
    # usa o padrão da agência (use_agency_pix). 'agencia' = a agência repassa; 'cliente'
    # = o cliente paga direto na UneWorld.
    RECEIPT_PAYER_CHOICES = [('cliente', 'Cliente → UneWorld'), ('agencia', 'Agência → UneWorld')]
    receipt_payer = models.CharField('Pagante', max_length=10, blank=True, default='', choices=RECEIPT_PAYER_CHOICES)
    # Faturamento (após aprovado → a_faturar → faturado).
    invoice_number = models.CharField('Número da fatura', max_length=60, blank=True, default='')
    invoice_date   = models.DateField('Data da fatura', null=True, blank=True)
    invoiced_at    = models.DateTimeField('Faturado em', null=True, blank=True)
    invoiced_by    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='contracts_invoiced', verbose_name='Faturado por')
    signed_file = models.FileField('Contrato assinado', upload_to=secure_signed_path, null=True, blank=True)
    # Comprovante/recibo do pagamento, anexado junto com o contrato assinado
    # (obrigatório no upload). Pode ser PDF ou imagem (foto/print do comprovante).
    payment_receipt = models.FileField('Comprovante de pagamento', upload_to=secure_receipt_path, null=True, blank=True)
    # Versão de assinatura: sobe a cada edição do contrato. O PDF baixado para
    # assinatura física carrega um QR por página com (contrato, versão, página, total)
    # assinado (HMAC). No upload do assinado escaneado, o backend lê os QR e confere
    # se é este contrato, na versão ATUAL, com todas as páginas na ordem certa.
    signing_version = models.PositiveIntegerField('Versão de assinatura', default=1)
    # Resultado da conferência automática (OCR/leitura) do contrato assinado contra
    # os dados do contrato. Guardado para o aviso de divergências ficar persistente.
    signed_verification = models.JSONField('Conferência do assinado', null=True, blank=True)
    # Momentos das transições de etapa (para a coluna de data por aba).
    # O DIA EM QUE O FINANCEIRO LIBEROU. É daqui que contam os prazos do cartão:
    # o cliente só passa o cartão depois desse ok, então é essa a data da compra
    # para a adquirente (ver contracts/repasseDoCartao.py).
    finance_approved_at = models.DateTimeField('Liberado pelo financeiro em', null=True, blank=True)

    sent_at   = models.DateTimeField('Enviado para assinatura em', null=True, blank=True)
    signed_at = models.DateTimeField('Assinado em', null=True, blank=True)

    # Assinatura digital (Autentique): id do documento criado lá e um espelho do
    # estado dos signatários (links, quem já assinou) para exibir o andamento.
    autentique_document_id = models.CharField('ID do documento na Autentique', max_length=64, blank=True, default='')
    autentique_data        = models.JSONField('Dados da Autentique', null=True, blank=True)

    status     = models.CharField('Status', max_length=20, choices=STATUS_CHOICES, default='ativo')
    # Contrato de ADENDO: quando preenchido, este contrato é um adendo (aditivo) de
    # outro contrato — nasce herdando o cabeçalho e as pessoas do original, mas com
    # valores/pagamentos próprios (ex.: upgrade). É independente (assinatura e
    # pagamento próprios); o original fica intacto. null = contrato normal.
    parent_contract = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name='addenda', verbose_name='Contrato de origem (adendo)')
    # Reserva de origem: quando o contrato nasce de uma reserva do hub de Reservas.
    # Uma reserva pode gerar VÁRIOS contratos (consumo parcial dos passageiros).
    source_reservation = models.ForeignKey('reservations.Reservation', null=True, blank=True,
                                           on_delete=models.SET_NULL, related_name='contracts_from',
                                           verbose_name='Reserva de origem')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   related_name='contracts_created')
    # Vendedor da OPERADORA (interno). Por padrão é o próprio criador; só pode ser
    # outro usuário se quem cria tiver contracts_change_seller. Aparece no contrato.
    seller     = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='contracts_as_seller', verbose_name='Vendedor da operadora')
    # Vendedor da AGÊNCIA (quem, na agência intermediadora, vendeu). Membro da
    # agência do contrato com a tag "Vendedor". Para usuário de agência é ele mesmo.
    agency_seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='contracts_as_agency_seller', verbose_name='Vendedor da agência')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)
    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Contrato'
        verbose_name_plural = 'Contratos'

    def __str__(self):
        return f'Contrato #{self.id} — {self.contratante}'


class ContractAccommodationLine(models.Model):
    """Linha da tabela 'Tipos de Acomodação / Valores por Pessoa' da capa.
    Uma linha é OU hotel (accommodation_type) OU cabine de navio (ship_cabin);
    accommodation_label/capacity ficam denormalizados p/ rótulo e snapshot."""
    contract            = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='accommodation_lines')
    accommodation_type  = models.ForeignKey('config_api.ConfigAccommodation', on_delete=models.PROTECT,
                                             null=True, blank=True, related_name='+')
    ship_cabin          = models.ForeignKey('config_api.ConfigShipCabin', on_delete=models.SET_NULL,
                                             null=True, blank=True, related_name='+')
    accommodation_label  = models.CharField('Rótulo da acomodação', max_length=200, blank=True, default='')
    capacity             = models.PositiveIntegerField('Capacidade', null=True, blank=True)
    # Moeda de EXIBIÇÃO/edição desta linha: '' = moeda base do contrato; 'BRL' = a
    # linha foi digitada em reais. Os valores abaixo continuam SEMPRE na moeda base
    # (canônico p/ o total); 'BRL' só faz o front mostrar/editar convertido (× câmbio).
    currency             = models.CharField('Moeda da linha', max_length=3, blank=True, default='')
    value_per_person_usd = models.DecimalField('Valor por pessoa (USD)', max_digits=10, decimal_places=2, default=0)
    # O QUE O ROTEIRO OFERECIA quando esta linha foi puxada — a referência da
    # venda, congelada aqui.
    #
    # A conferência precisa saber se alguém mexeu no preço à mão, e para isso
    # comparava com a tabela `ItineraryAccommodationLine` do roteiro. Só que o
    # contrato NÃO puxa dali: ele calcula da precificação viva, com a matemática
    # dos "Preços finais" (margem, taxa final, price_overrides). Aquela tabela é
    # uma projeção que só se materializa quando alguém abre a sub-aba
    # "Acomodações (contrato)" — quase sempre velha. Resultado: contrato que
    # ninguém tocou aparecia como "valor por pessoa diferente do roteiro".
    #
    # Guardando aqui o número que o roteiro ofereceu, a comparação passa a ser
    # entre duas coisas do próprio contrato: o que veio e o que está. Nulo =
    # linha antiga (ou escrita à mão) e a conferência cai na projeção, como antes.
    itinerary_value_per_person_usd = models.DecimalField('Valor por pessoa (roteiro)', max_digits=10, decimal_places=2, null=True, blank=True)
    itinerary_taxes_usd            = models.DecimalField('Taxas (roteiro)', max_digits=10, decimal_places=2, null=True, blank=True)
    taxes_usd            = models.DecimalField('Taxas (USD)', max_digits=10, decimal_places=2, default=0)
    quantity              = models.PositiveIntegerField('Quantidade', default=1)
    order                 = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order']


class ContractGuest(models.Model):
    """Linha da tabela 'Nome dos passageiros' da capa — hóspede vinculado ao contrato."""
    contract           = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='guests')
    passenger          = models.ForeignKey('passengers.Passenger', on_delete=models.PROTECT,
                                           related_name='contract_guest_entries')
    accommodation_type = models.ForeignKey('config_api.ConfigAccommodation', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='+')
    ship_cabin         = models.ForeignKey('config_api.ConfigShipCabin', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='+')
    accommodation_label = models.CharField('Rótulo da acomodação', max_length=200, blank=True, default='')
    capacity            = models.PositiveIntegerField('Capacidade', null=True, blank=True)
    # Agrupamento de quarto: hóspedes com o mesmo room_group dividem a mesma
    # acomodação (quem fica com quem). Null = ainda sem quarto.
    room_group         = models.PositiveIntegerField('Quarto', null=True, blank=True)
    order              = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order']
        unique_together = ('contract', 'passenger')


class ContractInstallment(models.Model):
    """Linha de parcela — 'Entrada' (kind=entrada, sempre a primeira) ou parcela
    numerada (kind=parcela). A quantidade de parcelas exibidas é controlada pelo
    frontend (0 a 12); não há mais linhas no banco do que o usuário definiu."""
    KIND_CHOICES = [('entrada', 'Entrada'), ('parcela', 'Parcela')]

    contract           = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='installments')
    kind               = models.CharField('Tipo', max_length=10, choices=KIND_CHOICES, default='parcela')
    installment_number = models.PositiveSmallIntegerField('Número da parcela', null=True, blank=True)
    detail             = models.CharField('Detalhe do pagamento', max_length=300, blank=True)
    due_date           = models.DateField('Para (data)', null=True, blank=True)
    value_brl          = models.DecimalField('Valor (BRL)', max_digits=12, decimal_places=2, null=True, blank=True)
    payment_method     = models.CharField('Forma de pagamento', max_length=100, blank=True)
    order              = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order']

    # ── Recebimento (baixa) ───────────────────────────────────────────────────
    # A parcela não guarda "recebida sim/não": guarda RECEBIMENTOS
    # (ContractInstallmentPayment). Assim o caso real de pagar metade agora e o
    # resto depois cabe sem gambiarra, e o saldo continua sendo dinheiro a
    # receber. Mesmo desenho do "Custo real" dos roteiros (ItineraryCostPayment).

    def total_recebido(self):
        "Soma dos recebimentos lançados nesta parcela (BRL)."
        return sum((p.value_brl for p in self.payments.all()), Decimal('0'))


class ContractInstallmentPayment(models.Model):
    """Recebimento REAL de uma parcela — quanto entrou, quando e por quem.

    Uma parcela pode ter vários: o cliente paga metade hoje e o resto na semana
    que vem. Enquanto a soma for menor que o valor da parcela, a diferença
    continua sendo dinheiro a receber. A soma NUNCA pode passar do valor da
    parcela (isso seria um recebimento que não corresponde a nada devido) — quem
    cobra essa regra é a view, que conhece o valor líquido."""
    installment = models.ForeignKey(ContractInstallment, on_delete=models.CASCADE, related_name='payments')
    paid_at     = models.DateField('Recebido em')
    value_brl   = models.DecimalField('Valor recebido (BRL)', max_digits=12, decimal_places=2)
    note        = models.CharField('Observação', max_length=300, blank=True, default='')
    created_at  = models.DateTimeField(auto_now_add=True)
    created_by  = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='installment_payments_created', verbose_name='Lançado por')

    class Meta:
        ordering = ['paid_at', 'id']
        verbose_name = 'Recebimento de parcela'
        verbose_name_plural = 'Recebimentos de parcela'

    def __str__(self):
        return f'R$ {self.value_brl} em {self.paid_at} (parcela {self.installment_id})'


class ContractAdjustment(models.Model):
    """Acréscimo (valor extra) ou desconto aplicado ao total do contrato.
    Pode ser um valor fixo em USD (mode='valor') ou um percentual sobre o
    subtotal das acomodações (mode='percentual'). Acréscimo soma, desconto subtrai."""
    KIND_CHOICES = [('acrescimo', 'Acréscimo'), ('desconto', 'Desconto'), ('comissao', 'Comissão')]
    MODE_CHOICES = [('valor', 'Valor (USD)'), ('valor_brl', 'Valor (BRL)'), ('percentual', 'Percentual (%)')]

    contract    = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='adjustments')
    description = models.CharField('Descrição', max_length=200, blank=True)
    kind        = models.CharField('Tipo', max_length=10, choices=KIND_CHOICES, default='acrescimo')
    mode        = models.CharField('Modo', max_length=12, choices=MODE_CHOICES, default='valor')
    value_usd   = models.DecimalField('Valor (USD)', max_digits=12, decimal_places=2, default=0)
    value_brl   = models.DecimalField('Valor (BRL)', max_digits=12, decimal_places=2, default=0)
    percent     = models.DecimalField('Percentual', max_digits=6, decimal_places=2, default=0)
    order       = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order']

    def amount_usd(self, base_usd, rate=None):
        """Valor absoluto (positivo) deste ajuste em USD, dado o subtotal-base em
        USD e o câmbio (necessário p/ ajustes em BRL)."""
        if self.mode == 'percentual':
            return base_usd * self.percent / 100
        if self.mode == 'valor_brl':
            return (self.value_brl / rate) if rate else 0
        return self.value_usd


class ContractOptional(models.Model):
    """UM OPCIONAL VENDIDO NESTE CONTRATO — e QUEM leva.

    O opcional é um adicional vendido à parte (passeio de balão, seguro extra),
    descrito na lista "Opcionais" do roteiro (`Itinerary.info_optionals`) e
    precificado em Valores › Opcionais (`ItineraryCostItem.optional_id`), por
    pessoa. Quem compra o pacote não paga por ele: paga quem quiser.

    Por isso a escolha é POR PESSOA e não do contrato inteiro — é o que o
    `ContractAdjustment` (linha solta de valor, sem dono) nunca soube dizer. Aqui
    o vínculo é com o PASSAGEIRO, não com o `ContractGuest`: os hóspedes são
    apagados e recriados a cada gravação (`_save_children`), e uma FK para eles
    perderia a escolha em todo salvamento.

    `optional_id` é o `data-id` do `<li>` da lista do roteiro (a mesma chave
    informal que o custo já usa) — o opcional não é uma entidade no banco. O
    `name` e o `unit_value_usd` vão DENORMALIZADOS: o contrato é uma foto, e o
    valor da venda não pode mudar porque alguém mexeu no roteiro depois.
    """
    # O opcional normal ACRESCENTA; a retirada do aéreo TIRA. As duas coisas são a
    # mesma pergunta ("quem leva?") com o sinal trocado, e vivem na mesma tabela
    # para o contrato ter uma lista só do que cada passageiro escolheu à parte.
    KIND_CHOICES = [('adicional', 'Adicional'), ('sem_aereo', 'Retirada do aéreo')]

    contract       = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='optionals')
    kind           = models.CharField('Tipo', max_length=12, choices=KIND_CHOICES, default='adicional')
    optional_id    = models.CharField('Opcional (id do item)', max_length=64, blank=True, default='')
    name           = models.CharField('Opcional', max_length=200)
    unit_value_usd = models.DecimalField('Valor por pessoa', max_digits=12, decimal_places=2, default=0)
    passengers     = models.ManyToManyField('passengers.Passenger', blank=True,
                                            related_name='contract_optionals', verbose_name='Quem leva')
    order          = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering            = ['order', 'id']
        verbose_name        = 'Opcional do contrato'
        verbose_name_plural = 'Opcionais do contrato'

    def __str__(self):
        return f'{self.name} ({self.contract_id})'

    def total_usd(self):
        """Quanto este item mexe no contrato: valor por pessoa × quem leva. A
        retirada do aéreo entra NEGATIVA — é desconto, não venda."""
        total = (self.unit_value_usd or 0) * self.passengers.count()
        return -total if self.kind == 'sem_aereo' else total
