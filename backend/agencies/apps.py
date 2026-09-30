from django.apps import AppConfig


class AgenciesConfig(AppConfig):
    name = 'agencies'

    def ready(self):
        # A regra "a agência manda no acesso de quem é dela" mora em sinais,
        # para valer em todo caminho de escrita — ver `agencies/cascata.py`.
        from . import signals  # noqa: F401
