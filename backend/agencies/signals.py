"""A REGRA DA AGÊNCIA RODA NO MODELO, não na tela.

Pedido do Fred (29/09/2026): *"cria essa regra no banco, que seja cumprida"*. É
o que estes sinais fazem: qualquer caminho que salve uma agência — a API, a
importação de planilha, o admin do Django, um `shell` — passa por aqui. Uma
regra que só existe na tela é uma regra que a próxima tela esquece.

Três gatilhos, porque são três jeitos de a resposta mudar:
  · a AGÊNCIA mudou (virou inativa, foi para a lixeira, voltou dela);
  · alguém ENTROU na agência (e ela pode estar fora do ar);
  · alguém SAIU da agência (e talvez não tenha mais nenhuma).
"""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Agency, AgencyMember


@receiver(post_save, sender=Agency, dispatch_uid='agencia_manda_no_acesso')
def agencia_mudou(sender, instance, **kwargs):
    from .cascata import aplicar_na_agencia
    aplicar_na_agencia(instance)


@receiver(post_save, sender=AgencyMember, dispatch_uid='entrou_na_agencia')
def entrou_na_agencia(sender, instance, **kwargs):
    """Conta nova numa agência fora do ar já nasce bloqueada — senão haveria uma
    janela em que ela entra, justamente no dia em que a agência foi suspensa."""
    from .cascata import aplicar_no_usuario
    if instance.user_id:
        aplicar_no_usuario(instance.user)


@receiver(post_delete, sender=AgencyMember, dispatch_uid='saiu_da_agencia')
def saiu_da_agencia(sender, instance, **kwargs):
    """Desvinculado da última agência fora do ar, a pessoa deixa de ser governada
    por ela — e volta, se era a agência que a tinha derrubado."""
    from django.contrib.auth.models import User
    from .cascata import aplicar_no_usuario
    usuario = User.objects.filter(pk=instance.user_id).first()
    if usuario is not None:
        aplicar_no_usuario(usuario)
