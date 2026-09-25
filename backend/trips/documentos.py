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

#: O VISTO não é documento de identidade: ele não leva ninguém a lugar nenhum
#: sozinho, e tem coluna e escolha próprias na lista (ver `escolher_visto`).
#: Por isso ele fica fora da lista "Documento para a viagem" — aparecendo nas
#: duas, a mesma linha se repetia na tela, uma delas marcada como "não serve".
VISTO = 'visa'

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


def documentos_de_identidade(documentos):
    """Os documentos que disputam a vaga de "documento da viagem" — todos menos
    o visto, que tem lugar próprio."""
    return [d for d in documentos if d.doc_type != VISTO]


def _pais(texto):
    """País comparável: sem acento, sem caixa, sem sobra. Não adivinha sinônimo
    ("EUA" não vira "Estados Unidos") — chutar ali seria dar por resolvido um
    visto que ninguém conferiu. Espelho de `utils/paisDoVisto.js`, no front."""
    import unicodedata
    cru = unicodedata.normalize('NFD', str(texto or ''))
    return ''.join(c for c in cru if unicodedata.category(c) != 'Mn').strip().lower()


def escolher_visto(documentos, pais_exigido, data_da_viagem=None):
    """O VISTO QUE ESTA VIAGEM USARIA para esta pessoa, ou `None`.

    Esta escolha já foi "não existe": enquanto o visto vinha de um catálogo, a
    viagem sabia o NOME do visto e a pessoa tinha vistos de países diferentes na
    ficha — adivinhar qual valia era mandar alguém embarcar com o errado.

    Com o visto atrelado ao PAÍS (Fred, 25/09/2026), a pergunta virou a mesma do
    passaporte: *a pessoa tem visto DESTE país?* Se tem, é esse — e ele entra
    sozinho, como o documento da viagem entra. As três regras de lá valem aqui
    igual: escolher não é trocar, o que não foi conferido não vale, e o vencido
    fica por último mas fica (a tela precisa mostrar QUAL visto está vencido, e
    não o mesmo ✕ de quem não tem visto nenhum).

    SEM PAÍS EXIGIDO não há escolha: a lista só sabe que a viagem pede visto, e
    entre três vistos de países diferentes qualquer palpite é um palpite.
    """
    alvo = _pais(pais_exigido)
    if not alvo:
        return None
    candidatos = [d for d in documentos
                  if d.doc_type == VISTO and _conferido(d) and _pais(getattr(d, 'issued_by', '')) == alvo]
    if not candidatos:
        return None
    return sorted(candidatos,
                  key=lambda d: (0 if _vale_na_viagem(d, data_da_viagem) else 1, -(d.id or 0)))[0]


def escolher_documento(documentos, categoria, data_da_viagem=None):
    """O documento que esta viagem usaria, ou `None` se nenhum serve.

    `documentos` é qualquer iterável de `PassengerDocument` (a lista já
    carregada serve — esta função não vai ao banco).
    """
    servem = tipos_que_servem(categoria)
    candidatos = [d for d in documentos_de_identidade(documentos)
                  if d.doc_type in servem and _conferido(d)]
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
