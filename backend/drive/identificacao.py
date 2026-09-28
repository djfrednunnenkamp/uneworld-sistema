"""A PORTA DO MATERIAL DO GUIA: quem diz quem é, e o sistema confere.

O combo pré-viagem é a pasta mais pesada que o sistema manda para fora:
passaporte, visto e aéreo de quarenta pessoas num endereço que abre sem login.
Até aqui, quem tivesse o endereço abria — e endereço viaja no WhatsApp, é
encaminhado por engano, fica no histórico do aparelho emprestado.

A senha ajudou, mas ela é opcional e é *uma coisa que se sabe*: ela mesma
viaja junto com o link na mesma conversa. Por isso, no material do guia, a
porta passou a pedir algo que a pessoa **é**, e não só algo que ela sabe: o
CPF e a data de nascimento, conferidos contra o cadastro do GUIA daquela
viagem (Fred, 26/09/2026). Isso vale mesmo quando não há senha nenhuma.

O QUE ISTO É E O QUE NÃO É. Não é identidade forte: quem tem o CPF e a data de
nascimento do guia passa. É o suficiente para o que se quer — que o link
encaminhado por engano, ou vazado numa conversa, não abra sozinho na mão de
quem não faz parte da viagem. Quem já tinha os dados do guia em mãos tinha
muito mais que o link.

CONTRA O CADASTRO VIVO, e não contra uma cópia congelada no link: se o guia da
viagem mudar, quem abre muda junto. Uma cópia feita no dia em que o combo foi
gerado deixaria o guia novo do lado de fora, e o antigo com a chave.
"""


def _digitos(texto):
    return ''.join(c for c in str(texto or '') if c.isdigit())


def _data(valor):
    """A data digitada, em `date` — aceita 'AAAA-MM-DD' e 'DD/MM/AAAA'.

    Duas formas porque a porta é pública: quem a preenche pode ser um campo de
    data do navegador (que manda a primeira) ou alguém digitando à mão no
    celular (que escreve a segunda).
    """
    from datetime import date, datetime
    if isinstance(valor, date):
        return valor
    texto = str(valor or '').strip()
    for forma in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(texto, forma).date()
        except ValueError:
            continue
    return None


def quem_pode_abrir(lista):
    """Os guias da lista, se cada um CONSEGUE passar pela porta, e por onde falar com ele.

    Quem não tem CPF ou data de nascimento no cadastro não tem como se
    identificar — e é melhor dizer isso na hora de gerar o combo do que
    descobrir pelo guia batendo na porta fechada no aeroporto. Por isso esta
    função devolve também o que falta em cada um.

    O e-mail e o celular vêm junto porque a tela que gera o combo é a mesma
    que o manda: com eles, "mandar para o guia" é um clique em vez de ir
    procurar o endereço na ficha e copiar à mão — que é onde se erra uma letra
    e o material não chega. Só a operadora vê esta resposta.
    """
    from trips.guias import guias_da_lista
    saida = []
    for p in guias_da_lista(lista):
        falta = []
        if len(_digitos(p.cpf)) != 11:
            falta.append('CPF')
        if not p.birth_date:
            falta.append('data de nascimento')
        saida.append({
            'nome': p.full_name,
            'abre': not falta,
            'falta': falta,
            'email': (p.email or '').strip(),
            # Celular primeiro: é por onde ele atende (a mesma régua da capa
            # do voucher).
            'celular': (p.mobile or p.phone1 or '').strip(),
        })
    return saida


def confere(lista, cpf, nascimento):
    """O guia desta lista que bate com o CPF e a data de nascimento — ou None.

    O CPF é comparado só pelos DÍGITOS: o cadastro guarda '000.000.000-00' e
    quem digita no celular raramente põe ponto. Um cadastro sem CPF de 11
    dígitos ou sem data de nascimento nunca casa — inclusive com um pedido que
    venha vazio, que de outro modo "bateria" com o cadastro incompleto e
    abriria a porta para qualquer um.
    """
    digitados = _digitos(cpf)
    data = _data(nascimento)
    if len(digitados) != 11 or data is None:
        return None
    from trips.guias import guias_da_lista
    for p in guias_da_lista(lista):
        if _digitos(p.cpf) == digitados and p.birth_date == data:
            return p
    return None
