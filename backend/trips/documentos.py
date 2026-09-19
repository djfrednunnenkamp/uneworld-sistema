"""QUAL DOCUMENTO A PESSOA VAI LEVAR NESTA VIAGEM.

A escolha era manual, uma pessoa de cada vez, e ficava em branco até alguém
lembrar — numa lista de quarenta, lembrar de quarenta. Mas a escolha é óbvia na
maioria esmagadora dos casos, e o que a torna óbvia é a CATEGORIA da viagem:

  · internacional pede PASSAPORTE — e, entre os que a pessoa tem, o brasileiro
    é o que ela vai usar (o segundo passaporte existe para dupla cidadania, e
    quem viaja com ele sabe disso e troca na mão);
  · nacional aceita qualquer documento COM FOTO: RG, CNH, e o passaporte
    também serve (é documento de identidade com foto como os outros).

Três regras que decidem o resto, e que estão aqui porque valem em toda porta
por onde alguém entra numa lista:

  1. ESCOLHER NÃO É TROCAR. Uma vez que a viagem tem um documento escolhido —
     por esta regra ou pela mão de alguém — cadastrar outro passaporte não muda
     nada. Quem cadastra um segundo documento raramente quer trocar o da
     viagem, e a troca silenciosa mandaria a pessoa para o aeroporto com um
     documento que ela não separou.
  2. O QUE NÃO FOI CONFERIDO NÃO VALE SOZINHO. Documento que o próprio cliente
     mandou pelo link nasce "aguardando conferência", e o sistema inteiro trata
     isso como "ainda não vale" — escolher um desses seria dar por resolvido o
     que ninguém olhou. Ele entra assim que for conferido.
  3. VENCIDO FICA POR ÚLTIMO — mas fica. Entre dois passaportes, o válido
     ganha do vencido, sempre e antes de qualquer outro critério. Quando o
     vencido é o ÚNICO que existe, ele é escolhido assim mesmo.

     Esta regra já foi "vencido não serve, e a viagem fica sem escolha". O
     problema é o que a tela dizia depois: o mesmo X vermelho de quem não tem
     documento nenhum. São dois problemas diferentes e com ações diferentes —
     "esta pessoa precisa tirar um passaporte" e "esta pessoa precisa RENOVAR o
     passaporte que tem" —, e quem olhava a lista ia pedir um documento que já
     estava lá. Escolhendo-o, a tela passa a mostrar QUAL documento é e que ele
     está vencido (selo âmbar com ampulheta), que é a informação que faz alguém
     agir.
"""

#: O documento de viagem internacional.
PASSAPORTE = 'passport'

#: O que vale como identidade COM FOTO numa viagem nacional, na ordem em que
#: seriam escolhidos. O passaporte entra (quem só tem passaporte não fica sem
#: documento numa viagem interna) e as carteiras de classe também — a OAB, o
#: CREA e as outras valem como identidade civil em todo o país, e é comum ser a
#: única com foto que a pessoa carrega.
COM_FOTO = (PASSAPORTE, 'rg', 'cnh', 'prof_card', 'rne', 'work_permit')

#: Como a categoria da viagem chega (texto, vindo do roteiro).
INTERNACIONAL = 'internacional'


def _brasileiro(doc):
    """O emissor diz Brasil? (no passaporte, `issued_by` é o país emissor)."""
    emissor = (getattr(doc, 'issued_by', '') or '').strip().lower()
    return emissor.startswith('bras') or emissor in ('br', 'bra')


def _conferido(doc):
    """`pending` é o que o cliente mandou e ninguém olhou ainda."""
    return (getattr(doc, 'review_status', '') or '') != 'pending'


def _vale_na_viagem(doc, ate):
    """Vencido antes da viagem não serve. Sem data de validade, serve — RG
    antigo não tem validade, e recusá-lo deixaria gente sem documento."""
    validade = getattr(doc, 'expiry_date', None)
    return not (ate and validade and validade < ate)


def tipos_que_servem(categoria):
    """Os `doc_type` que valem para esta categoria de viagem."""
    ehInternacional = (categoria or '').strip().lower().startswith(INTERNACIONAL)
    return (PASSAPORTE,) if ehInternacional else COM_FOTO


def escolher_documento(documentos, categoria, data_da_viagem=None):
    """O documento que esta viagem usaria, ou `None` se nenhum serve.

    `documentos` é qualquer iterável de `PassengerDocument` (a lista já
    carregada serve — esta função não vai ao banco).
    """
    servem = tipos_que_servem(categoria)
    candidatos = [d for d in documentos if d.doc_type in servem and _conferido(d)]
    if not candidatos:
        return None

    def ordem(doc):
        # A VALIDADE VEM PRIMEIRO, e na frente de tudo: um passaporte italiano
        # válido é melhor que um brasileiro vencido — o vencido não embarca
        # ninguém, e é essa a única pergunta que importa antes das outras.
        # Depois o brasileiro (o passaporte que a pessoa realmente usa); o tipo
        # na ordem em que `servem` os lista (passaporte antes de RG antes de CNH
        # numa viagem nacional); e, empatando, o mais novo — que é o de validade
        # mais longa nos casos que importam.
        return (0 if _vale_na_viagem(doc, data_da_viagem) else 1,
                0 if _brasileiro(doc) else 1,
                servem.index(doc.doc_type),
                -(doc.id or 0))

    return sorted(candidatos, key=ordem)[0]
