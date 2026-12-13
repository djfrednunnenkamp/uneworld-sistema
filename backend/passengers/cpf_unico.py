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

╔══════════════════════════════════════════════════════════════════════════╗
║  SÓ SE APAGA DE VEZ QUEM JÁ ESTÁ NA LIXEIRA. Sem exceção.                ║
╚══════════════════════════════════════════════════════════════════════════╝

Esta é a exigência do Fred, em letras maiúsculas porque é a que não pode ser
afrouxada por conveniência (*"é crucial que essa migração só apague pessoas
que já estiverem na lixeira; se não estiver na lixeira, ela não vai apagar —
isso eu preciso que tu garanta 100%"*). Cadastro VIVO nunca some numa
migração: quem apaga cadastro de gente é gente, pela tela. A garantia não é
só de intenção — `_apagar_de_vez` confere no banco, linha por linha, e
ESTOURA se alguém tentar apagar quem não está na lixeira (`apagar_o_vivo`).

A ordem das decisões, da mais óbvia para a mais delicada:

1. **A LIXEIRA PERDE.** Repetido em que um está excluído e o outro não: o
   excluído some de vez. É a regra que o Fred deu, e é segura — ele já estava
   fora do sistema, e o que restar é a ficha que as pessoas usam.
2. **Só na lixeira: fica o mais recente.** Dois excluídos com o mesmo CPF não
   disputam nada; guardar os dois é guardar o mesmo lixo duas vezes.
3. **Entre VIVOS, o repetido SEM HISTÓRIA vai PARA A LIXEIRA — não some.**
   Quando um dos cadastros não tem NADA apontando para ele (nenhuma viagem,
   contrato, documento, reserva), ele não é um cadastro: é uma sobra de
   digitação com o documento de outra pessoa. Ele sai da lista pelo mesmo
   caminho que a tela usa — a lixeira —, e dá para trazer de volta. Como o
   índice único ignora quem está na lixeira, isso já resolve a repetição.
   Sem história em nenhum, o mais antigo fica (o primeiro cadastro é o que os
   outros repetiram) e os demais vão para a lixeira.
4. **Dois com história, ninguém decide sozinho.** Aí não há resposta
   automática: as duas fichas têm viagem, contrato ou documento, e mandar uma
   para a lixeira é esconder trabalho de alguém. Elas ficam como estão, e quem
   resolve é uma pessoa, pela tela ("mesclar duplicados").

   ╔══════════════════════════════════════════════════════════════════════╗
   ║  O QUE ESPERA POR GENTE NÃO DERRUBA O SERVIDOR.                      ║
   ╚══════════════════════════════════════════════════════════════════════╝

   Esta regra nasceu de um deploy real (25/09/2026): a migração ESTOURAVA no
   impasse, o `migrate` morria, e o `entrypoint.sh` (que roda com `set -e`)
   levava o container junto — o sistema inteiro ficou fora do ar por causa de
   dois cadastros repetidos. O erro de projeto foi trocar uma melhoria de
   integridade pela disponibilidade de tudo: o banco viveu anos sem esse
   índice, e nenhuma hora a mais sem ele justifica o site fechado.

   Hoje a migração limpa o que dá, ANOTA o que sobrou e **deixa o índice para
   depois** — o sistema sobe. Quem termina o serviço é
   `python manage.py travar_cpf_unico`, rodado por uma pessoa depois de
   mesclar as fichas; é lá que o impasse estoura, porque lá tem alguém
   olhando.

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
    """QUEM FICA, QUEM VAI PARA A LIXEIRA E QUEM SOME — a conta, sem banco.

    Devolve `(apagar, arquivar, impasses)`:
      · `apagar`   [(cpf, pk, motivo)] — **só quem JÁ ESTÁ na lixeira**;
      · `arquivar` [(cpf, pk, motivo)] — vivos que VÃO para a lixeira (some da
        lista, mas volta com um clique em "Restaurar");
      · `impasses` [(cpf, [pks])] — as repetições que só uma pessoa resolve.
    """
    apagar, arquivar, impasses = [], [], []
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

        # 3 — entre vivos, o repetido sem história vai para a LIXEIRA.
        com_historia = [f for f in vivos if f.historia]
        if len(com_historia) > 1:
            impasses.append((cpf, [f.pk for f in com_historia]))
            continue
        fica = com_historia[0] if com_historia else vivos[0]   # sem história: o mais antigo
        for f in vivos:
            if f.pk != fica.pk:
                arquivar.append((cpf, f.pk, f'cadastro sem histórico, repetido de #{fica.pk}'))
    return apagar, arquivar, impasses


class TentouApagarUmVivo(Exception):
    """A trava desta migração: cadastro vivo não some por conta dela."""


def _apagar_de_vez(Passenger, pk):
    """Apaga — CONFERINDO NO BANCO que a pessoa está mesmo na lixeira.

    A conferência é aqui, e não só em quem decide, de propósito: é o último
    ponto antes do `DELETE`, e é o único lugar em que a promessa ("só apaga
    quem já está na lixeira") pode ser quebrada. Se um dia a conta lá em cima
    errar, isto estoura a migração em vez de apagar o cadastro de alguém.
    """
    apagados = Passenger.objects.filter(pk=pk, is_deleted=True).delete()[0]
    if not apagados:
        if Passenger.objects.filter(pk=pk).exists():
            raise TentouApagarUmVivo(
                f'Passageiro #{pk} NÃO está na lixeira — esta migração não apaga '
                'cadastro vivo. Nada foi apagado.')
    return apagados


def recado_do_impasse(impasses):
    """O texto que explica o que sobrou e o que fazer — um só, usado pela
    migração (que avisa e segue) e pelo comando (que estoura com ele)."""
    linhas = '\n'.join(f'  · CPF {c}: fichas #{", #".join(str(i) for i in ids)}' for c, ids in impasses)
    return (
        'Há CPFs repetidos entre cadastros que TÊM histórico (viagens, contratos '
        'ou documentos) — e escolher qual fica é apagar trabalho de alguém.\n'
        f'{linhas}\n'
        'Junte cada par pela tela de Passageiros ("mesclar duplicados") e rode '
        '`python manage.py travar_cpf_unico --aplicar`.')


def repetidos_que_sobraram(Passenger):
    """Os CPFs que AINDA violariam o índice único, exatamente com a conta dele:
    fora da lixeira, fora do rascunho, CPF preenchido.

    É a pergunta que se faz ANTES de criar o índice — perguntar ao banco é mais
    barato que descobrir pelo `IntegrityError` no meio de um deploy."""
    por_cpf = {}
    for p in (Passenger.objects.exclude(cpf='')
              .exclude(status='rascunho').filter(is_deleted=False)
              .only('id', 'cpf').order_by('id')):
        # O índice compara o CPF COMO ESTÁ GRAVADO — por isso aqui também.
        por_cpf.setdefault(p.cpf, []).append(p.pk)
    return [(cpf, pks) for cpf, pks in por_cpf.items() if len(pks) > 1]


def limpar(Passenger, escrever=print, parar_no_impasse=True):
    """Resolve as repetições no banco. Devolve (apagados, arquivados, impasses).

    `parar_no_impasse` estoura quando sobra o que só uma pessoa resolve — é o
    que o COMANDO quer (tem gente olhando). A MIGRAÇÃO passa `False`: ela avisa
    e segue, porque um deploy que morre deixa o sistema inteiro fora do ar.
    """
    from django.utils import timezone

    apagar, arquivar, impasses = decidir(grupos_repetidos(Passenger))
    if impasses and parar_no_impasse:
        raise CpfsQueSoUmaPessoaResolve(recado_do_impasse(impasses))
    for cpf, pk, motivo in apagar:
        escrever(f'  · CPF {cpf}: apagado de vez o passageiro #{pk} ({motivo})')
        _apagar_de_vez(Passenger, pk)
    for cpf, pk, motivo in arquivar:
        escrever(f'  · CPF {cpf}: passageiro #{pk} foi para a LIXEIRA ({motivo}) '
                 '— dá para restaurar pela aba "Excluídos"')
        Passenger.objects.filter(pk=pk, is_deleted=False).update(
            is_deleted=True, deleted_at=timezone.now())
    if impasses:
        escrever('\n' + recado_do_impasse(impasses))
    return apagar, arquivar, impasses
