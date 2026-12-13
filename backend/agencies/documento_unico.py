"""UM CNPJ, UMA AGÊNCIA — e a trava de verdade, que é no banco.

Pedido do Fred (03/10/2026): *"bote mesmo a questão de trava que tem do CPF no
passageiro, porque só pode ter um CNPJ na lista de agências, nunca pode ter
dois iguais — eu preciso que tu faça esse bloqueio no banco de dados"*.

A porta do cadastro já recusa criar repetido (`AgencySerializer`), mas porta
não é trava: ela não limpa o que entrou antes dela e não vale para quem
escreve POR FORA. E escreve: a importação de planilha fala direto com o model,
e é justamente ela que traz o relatório do Infotravel com duas mil linhas.

O DOCUMENTO É CANONIZADO, e sem isso a trava não travaria nada. O campo guarda
o que foi DIGITADO, e as duas portas escrevem diferente: a TELA grava
"12.345.678/0001-95" (o `CnpjInput` formata) e a IMPORTAÇÃO grava
"12345678000195" (`_normalize_document` devolve só dígitos). Para um índice
único, essas são duas agências — a mesma empresa entrava duas vezes, uma por
cada porta. Uma forma só (a pontuada, que é a que se lê) e o índice passa a
valer; daqui para a frente quem canoniza é o `Agency.save()`.

╔══════════════════════════════════════════════════════════════════════════╗
║  ESTA MIGRAÇÃO NÃO APAGA AGÊNCIA. NENHUMA. NEM A DA LIXEIRA.             ║
╚══════════════════════════════════════════════════════════════════════════╝

Aqui a limpeza é mais curta que a do passageiro (`passengers/cpf_unico.py`), e
de propósito:

  · o índice já ignora quem está na LIXEIRA e quem é RASCUNHO — então a
    agência excluída com o mesmo CNPJ não atrapalha ninguém e não há motivo
    nenhum para mexer nela;
  · e agência não é ficha de pessoa: ela carrega ACESSO. Mandar uma para a
    lixeira por conta própria é derrubar o login de todo mundo que trabalha
    nela (ver "agência manda no acesso") e esconder contratos e comissões.
    Isso é decisão de gente, pela tela ("Mesclar"), nunca de uma migração que
    roda sozinha às três da manhã num deploy.

Sobrando repetição entre agências VIVAS, o índice FICA PARA DEPOIS, com o
recado no log — o sistema sobe. Quem termina o serviço é
`python manage.py travar_documento_de_agencia --aplicar`, depois de a pessoa
mesclar as repetidas; é lá que o impasse estoura, porque lá tem alguém
olhando. A regra que isto respeita foi escrita por um deploy real que morreu
por causa de dois cadastros repetidos (25/09/2026): uma melhoria de
integridade nunca vale o sistema inteiro fora do ar.
"""
import re

# Os dois índices condicionais, pelo nome. O documento da agência mora em uma
# de duas colunas conforme o tipo de pessoa (`Agency.save()` limpa a outra),
# então são dois índices com a mesma regra.
INDICES = {'cnpj': 'uniq_cnpj_de_agencia_ativa', 'cpf': 'uniq_cpf_de_agencia_ativa'}


def digitos(valor):
    return re.sub(r'\D', '', valor or '')


def canonico(valor):
    """A forma única de escrever o documento: 00.000.000/0000-00 ou
    000.000.000-00.

    O que não tem 14 nem 11 dígitos volta como está (só sem espaço nas
    pontas): pode ser documento estrangeiro, cadastro pela metade ou lixo
    antigo — e inventar um formato para isso seria estragar o dado em vez de
    arrumá-lo.
    """
    d = digitos(valor)
    if len(d) == 14:
        return f'{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}'
    if len(d) == 11:
        return f'{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}'
    return (valor or '').strip()


def canonizar(Agency):
    """Escreve todos os documentos na mesma forma. Devolve quantos mudaram.

    `update()` direto, sem passar pelo `save()`: numa migração o model pode
    estar numa versão histórica (sem o `save()` novo), e reescrever a linha
    inteira dispararia sinais e tocaria colunas que não são da conta desta
    migração.
    """
    mudou = 0
    for campo in INDICES:
        for a in (Agency.objects.exclude(**{campo: ''})
                  .only('id', campo).iterator()):
            atual = getattr(a, campo)
            novo = canonico(atual)
            if novo != atual:
                Agency.objects.filter(pk=a.pk).update(**{campo: novo})
                mudou += 1
    return mudou


def repetidos_que_sobraram(Agency):
    """Os documentos que AINDA violariam os índices — exatamente com a conta
    deles: coluna preenchida, fora da lixeira, fora do rascunho.

    É a pergunta que se faz ANTES de criar o índice: perguntar ao banco é mais
    barato do que descobrir pelo `IntegrityError` no meio de um deploy.

    Devolve [(campo, documento, [ids])].
    """
    sobraram = []
    for campo in INDICES:
        por_doc = {}
        for a in (Agency.objects.exclude(**{campo: ''})
                  .exclude(status='rascunho').filter(is_deleted=False)
                  .only('id', campo).order_by('id')):
            # O índice compara o documento COMO ESTÁ GRAVADO — por isso aqui
            # também. Agrupar por dígitos acusaria repetição que o índice não
            # veria (e esconderia o caso em que a canonização não rodou).
            por_doc.setdefault(getattr(a, campo), []).append(a.pk)
        sobraram += [(campo, doc, ids) for doc, ids in por_doc.items() if len(ids) > 1]
    return sobraram


def recado_do_impasse(sobraram):
    """O texto que explica o que sobrou e o que fazer — um só, usado pela
    migração (que avisa e segue) e pelo comando (que estoura com ele)."""
    linhas = '\n'.join(
        f'  · {campo.upper()} {doc}: agências #{", #".join(str(i) for i in ids)}'
        for campo, doc, ids in sobraram)
    return (
        'Há agências VIVAS com o mesmo documento — e escolher qual fica é '
        'mexer no acesso, nos contratos e nas comissões de alguém.\n'
        f'{linhas}\n'
        'Junte cada par pela tela de Agências (selecione as duas → "Mesclar") e '
        'rode `python manage.py travar_documento_de_agencia --aplicar`.')
