"""OS ESTADOS DO BRASIL — a lista, e a região de cada um.

Um cargo pode ser POR REGIÃO (o promotor, por exemplo): a pessoa não é
"promotora" e pronto, ela é promotora DO RIO GRANDE DO SUL E DE SANTA CATARINA.
Quem responde "quais estados existem" e "de que região é cada um" é este arquivo
— e só ele, para a validação do servidor e a tela de escolha não discordarem.

A região vem junto porque é assim que a operadora fala: "promotor da região
Sul". Na tela, escolher a região marca os estados dela de uma vez; o que fica
gravado é sempre a lista de ESTADOS, que é o que responde "esta pessoa atende
aqui?" sem depender de como as regiões foram desenhadas.

O espelho desta lista no front é `Uni_Front/src/utils/estadosDoBrasil.js`, e um
teste de lá compara os dois — se um ganhar um estado que o outro não tem, ele
falha.
"""

# (sigla, nome, região) — na ordem em que as regiões aparecem no IBGE.
ESTADOS = [
    ('AC', 'Acre', 'Norte'),
    ('AP', 'Amapá', 'Norte'),
    ('AM', 'Amazonas', 'Norte'),
    ('PA', 'Pará', 'Norte'),
    ('RO', 'Rondônia', 'Norte'),
    ('RR', 'Roraima', 'Norte'),
    ('TO', 'Tocantins', 'Norte'),
    ('AL', 'Alagoas', 'Nordeste'),
    ('BA', 'Bahia', 'Nordeste'),
    ('CE', 'Ceará', 'Nordeste'),
    ('MA', 'Maranhão', 'Nordeste'),
    ('PB', 'Paraíba', 'Nordeste'),
    ('PE', 'Pernambuco', 'Nordeste'),
    ('PI', 'Piauí', 'Nordeste'),
    ('RN', 'Rio Grande do Norte', 'Nordeste'),
    ('SE', 'Sergipe', 'Nordeste'),
    ('DF', 'Distrito Federal', 'Centro-Oeste'),
    ('GO', 'Goiás', 'Centro-Oeste'),
    ('MT', 'Mato Grosso', 'Centro-Oeste'),
    ('MS', 'Mato Grosso do Sul', 'Centro-Oeste'),
    ('ES', 'Espírito Santo', 'Sudeste'),
    ('MG', 'Minas Gerais', 'Sudeste'),
    ('RJ', 'Rio de Janeiro', 'Sudeste'),
    ('SP', 'São Paulo', 'Sudeste'),
    ('PR', 'Paraná', 'Sul'),
    ('RS', 'Rio Grande do Sul', 'Sul'),
    ('SC', 'Santa Catarina', 'Sul'),
]

SIGLAS = [uf for uf, _, _ in ESTADOS]
NOME_DO_ESTADO = {uf: nome for uf, nome, _ in ESTADOS}
REGIAO_DO_ESTADO = {uf: regiao for uf, _, regiao in ESTADOS}


def limpar_estados(valor):
    """A lista de estados que dá para gravar, a partir do que a tela mandou.

    Aceita lista ou texto separado por vírgula, ignora o que não é sigla de
    estado, tira repetidos e devolve na ORDEM DA LISTA OFICIAL — assim "SC, RS"
    e "RS, SC" viram a mesma coisa no banco, e o log não acusa mudança onde
    ninguém mudou nada.
    """
    if valor is None:
        return []
    if isinstance(valor, str):
        valor = valor.split(',')
    if not isinstance(valor, (list, tuple, set)):
        return []
    escolhidos = set()
    for item in valor:
        uf = str(item or '').strip().upper()
        if uf in NOME_DO_ESTADO:
            escolhidos.add(uf)
    return [uf for uf in SIGLAS if uf in escolhidos]


def texto_dos_estados(siglas):
    """"RS, SC" — para o log e para quem só quer ler."""
    return ', '.join(limpar_estados(siglas))
