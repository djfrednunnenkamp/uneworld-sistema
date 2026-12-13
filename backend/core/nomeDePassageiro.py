"""O NOME DO PASSAGEIRO É ESCRITO EM MAIÚSCULAS.

É assim que ele aparece no documento de viagem, na etiqueta da bagagem, na
lista de embarque e no bilhete aéreo — e é assim que a companhia aérea cobra.
Um cadastro com "josé da silva" ao lado de "MARIA SOUZA" não é só feio: quem
confere a lista na hora do embarque perde tempo lendo duas grafias do mesmo
tipo de dado, e quem compara com o passaporte hesita.

A regra vive aqui e é espelhada no navegador (`utils/nomeDePassageiro.js`),
porque ela vale nos dois lados: o campo já mostra maiúsculo enquanto se digita,
e o servidor grava maiúsculo venha de onde vier — tela, importação de planilha,
API. Confiar só na tela deixaria a importação entrar por baixo.

DUAS FUNÇÕES, e a diferença entre elas importa:

  · `nome_de_passageiro` — a forma FINAL: maiúscula, sem espaço sobrando, sem
    espaço duplo no meio. É o que se grava.
  · no navegador, `aoDigitarONome` — só a maiúscula, preservando os espaços
    como estão. Juntar espaços enquanto a pessoa digita tira o espaço que ela
    acabou de escrever e cola o sobrenome no nome.
"""


def nome_de_passageiro(texto):
    """A forma final do nome: MAIÚSCULA, sem espaço sobrando."""
    return ' '.join(str(texto or '').split()).upper()
