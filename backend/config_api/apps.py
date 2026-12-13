from django.apps import AppConfig


class ConfigApiConfig(AppConfig):
    name = 'config_api'

    def ready(self):
        from . import signals  # noqa: F401  (registra os receivers de repontamento)
        # Busca sem acento: importar `core.search` no START-UP é o que registra o
        # `unaccent()` do SQLite e o transform `__unaccent`. Antes ele só era
        # carregado quando alguma view fosse importada — e quem consultasse antes
        # disso (o runner de testes, a primeira requisição em dev) levava
        # "no such function: unaccent".
        from core import search  # noqa: F401
        # Avisos de ambiente: o servidor ficou sem HEIC/AVIF (pipeline central
        # de imagem) ou sem a chave do 2FA publicada.
        from django.core.checks import register
        from core.images import check_image_codecs
        from core.checks import check_totp_key
        register(check_image_codecs)
        register(check_totp_key)
