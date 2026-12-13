from django.db.models.signals import post_save, post_delete
from django.db.models import F
from django.dispatch import receiver
from .models import ListEnrollment, PassengerList


def _bump_revision(passenger_list_id):
    PassengerList.objects.filter(pk=passenger_list_id).update(revision=F('revision') + 1)


@receiver(post_save, sender=ListEnrollment)
def enrollment_saved(sender, instance, **kwargs):
    _bump_revision(instance.passenger_list_id)


@receiver(post_delete, sender=ListEnrollment)
def enrollment_deleted(sender, instance, **kwargs):
    _bump_revision(instance.passenger_list_id)


@receiver(post_save, sender=PassengerList)
def visto_da_lista_entra_nas_inscricoes(sender, instance, **kwargs):
    """DEFINIU O PAÍS DO VISTO? QUEM JÁ ESTÁ NA LISTA GANHA O VISTO DELE.

    Pedido do Fred (25/09/2026): *"quando eu defino que o visto é uruguaio…
    ele entra na lista e automaticamente já seleciona esse documento da
    pessoa, igual que tem com os documentos"*. A escolha acontece quando a
    pessoa ENTRA na lista (no `save` da inscrição), mas a exigência costuma
    ser marcada depois — com quarenta pessoas já dentro. Sem isto, cada uma
    delas teria de ser aberta na mão.

    Quem já tem visto escolhido não é tocado (escolher não é trocar), e sem
    país exigido não há o que escolher — a consulta então não custa nada.
    """
    if not (instance.requires_visa and instance.visa_country):
        return
    inscricoes = (ListEnrollment.objects
                  .filter(passenger_list_id=instance.pk, selected_visa__isnull=True)
                  .select_related('passenger'))
    for inscricao in inscricoes:
        inscricao.escolher_visto_da_viagem(salvar=True)
