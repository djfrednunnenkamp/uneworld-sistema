"""Guarda: e-mail novo entra no catálogo.

Um e-mail é a única parte do sistema que sai de casa — chega no cliente, na
agência ou no telefone de quem trabalha aqui — e é a que ninguém consegue
"abrir a tela" para conferir. Sem uma lista, saber quantos existem, o que cada
um diz e o que faz cada um sair exigia ler o código inteiro.

Por isso o catálogo é uma DECISÃO, não uma descrição: uma função nova de envio
quebra este teste até alguém escrever o nome do e-mail, o que ele diz e o que o
dispara. E cada item precisa RENDERIZAR de verdade — descrição sem retrato
envelhece sem ninguém perceber.
"""
from django.test import TestCase

from agenda import email_service as agenda_email
from agenda.catalogo_de_emails import EMAILS, renderizar
from users_api import email_service as users_email

# Funções de envio que NÃO são um e-mail em si — e por quê.
NAO_SAO_TEMPLATES = {
    'users_api.email_service._send': 'escolhe o caminho (Resend/SMTP/simulado)',
    'users_api.email_service._send_via_resend': 'o envio pelo Resend',
    'users_api.email_service._send_via_smtp': 'o envio pelo SMTP',
    'agenda.email_service._send': 'escolhe o caminho (Resend/SMTP/simulado)',
    'agenda.email_service._send_via_resend': 'o envio pelo Resend',
    'agenda.email_service._send_via_smtp': 'o envio pelo SMTP',
}


def _funcoes_de_envio():
    """(nome completo) de tudo que manda e-mail nos dois serviços."""
    for modulo, rotulo in ((users_email, 'users_api.email_service'),
                           (agenda_email, 'agenda.email_service')):
        for nome in dir(modulo):
            if not nome.startswith('send') and not nome.startswith('_send'):
                continue
            if not callable(getattr(modulo, nome)):
                continue
            yield f'{rotulo}.{nome}'


class CatalogoCobreTodosOsEmailsTest(TestCase):
    def test_todo_e_mail_do_sistema_esta_no_catalogo(self):
        no_catalogo = {item['funcao'] for item in EMAILS}
        fora = sorted(f for f in _funcoes_de_envio()
                      if f not in no_catalogo and f not in NAO_SAO_TEMPLATES)
        self.assertEqual(fora, [],
                         'E-mail novo sem descrição. Acrescente em agenda/catalogo_de_emails.py '
                         '(nome, o que diz, o que o dispara e quem recebe): ' + ', '.join(fora))

    def test_o_catalogo_nao_aponta_para_funcao_que_nao_existe(self):
        existentes = set(_funcoes_de_envio())
        orfaos = sorted({item['funcao'] for item in EMAILS} - existentes)
        self.assertEqual(orfaos, [], f'catálogo aponta para função inexistente: {orfaos}')

    def test_cada_item_tem_nome_descricao_e_disparo(self):
        faltando = []
        for item in EMAILS:
            for campo in ('chave', 'nome', 'descricao', 'disparo', 'quem_recebe'):
                if not (item.get(campo) or '').strip():
                    faltando.append(f"{item.get('chave', '?')}.{campo}")
        self.assertEqual(faltando, [], f'campos vazios no catálogo: {faltando}')

    def test_as_chaves_nao_se_repetem(self):
        chaves = [i['chave'] for i in EMAILS]
        self.assertEqual(len(set(chaves)), len(chaves), 'duas entradas com a mesma chave')


class CadaEmailRenderizaTest(TestCase):
    """O retrato tem de sair — e sair do template DE VERDADE.

    O exemplo chama a mesma função que o sistema chama; se um template passar a
    esperar outro campo, é aqui que se descobre, e não na caixa de entrada de
    alguém.
    """

    def test_todos_renderizam_com_assunto_e_corpo(self):
        problemas = []
        for item in EMAILS:
            try:
                assunto, html = renderizar(item)
            except Exception as e:                       # noqa: BLE001 - o teste é sobre isso
                problemas.append(f"{item['chave']}: {type(e).__name__} {e}")
                continue
            if not assunto:
                problemas.append(f"{item['chave']}: sem assunto")
            if len(html) < 500 or '<' not in html:
                problemas.append(f"{item['chave']}: corpo vazio ou curto demais")
        self.assertEqual(problemas, [], f'e-mails que não renderizam: {problemas}')

    def test_o_retrato_nao_sai_com_a_marca_quebrada(self):
        """O logo chega por anexo (CID) ou por URL do servidor; num arquivo solto
        no disco, nenhum dos dois abre. No catálogo ele vai embutido."""
        _, html = renderizar(EMAILS[0])
        self.assertIn('data:image/png;base64,', html)
        self.assertNotIn('cid:', html)

    def test_renderizar_nao_manda_e_mail_nenhum(self):
        """O catálogo troca o envio por uma captura — nada sai enquanto ele roda."""
        from unittest.mock import patch
        with patch('agenda.email_service._send_via_resend') as r1, \
             patch('users_api.email_service._send_via_resend') as r2:
            for item in EMAILS:
                renderizar(item)
        r1.assert_not_called()
        r2.assert_not_called()
