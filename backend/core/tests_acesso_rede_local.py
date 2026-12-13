"""Outro computador da rede abrindo o sistema em desenvolvimento.

O caso real: o front roda nesta máquina e alguém do escritório abre
`http://192.168.x.x:5173`. O navegador manda `Origin: http://192.168.x.x:5173`,
o proxy do Vite reescreve o Host para `localhost:8000`, e o Django vê origem e
host diferentes — toda GRAVAÇÃO cai em 403 de CSRF. A tela abre e nada salva, o
que na prática parece "o sistema está cheio de erro".

O endereço vivia escrito à mão no `.env`; quando o roteador deu outro IP para a
máquina, parou de salvar de novo. Agora os endereços são descobertos a cada
boot — e é isso que estes testes travam.
"""
from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from core.settings import _enderecos_desta_maquina


class AcessoPelaRedeLocalTest(TestCase):
    def test_os_enderecos_da_maquina_entram_nas_origens_confiaveis(self):
        enderecos = _enderecos_desta_maquina()
        if not enderecos:
            self.skipTest('máquina sem IP de rede (offline)')
        for ip in enderecos:
            self.assertIn(f'http://{ip}:5173', settings.CSRF_TRUSTED_ORIGINS)
            self.assertIn(f'http://{ip}:5173', settings.CORS_ALLOWED_ORIGINS)

    def test_nao_devolve_o_loopback(self):
        """127.0.0.1 já está nas listas por padrão; repetir não ajuda ninguém."""
        self.assertFalse([ip for ip in _enderecos_desta_maquina() if ip.startswith('127.')])

    def test_em_desenvolvimento_qualquer_host_serve(self):
        # A máquina de desenvolvimento é o servidor da sala, não um host público:
        # o IP muda, o nome muda, e barrar isso só gera 400 sem explicação.
        # (o runner de testes acrescenta 'testserver' à lista — por isso `in`.)
        self.assertIn('*', settings.ALLOWED_HOSTS)

    def test_url_de_imagem_sai_com_o_host_por_onde_a_pessoa_entrou(self):
        """Capa, logo e foto vêm como URL absoluta (`build_absolute_uri`). Com o
        proxy do Vite reescrevendo o Host, elas saíam com "localhost:8000" — que,
        no computador do colega, é a máquina DELE: imagem nenhuma carregava."""
        from django.test import RequestFactory

        pedido = RequestFactory().get('/api/x/', HTTP_HOST='localhost:8000',
                                      HTTP_X_FORWARDED_HOST='192.168.1.99:5173')
        self.assertEqual(pedido.build_absolute_uri('/media/capa.webp'),
                         'http://192.168.1.99:5173/media/capa.webp')

    def test_gravacao_vinda_do_ip_da_maquina_passa(self):
        enderecos = _enderecos_desta_maquina()
        if not enderecos:
            self.skipTest('máquina sem IP de rede (offline)')
        origem = f'http://{enderecos[0]}:5173'
        user = User.objects.create_superuser('chefe', 'chefe@x.com', 'x')
        with override_settings(CSRF_TRUSTED_ORIGINS=settings.CSRF_TRUSTED_ORIGINS):
            c = self.client_class(HTTP_HOST='localhost:8000', enforce_csrf_checks=True)
            c.force_login(user)
            c.get('/api/users/me/', HTTP_ORIGIN=origem)
            token = c.cookies.get('csrftoken')
            r = c.patch(f'/api/users/{user.pk}/', data='{"first_name":"Chefe"}',
                        content_type='application/json',
                        HTTP_ORIGIN=origem, HTTP_X_CSRFTOKEN=token.value if token else '')
        self.assertNotEqual(r.status_code, 403, 'gravar do IP da própria máquina não pode dar 403 de CSRF')
