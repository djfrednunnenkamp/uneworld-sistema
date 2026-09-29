"""GUARDAR UM SEGREDO DE UM JEITO QUE DÁ PARA LER DE VOLTA.

A regra da casa é a de sempre: senha vira HASH e não volta. Isto aqui é a
exceção estreita, e ela existe por um pedido do Fred (28/09/2026) sobre a senha
do link do combo: *"se eu já gerei a senha do link, essa senha tem que aparecer
aqui também, para não precisar ficar regenerando esse link toda hora que eu
esqueci a senha"*.

POR QUE A EXCEÇÃO SE SUSTENTA AQUI: a senha do link **não é credencial de
ninguém**. Ela não abre conta, não é escolhida pela pessoa que vai digitá-la e
não é reaproveitada em outro lugar — é uma palavra combinada entre a operadora e
o guia, gerada pelo sistema para viajar por outro caminho que não o do endereço.
Quem a definiu precisa poder repeti-la ao telefone três dias depois. Não poder
ler de volta não deixava ninguém mais seguro: fazia trocar a senha (e avisar o
guia de novo) toda vez que alguém esquecia — ou, pior, escolher senhas fáceis de
lembrar.

O QUE ISTO NÃO É: não é para senha de usuário, token de API nem segredo de 2FA.
Esses continuam sendo hash, e uma exceção a mais aqui seria o começo do fim da
regra.

COMO É GUARDADO: cifrado com Fernet (AES-128-CBC + HMAC), com chave derivada da
`SECRET_KEY` do servidor. Um dump do banco, sozinho, não entrega nada; é preciso
ter também a chave do servidor. E a verificação da senha continua saindo do
HASH, que não mudou — isto é uma cópia para mostrar, não a fonte da verdade.
"""
import base64
import hashlib

from django.conf import settings


def _chave():
    """A chave do Fernet, derivada da SECRET_KEY.

    Derivada, e não a própria: Fernet quer 32 bytes em base64 url-safe, e usar a
    SECRET_KEY crua amarraria o formato dela ao nosso. O rótulo no meio faz esta
    chave ser diferente de qualquer outra que se derive da mesma SECRET_KEY.
    """
    bruta = hashlib.sha256(f'uneworld:segredo-legivel:{settings.SECRET_KEY}'.encode('utf-8')).digest()
    return base64.urlsafe_b64encode(bruta)


def guardar_segredo(texto):
    """Cifra um texto curto para guardar no banco. Vazio devolve vazio."""
    from cryptography.fernet import Fernet
    texto = (texto or '').strip()
    if not texto:
        return ''
    return Fernet(_chave()).encrypt(texto.encode('utf-8')).decode('ascii')


def ler_segredo(guardado):
    """Devolve o texto de volta — ou vazio se não der.

    NÃO ESTOURA, de propósito: a SECRET_KEY pode ter mudado (é o que acontece
    quando se recria o servidor sem trazer o `.env`), e um segredo ilegível não
    pode derrubar a tela que ia mostrá-lo. Vazio ali significa "não sei mais
    qual era", que é a verdade — e o resto da tela continua funcionando.
    """
    from cryptography.fernet import Fernet, InvalidToken
    if not guardado:
        return ''
    try:
        return Fernet(_chave()).decrypt(guardado.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError, TypeError):
        return ''
