"""UM CPF, UM CADASTRO — a limpeza do que já está no banco.

Pedido do Fred (24/09/2026): *"esses CPFs repetidos… tu vai excluir o CPF que
está na lixeira e só vai deixar o cadastro ativo, e daí botar a regra de fato
na migração — e isso também tem que funcionar no servidor real de deploy"*.

A porta do cadastro já recusa criar repetido (`PassengerSerializer`), mas isso
não limpa o que entrou antes dela nem obriga quem escreve por fora (a
importação de planilha escreve direto no model). A trava de verdade é um
ÍNDICE ÚNICO no banco — e um índice único não nasce em cima de dado sujo: é
preciso resolver as repetições primeiro, e resolver SEM apagar cadastro de
gente por conta própria.

A ordem das decisões, da mais óbvia para a mais delicada:

1. **A LIXEIRA PERDE.** Repetido em que um está excluído e o outro não: o
   excluído some de vez. É a regra que o Fred deu, e é segura — ele já estava
   fora do sistema, e o que restar é a ficha que as pessoas usam.
2. **Só na lixeira: fica o mais recente.** Dois excluídos com o mesmo CPF não
   disputam nada; guardar os dois é guardar o mesmo lixo duas vezes.
3. **Entre VIVOS, ganha quem tem história.** Quando um dos cadastros não tem
   NADA apontando para ele (nenhuma viagem, contrato, documento, reserva), ele
   não é um cadastro — é uma sobra de digitação com o documento de outra
   pessoa. Some. Sem história em nenhum, fica o mais antigo (o primeiro
   cadastro é o que os outros repetiram).
4. **Dois com história, PARA TUDO.** Aí não há resposta automática: as duas
   fichas têm viagem, contrato ou documento, e escolher por conta própria é
   apagar trabalho de alguém. A migração para e diz QUAIS são, para serem
   mescladas na tela (o sistema já tem o "mesclar duplicados"). É melhor um
   deploy que para com instrução do que um banco com duas fichas da mesma
   pessoa.

O CPF também é CANONIZADO aqui: o campo guarda o que foi digitado, e o mesmo
documento está no banco como "069.309.480-04" e como "06930948004" — duas
formas que um índice único jamais veria como iguais. Uma forma só (a pontuada,
que é a que a tela escreve) e o índice passa a valer. Quem grava daqui para a
frente canoniza no `Passenger.save()`.
"""
import re
from collections import namedtuple


def digitos(cpf):
    return re.sub(r'\D', '', cpf or '')


def canonico(cpf):
    """A forma única de escrever um CPF: 000.000.000-00.

    O que não tem 11 dígitos volta como está (só sem espaço nas pontas): pode
    ser documento estrangeiro, cadastro pela metade ou lixo antigo — e inventar
    um formato para isso seria estragar o dado em vez de arrumá-lo.
    """
    d = digitos(cpf)
    if len(d) != 11:
        return (cpf or '').strip()
    return f'{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}'


def _tem_historia(p):
    """Alguma coisa no sistema aponta para este cadastro?

    Percorre TODAS as relações que chegam nele — inclusive as escondidas
    (`related_name='+'`), que o Django não lista em `related_objects` e que
    guardam justamente o que ninguém navega a partir do passageiro. Perguntar
    só pelas visíveis diria "sem história" para quem tem contrato.
    """
    for rel in p._meta.get_fields(include_hidden=True):
        if not (rel.auto_created and not rel.concrete):
            continue
        # A TABELA DO MEIO de um M2M não é história. `agencies` e
        # `special_needs` são ETIQUETAS do cadastro (a pessoa é cliente de tal
        # agência, tem tal necessidade especial) — contá-las faria toda ficha
        # etiquetada parecer ter histórico e viraria impasse à toa. O que
        # importa do outro lado (estar num opcional de contrato, por exemplo)
        # chega pela relação de verdade (`contract_optionals`), não pela tabela
        # auto-criada.
        if getattr(rel.related_model._meta, 'auto_created', False):
            continue
        nome = rel.get_accessor_name()
        if not nome:
            continue
        valor = getattr(p, nome, None)
        if valor is None:
            continue
        if hasattr(valor, 'exists'):
            if valor.exists():
                return True
        else:
            return True     # um-para-um preenchido
    return False


class CpfsQueSoUmaPessoaResolve(Exception):
    """Duas fichas com o mesmo CPF e as duas com história."""


# O mínimo que a decisão precisa saber de cada ficha — é o que permite testar a
# regra sem banco (e sem esbarrar no índice único, que existe justamente para
# impedir de criar a repetição).
Ficha = namedtuple('Ficha', 'pk is_deleted historia')


def canonizar(Passenger):
    """Escreve todos os CPFs na mesma forma. Devolve quantos mudaram."""
    mudou = 0
    for p in Passenger.objects.exclude(cpf='').only('id', 'cpf').iterator():
        novo = canonico(p.cpf)
        if novo != p.cpf:
            Passenger.objects.filter(pk=p.pk).update(cpf=novo)
            mudou += 1
    return mudou


def grupos_repetidos(Passenger):
    """{cpf: [fichas]} — só os CPFs que aparecem mais de uma vez.

    Cada ficha é o mínimo que a decisão precisa: `(pk, is_deleted, historia)`.
    Rascunho fica de fora: é cadastro pela metade, privado de quem começou, e
    costuma ser a própria pessoa tentando de novo.
    """
    grupos = {}
    for p in Passenger.objects.exclude(cpf='').exclude(status='rascunho').order_by('id'):
        grupos.setdefault(canonico(p.cpf), []).append(p)
    return {
        cpf: [Ficha(p.pk, p.is_deleted, _tem_historia(p)) for p in ps]
        for cpf, ps in grupos.items() if len(ps) > 1
    }


def decidir(grupos):
    """QUEM FICA E QUEM SOME — a conta, sem banco (ver o cabeçalho).

    Devolve `(apagar, impasses)`: `apagar` é [(cpf, pk, motivo)] e `impasses`
    é [(cpf, [pks])] — as repetições que só uma pessoa resolve.
    """
    apagar, impasses = [], []
    for cpf, fichas in grupos.items():
        vivos = [f for f in fichas if not f.is_deleted]
        mortos = [f for f in fichas if f.is_deleted]

        # 1 e 2 — a lixeira nunca ganha de um vivo; entre mortos, fica o último.
        sobra_morta = [] if vivos else mortos[-1:]
        for f in mortos:
            if f not in sobra_morta:
                apagar.append((cpf, f.pk, 'estava na lixeira'))

        if len(vivos) <= 1:
            continue

        # 3 — entre vivos, ganha quem tem história.
        com_historia = [f for f in vivos if f.historia]
        if len(com_historia) > 1:
            impasses.append((cpf, [f.pk for f in com_historia]))
            continue
        fica = com_historia[0] if com_historia else vivos[0]   # sem história: o mais antigo
        for f in vivos:
            if f.pk != fica.pk:
                apagar.append((cpf, f.pk, f'cadastro sem histórico, repetido de #{fica.pk}'))
    return apagar, impasses


def limpar(Passenger, escrever=print):
    """Resolve as repetições no banco. Devolve o que foi apagado."""
    apagar, impasses = decidir(grupos_repetidos(Passenger))
    if impasses:
        linhas = '\n'.join(f'  · CPF {c}: fichas #{", #".join(str(i) for i in ids)}' for c, ids in impasses)
        raise CpfsQueSoUmaPessoaResolve(
            'Há CPFs repetidos entre cadastros que TÊM histórico (viagens, contratos '
            'ou documentos) — e escolher qual fica é apagar trabalho de alguém.\n'
            f'{linhas}\n'
            'Junte cada par pela tela de Passageiros ("mesclar duplicados") e rode a '
            'migração de novo.')
    for cpf, pk, motivo in apagar:
        escrever(f'  · CPF {cpf}: apagado o passageiro #{pk} ({motivo})')
        Passenger.objects.filter(pk=pk).delete()
    return apagar
