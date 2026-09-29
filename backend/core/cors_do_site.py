"""CORS do site público — só nas portas públicas.

O formulário de contato e o "Trabalhe conosco" do site postam direto do
navegador do visitante. Liberar a origem do site na lista global
(`CORS_ALLOWED_ORIGINS`) abriria a API INTEIRA para ela, com credenciais: como o
cookie de sessão vale para `.uneworld.com.br`, um script no site leria
passageiros, leads e currículos com a sessão de quem estivesse logado na
intranet.

Aqui a origem do site (`SITE_PUBLIC_ORIGINS`) é aceita apenas nos caminhos
abaixo, que não usam autenticação nenhuma (`authentication_classes([])`).
Ligado pelo sinal `check_request_enabled` do django-cors-headers em
`leads/apps.py`.
"""
from django.conf import settings

PORTAS_PUBLICAS = frozenset({
    '/api/leads/capturar/',
    '/api/curriculos/enviar/',
    # Prévia do roteiro no site: sem sessão, protegida pelo token assinado.
    '/api/itineraries/site-preview-data/',
})


def liberar_site_nas_portas_publicas(sender, request, **kwargs):
    if request.path not in PORTAS_PUBLICAS:
        return False
    return request.headers.get('Origin', '') in getattr(settings, 'SITE_PUBLIC_ORIGINS', [])
