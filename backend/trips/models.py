from django.conf import settings
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada
from passengers.models import Passenger

from core.storages import public_media_storage


def destination_image_path(instance, filename):
    """Nome sorteado — o `upload_to` de texto deixava o nome do cliente no disco
    e no banco (ver `core/nomesDeDownload.py`)."""
    import os
    import uuid
    ext = os.path.splitext(filename)[1].lower() or '.webp'
    return f'destinations/{uuid.uuid4().hex}{ext}'


# ── Modelos legados (mantidos para integridade das migrations) ───────────────

class Destination(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name', 'country',)

    name        = models.CharField('Destino', max_length=200)
    country     = models.CharField('País', max_length=100)
    description = models.TextField('Descrição', blank=True)
    image       = models.ImageField('Imagem', upload_to=destination_image_path, storage=public_media_storage, null=True, blank=True)

    class Meta:
        verbose_name        = 'Destino'
        verbose_name_plural = 'Destinos'
        ordering            = ['name']

    def __str__(self):
        return f'{self.name}, {self.country}'


class Trip(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('title',)

    STATUS_CHOICES = [
        ('planning', 'Em planejamento'), ('open', 'Aberta'), ('full', 'Lotada'),
        ('ongoing', 'Em andamento'), ('completed', 'Concluída'), ('cancelled', 'Cancelada'),
    ]
    title            = models.CharField('Título', max_length=200)
    destination      = models.ForeignKey(Destination, on_delete=models.PROTECT, verbose_name='Destino')
    description      = models.TextField('Descrição', blank=True)
    departure_date   = models.DateField('Data de partida')
    return_date      = models.DateField('Data de retorno')
    max_passengers   = models.PositiveIntegerField('Máximo de passageiros')
    price_per_person = models.DecimalField('Preço por pessoa', max_digits=10, decimal_places=2)
    status           = models.CharField('Status', max_length=20, choices=STATUS_CHOICES, default='planning')
    itinerary        = models.TextField('Itinerário', blank=True)
    includes         = models.TextField('O que inclui', blank=True)
    excludes         = models.TextField('O que não inclui', blank=True)
    created_at       = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at       = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        verbose_name        = 'Viagem'
        verbose_name_plural = 'Viagens'
        ordering            = ['-departure_date']

    def __str__(self): return self.title

    @property
    def enrolled_count(self):
        return self.enrollments.filter(status='confirmed').count()


class Enrollment(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pendente'), ('confirmed', 'Confirmado'), ('cancelled', 'Cancelado'),
    ]
    trip        = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name='enrollments')
    passenger   = models.ForeignKey(Passenger, on_delete=models.CASCADE, related_name='enrollments')
    status      = models.CharField('Status', max_length=20, choices=STATUS_CHOICES, default='pending')
    enrolled_at = models.DateTimeField('Inscrito em', auto_now_add=True)
    notes       = models.TextField('Observações', blank=True)

    class Meta:
        verbose_name    = 'Inscrição'
        unique_together = ['trip', 'passenger']

    def __str__(self): return f'{self.passenger} → {self.trip}'


# ── Lista de Passageiros (novo sistema) ─────────────────────────────────────

class Supplier(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name',)

    name = models.CharField('Nome', max_length=200)

    class Meta:
        verbose_name        = 'Fornecedor'
        verbose_name_plural = 'Fornecedores'
        ordering            = ['name']

    def __str__(self): return self.name


class ListAdditional(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name',)

    name = models.CharField('Nome', max_length=200)

    class Meta:
        verbose_name        = 'Adicional'
        verbose_name_plural = 'Adicionais'
        ordering            = ['name']

    def __str__(self): return self.name


class CrewRole(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name',)

    name = models.CharField('Nome', max_length=200)

    class Meta:
        verbose_name        = 'Função da equipe técnica'
        verbose_name_plural = 'Funções da equipe técnica'
        ordering            = ['name']

    def __str__(self): return self.name


class Roteiro(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name',)

    name = models.CharField('Nome', max_length=300)

    class Meta:
        verbose_name        = 'Roteiro'
        verbose_name_plural = 'Roteiros'
        ordering            = ['name']

    def __str__(self): return self.name


class PassengerList(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name',)

    TYPE_CHOICES = [
        ('aereo',     'Via Aéreo'),
        ('terrestre', 'Via Terrestre'),
    ]
    STATUS_CHOICES = [
        ('aberta',  'Aberta'),
        ('fechada', 'Fechada'),
    ]
    DOC_CHOICES = ['passaporte', 'rg', 'cnh']

    name                 = models.CharField('Nome', max_length=300)
    list_type            = models.CharField('Tipo', max_length=20, choices=TYPE_CHOICES, default='aereo')
    category             = models.CharField('Categoria', max_length=100, default='Internacional')
    block_capacity       = models.PositiveIntegerField('Capacidade do bloqueio', default=0)
    # ESTA VIAGEM EXIGE VISTO? (25/09/2026) Quando sim, a lista ganha a coluna
    # VISTO — o mesmo selo do documento da viagem, olhando para o visto da
    # pessoa. A configuração é da LISTA, e não do roteiro, a pedido do Fred.
    #
    # O QUE SE EXIGE É O PAÍS, e não um cadastro de vistos (Fred, 25/09/2026:
    # *"um visto sempre tá atrelado a um país… o visto já nasce lá quando eu
    # vou lançar um documento pro passageiro"*). O visto da pessoa já é um
    # documento do cadastro dela, com o país emissor preenchido (`issued_by`
    # do tipo "Visto"); pedir aqui o MESMO texto de lugar que o documento
    # guarda é o que deixa a coluna comparar os dois. Um catálogo à parte era
    # um terceiro lugar para escrever o mesmo país.
    # `db_default`: um servidor com o código ANTIGO inserindo lista durante o
    # deploy não manda esta coluna — sem o padrão no BANCO, o INSERT quebra.
    requires_visa        = models.BooleanField('Exige visto', default=False, db_default=False)
    visa_country         = models.CharField('País do visto exigido', max_length=120,
                                            blank=True, default='', db_default='')
    total_accommodations = models.PositiveIntegerField('Total de acomodações', default=0)
    start_date           = models.DateField('Data de início', null=True, blank=True)
    end_date             = models.DateField('Data de término', null=True, blank=True)
    suppliers            = models.ManyToManyField(Supplier,       blank=True, related_name='passenger_lists', verbose_name='Fornecedores')
    additionals          = models.ManyToManyField(ListAdditional, blank=True, related_name='passenger_lists', verbose_name='Adicionais')
    # Roteiros de verdade (os criados na página Roteiros). O antigo trips.Roteiro
    # era um modelo legado só-nome; agora a lista aponta para itineraries.Itinerary.
    roteiros             = models.ManyToManyField('itineraries.Itinerary', blank=True, related_name='passenger_lists', verbose_name='Roteiros')
    required_documents   = models.JSONField('Documentos requeridos', default=list, blank=True)
    default_airport      = models.ForeignKey('config_api.Airport',       null=True, blank=True, on_delete=models.SET_NULL, related_name='default_lists', verbose_name='Aeroporto de saída padrão')
    # Aeroportos base da lista (o grupo pode sair de mais de um). Puxados do roteiro.
    # O `default_airport` acima segue como o primário (pré-preenche novos passageiros).
    default_airports     = models.ManyToManyField('config_api.Airport',  blank=True, related_name='base_lists', verbose_name='Aeroportos base')
    departure_country    = models.ForeignKey('config_api.ConfigCountry', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='País de saída')
    departure_state      = models.ForeignKey('config_api.ConfigState',   null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Estado de saída')
    departure_city       = models.ForeignKey('config_api.ConfigCity',    null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Cidade de saída')
    bus_map              = models.ForeignKey('config_api.BusMap',        null=True, blank=True, on_delete=models.SET_NULL, related_name='passenger_lists', verbose_name='Mapa de assentos de ônibus')
    status                    = models.CharField('Status', max_length=20, choices=STATUS_CHOICES, default='aberta', db_index=True)
    notes                     = models.TextField('Observações', blank=True)
    # LEGADO: e-mails soltos. A tela agora escolhe USUÁRIOS (notification_users);
    # o campo continua sendo respeitado pelo agendador para não perder o que já
    # estava cadastrado (ex.: alguém sem conta no sistema).
    notification_emails       = models.JSONField('E-mails de notificação (legado)', default=list, blank=True)
    # Quem recebe os avisos DESTA lista, além dos destinatários fixos globais.
    notification_users        = models.ManyToManyField(
        'auth.User', blank=True, related_name='+',
        verbose_name='Usuários que recebem os avisos desta lista')
    # Destinatário FIXO (global) que NÃO deve receber os avisos desta lista.
    # É o "desmarcar" da tela: a pessoa recebe de todas as listas, menos desta.
    notification_excluded_users = models.ManyToManyField(
        'auth.User', blank=True, related_name='+',
        verbose_name='Fixos que não recebem os avisos desta lista')
    revision                  = models.PositiveIntegerField('Revisão', default=1)
    created_at           = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at           = models.DateTimeField('Atualizado em', auto_now=True)

    # ── Lixeira (soft-delete) — nunca é removido de fato do banco ──
    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    class Meta:
        verbose_name        = 'Lista de Passageiros'
        verbose_name_plural = 'Listas de Passageiros'
        ordering            = ['-created_at']

    def __str__(self): return self.name

    @property
    def enrolled_count(self):
        # Passageiros na lixeira (soft-delete) não contam; bloqueios (passenger nulo) permanecem.
        return self.list_enrollments.exclude(passenger__is_deleted=True).count()

    @property
    def inventory_totals(self):
        """Capacidade e total de acomodações vindos da Disponibilidade dos roteiros
        vinculados (Valores › Disponibilidade), somando os bloqueios ativos:
        - block_capacity      = assentos do bloqueio aéreo (blocos kind='aereo');
        - total_accommodations = quartos + cabines (kind='terrestre' e 'navio').
        Retorna None quando nenhum bloco foi definido — aí valem os campos manuais
        legados (compatibilidade com listas antigas sem disponibilidade)."""
        air = acc = 0
        found = False
        for r in self.roteiros.all():
            for b in r.inventory_blocks.all():
                if not b.is_active:
                    continue
                found = True
                if b.kind == 'aereo':
                    air += b.quantity
                elif b.kind in ('terrestre', 'navio'):
                    acc += b.quantity
        if not found:
            return None
        return {'block_capacity': air, 'total_accommodations': acc}


class ListEnrollment(models.Model):
    STATUS_CHOICES = [
        ('confirmado', 'Confirmado'),
        ('pendente',   'Pendente'),
        ('reservado',  'Reservado'),
        ('cancelado',  'Cancelado'),
    ]

    passenger_list   = models.ForeignKey(PassengerList, on_delete=models.CASCADE, related_name='list_enrollments', verbose_name='Lista')
    passenger        = models.ForeignKey(Passenger, null=True, blank=True, on_delete=models.CASCADE, related_name='list_enrollments', verbose_name='Passageiro')
    agency           = models.ForeignKey('agencies.Agency', null=True, blank=True, on_delete=models.SET_NULL, related_name='list_enrollments', verbose_name='Agência')
    responsible_user = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='responsible_enrollments', verbose_name='Responsável')
    # Bloqueio de agência (sem passageiro definido)
    is_block         = models.BooleanField('É bloqueio', default=False)
    block_agency     = models.CharField('Agência (bloqueio)', max_length=200, blank=True)
    # Reserva que colocou esta pessoa (ou este lugar guardado) na lista. É o que
    # permite DESFAZER exatamente o que a reserva fez quando ela cai, sem tocar
    # em quem entrou por outro caminho — e o que faz o contrato nascido dela
    # consumir os lugares em vez de duplicá-los.
    reservation      = models.ForeignKey('reservations.Reservation', null=True, blank=True,
                                         on_delete=models.SET_NULL, related_name='enrollments',
                                         verbose_name='Reserva de origem')
    # De onde esta linha veio. Vazio = alguém a pôs aqui à mão. Quem organiza a
    # lista precisa saber o que chegou sozinho: uma linha que veio da reserva
    # muda quando a reserva/contrato muda, e cobrar o cadastro de quem a criou
    # não faz sentido. Diferente de `reservation`, esta marca NÃO se perde
    # quando a reserva vira contrato — é história, não vínculo.
    ORIGIN_CHOICES = [('', 'Manual'), ('reserva', 'Reserva'), ('contrato', 'Contrato')]
    origin           = models.CharField('Origem', max_length=10, choices=ORIGIN_CHOICES,
                                        blank=True, default='', db_index=True)
    is_provisional   = models.BooleanField('É provisório', default=False)
    # VAGA A COMPARTILHAR (25/09/2026). Num quarto que acomoda dois e tem uma
    # pessoa só, a segunda cama pode ser oferecida a quem viaja sozinho — e
    # isso precisa estar ESCRITO na lista, senão a vaga só existe na cabeça de
    # quem montou o quarto. A linha ocupa o lugar (o quarto deixa de ter vaga
    # livre) e diz, em letras, que está à espera de alguém; quando o nome
    # aparece, ela deixa de ser uma oferta e vira a pessoa (ver
    # `trips/views.py`, no vínculo do passageiro).
    #
    # É um campo próprio, e não um texto mágico em `block_agency`: aquele campo
    # guarda NOME (de agência ou de gente), e usá-lo como estado foi o que já
    # fez a coluna Agência mostrar "bb" — o nome de um passageiro.
    # Padrão no BANCO também: o container antigo do deploy insere sem esta coluna.
    a_compartilhar   = models.BooleanField('Vaga a compartilhar', default=False, db_default=False)
    accommodation    = models.CharField('Acomodação', max_length=200, blank=True)
    seat             = models.CharField('Assento', max_length=10, blank=True)
    enrollment_status  = models.CharField('Status', max_length=20, choices=STATUS_CHOICES, default='pendente', db_index=True)
    pending_until      = models.DateField('Pendente até', null=True, blank=True)
    pending_until_created_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Prazo definido por')
    pending_reason     = models.TextField('Motivo da pendência', blank=True)
    departure_airport  = models.ForeignKey('config_api.Airport', null=True, blank=True, on_delete=models.SET_NULL, related_name='enrollments', verbose_name='Aeroporto de saída')
    # Como a pessoa chega à viagem. São três caminhos diferentes, e a diferença
    # importa para quem organiza: no 'pickup' o ônibus DO GRUPO desvia/para na
    # cidade dela (ocupa assento desde lá e muda a rota); no 'bus' ela se vira
    # por conta própria até a cidade de saída; no 'plane' chega de avião.
    ORIGIN_MODE_CHOICES = [
        ('pickup', 'Embarca na rota do ônibus'),
        ('bus',    'Ônibus até a cidade de saída'),
        ('plane',  'Avião'),
    ]
    origin_mode    = models.CharField('Modo de origem', max_length=10, choices=ORIGIN_MODE_CHOICES, blank=True)
    origin_country = models.ForeignKey('config_api.ConfigCountry', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='País de origem')
    origin_state   = models.ForeignKey('config_api.ConfigState',   null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Estado de origem')
    origin_city    = models.ForeignKey('config_api.ConfigCity',    null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Cidade de origem')
    origin_airport = models.ForeignKey('config_api.Airport', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Aeroporto de origem')
    # Os rótulos são os do pop-up de passagem — a auditoria e o admin precisam
    # dizer o mesmo que a tela, senão o histórico fala de um estado que ninguém
    # reconhece. As CHAVES não mudam: são o que está gravado no banco.
    TICKET_STATUS = [
        ('nao_emitida',    'Sem bloqueio'),
        ('via_bloqueio',   'Bloqueio aéreo'),
        ('fora_bloqueio',  'Emitido no regular'),
    ]
    ticket_status            = models.CharField('Status da passagem', max_length=20, choices=TICKET_STATUS, default='nao_emitida')
    connection_ticket_status = models.CharField('Status da passagem de conexão', max_length=20, choices=TICKET_STATUS, default='nao_emitida')
    selected_passport  = models.ForeignKey('passengers.PassengerDocument', null=True, blank=True, on_delete=models.SET_NULL, related_name='selected_for_enrollments', verbose_name='Passaporte selecionado para a viagem')
    # O VISTO DESTA PESSOA NESTA VIAGEM — o mesmo desenho do passaporte: um
    # documento do cadastro dela (`doc_type='visa'`) escolhido para esta lista.
    selected_visa      = models.ForeignKey('passengers.PassengerDocument', null=True, blank=True,
                                           on_delete=models.SET_NULL, related_name='selected_visa_for_enrollments',
                                           verbose_name='Visto selecionado para a viagem')
    # SÓ ELA PRECISA. Há viagem em que o visto é de um passageiro só — o
    # estrangeiro do grupo, por exemplo. Ligar aqui faz a coluna cobrar o visto
    # DELA sem obrigar a lista inteira (pedido do Fred, 25/09/2026).
    requires_visa      = models.BooleanField('Precisa de visto nesta viagem', default=False, db_default=False)
    additionals        = models.ManyToManyField(ListAdditional, blank=True, related_name='enrollments', verbose_name='Adicionais')
    crew_roles         = models.ManyToManyField(CrewRole,       blank=True, related_name='enrollments', verbose_name='Funções da equipe técnica')
    order_in_list      = models.PositiveIntegerField('Ordem', default=0)
    enrolled_at        = models.DateTimeField('Adicionado em', auto_now_add=True)
    notes              = models.TextField('Observações', blank=True)

    class Meta:
        unique_together     = ['passenger_list', 'passenger']
        verbose_name        = 'Passageiro na lista'
        verbose_name_plural = 'Passageiros na lista'
        ordering            = ['order_in_list', 'enrolled_at']

    def __str__(self): return f'{self.passenger} → {self.passenger_list}'

    def save(self, *args, **kwargs):
        """NUMA LISTA AÉREA, O PASSAGEIRO NASCE COM BLOQUEIO AÉREO.

        É o caso normal: o grupo viaja no bloco que a operadora comprou, e a
        exceção — quem comprou por fora, quem ainda não tem passagem — é que
        merece um clique. O padrão do campo (`nao_emitida`, "Sem bloqueio")
        obrigava a abrir o pop-up de passagem de cada pessoa para dizer o que
        já se sabia da lista inteira.

        Fica no `save` porque passageiro entra na lista por SEIS portas — a
        tela, o CSV, o bloqueio, o contrato e duas da reserva — e a regra
        precisa ser a mesma em todas: seis chamadas seriam cinco chances de
        esquecer. Só vale na CRIAÇÃO e só se ninguém pediu outra coisa; depois
        disso quem manda é o pop-up, inclusive para voltar a "Sem bloqueio".

        A conexão continua em "Sem bloqueio": o bloqueio é do trecho que a
        operadora comprou em bloco, e o voo de conexão é bilhete à parte.
        """
        entrando = self._state.adding
        if entrando and self.ticket_status == 'nao_emitida':
            lista = self.passenger_list if self.passenger_list_id else None
            if lista is not None and lista.list_type == 'aereo':
                self.ticket_status = 'via_bloqueio'
        # Escolher ANTES de gravar: entra na mesma ida ao banco, sem um UPDATE
        # extra logo depois de o passageiro entrar na lista.
        if entrando:
            self.escolher_documento_da_viagem()
            self.escolher_visto_da_viagem()
        super().save(*args, **kwargs)
        if entrando:
            self._promover_rascunho()

    def documento_sugerido(self, documentos=None):
        """O documento que ESTA viagem usaria para esta pessoa (ou `None`).

        Não grava e não decide sozinho quando já há escolha — ver
        `trips/documentos.py`, que é onde a regra mora.

        `documentos` existe para quem já tem a lista na mão (a listagem da tela
        pré-carrega os documentos de todo mundo de uma vez): sem ele, desenhar
        uma lista de quarenta custaria quarenta idas ao banco.
        """
        if self.selected_passport_id or self.passenger_id is None:
            return None
        from .documentos import escolher_documento
        lista = self.passenger_list if self.passenger_list_id else None
        return escolher_documento(
            self.passenger.documents.all() if documentos is None else documentos,
            getattr(lista, 'category', ''),
            getattr(lista, 'start_date', None),
        )

    def visto_sugerido(self, documentos=None):
        """O visto que ESTA viagem usaria para esta pessoa (ou `None`).

        Só existe quando a viagem diz DE QUE PAÍS é o visto — ver
        `trips/documentos.py::escolher_visto`, que é onde a regra mora.
        """
        if self.selected_visa_id or self.passenger_id is None:
            return None
        lista = self.passenger_list if self.passenger_list_id else None
        if lista is None or not (lista.requires_visa or self.requires_visa):
            return None
        from .documentos import escolher_visto
        return escolher_visto(
            self.passenger.documents.all() if documentos is None else documentos,
            getattr(lista, 'visa_country', ''),
            getattr(lista, 'start_date', None),
        )

    def escolher_visto_da_viagem(self, salvar=False):
        """O VISTO QUE ESTA PESSOA VAI LEVAR — escolhido sozinho.

        Pedido do Fred (25/09/2026): *"quando eu defino que o visto é uruguaio,
        ele entra na lista e automaticamente já seleciona esse documento da
        pessoa, igual que tem com os documentos"*. Quem já tem escolha não é
        tocado, pelo mesmo motivo do documento da viagem.
        """
        escolhido = self.visto_sugerido()
        if escolhido is None:
            return False
        self.selected_visa = escolhido
        if salvar:
            self.save(update_fields=['selected_visa'])
        return True

    def escolher_documento_da_viagem(self, salvar=False):
        """O DOCUMENTO QUE ESTA PESSOA VAI LEVAR — escolhido sozinho.

        A escolha é óbvia quase sempre (internacional pede passaporte, nacional
        aceita identidade com foto) e ficava em branco até alguém abrir a ficha
        de cada passageiro e marcar. Numa lista de quarenta, quarenta vezes.

        Quem JÁ TEM escolha não é tocado — nem ao entrar, nem quando um
        documento novo aparece depois: trocar sozinho mandaria a pessoa ao
        aeroporto com um documento que ela não separou.
        """
        escolhido = self.documento_sugerido()
        if escolhido is None:
            return False
        self.selected_passport = escolhido
        if salvar:
            self.save(update_fields=['selected_passport'])
        return True

    def _promover_rascunho(self):
        """QUEM ENTRA NUMA VIAGEM NÃO É MAIS RASCUNHO.

        O cadastro nasce como rascunho no salvamento automático da ficha — às
        vezes sem nome, só com o que já foi digitado — e rascunho fica fora das
        buscas, porque é cadastro pela metade atrapalhando a tela de trabalho.

        Só que pôr a pessoa numa lista de passageiros é a prova de que ela não é
        mais um começo de cadastro: alguém a colocou numa viagem. Sem esta
        promoção, ela some do seletor (inclusive para quem acabou de adicioná-la)
        e reaparece só na aba "Rascunhos" da página de Passageiros — o "acho lá e
        não acho aqui" que motivou isto.

        Não mexe em mais nada da ficha: o que falta preencher continua faltando,
        e as pendências do documento seguem apontando o que falta.
        """
        p = self.passenger
        if p is not None and p.status == 'rascunho':
            p.status = 'active'
            p.save(update_fields=['status'])


class Room(models.Model):
    passenger_list = models.ForeignKey(PassengerList, on_delete=models.CASCADE, related_name='rooms', verbose_name='Lista')
    name           = models.CharField('Nome', max_length=200)
    created_at     = models.DateTimeField('Criado em', auto_now_add=True)
    # Confirma que o casal do mesmo sexo está correto (ex: casal gay/lésbico)
    # — o aviso "Mesmo sexo" continua visível, mas marcado como já revisado.
    same_sex_ack   = models.BooleanField('Casal mesmo sexo confirmado', default=False)

    class Meta:
        unique_together     = ['passenger_list', 'name']
        verbose_name        = 'Acomodação'
        verbose_name_plural = 'Acomodações'
        ordering            = ['name']

    def __str__(self): return f'{self.name} ({self.passenger_list})'


class ListTask(models.Model):
    passenger_list = models.ForeignKey(PassengerList, on_delete=models.CASCADE, related_name='tasks', verbose_name='Lista')
    title          = models.CharField('Tarefa', max_length=300)
    due_date       = models.DateField('Prazo', null=True, blank=True)
    created_by     = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name='Criado por')
    done           = models.BooleanField('Concluída', default=False)
    created_at     = models.DateTimeField('Criado em', auto_now_add=True)

    class Meta:
        verbose_name        = 'Tarefa da lista'
        verbose_name_plural = 'Tarefas da lista'
        ordering            = ['due_date', 'created_at']

    def __str__(self): return f'{self.title} ({self.passenger_list})'
