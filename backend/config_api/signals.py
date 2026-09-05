from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ConfigShipCabin, ConfigAccommodation, ConfigFlightClass, ConfigBoatSector
from .repoint import repoint_scoped_row


@receiver(post_save, sender=ConfigShipCabin)
@receiver(post_save, sender=ConfigAccommodation)
@receiver(post_save, sender=ConfigFlightClass)
def _repoint_on_scoped_type_save(sender, instance, created, **kwargs):
    # Ao criar um tipo próprio do roteiro, adota as linhas que ainda apontam
    # para o tipo global correspondente. Só faz sentido na criação.
    if created and getattr(instance, 'itinerary_id', None):
        repoint_scoped_row(instance)


@receiver(post_save, sender=ConfigBoatSector)
def _levar_setor_novo_aos_roteiros(sender, instance, created, **kwargs):
    """Cabine NOVA no veículo entra nos roteiros que já o usam.

    As cabines do roteiro são uma cópia congelada do veículo — é o que impede
    que renomear uma cabine no cadastro mude um roteiro já vendido. Mas ACRESCER
    é diferente de mexer: uma cabine que não existia não tem preço, não tem
    contrato e não tem reserva, então trazê-la não altera nada do que já foi
    combinado — só faz o roteiro oferecer o que o veículo tem.

    Sem isto, quem cadastrava o trem, colocava no roteiro e só depois criava os
    setores ficava com um roteiro sem cabine nenhuma: a aba Valores não tinha o
    que oferecer no custo, e a única saída era saber que existia um botão "⇄
    Cabines dos veículos" para apertar. Renomear e fundir continuam sendo pedido
    explícito (`atualizar_cabines`) — é lá que mora o que muda o que já existe.
    """
    if not created:
        return
    from itineraries.models import ItineraryBoat
    from itineraries.views import copiar_cabines_do_navio
    for vinculo in ItineraryBoat.objects.filter(config_boat_id=instance.boat_id).select_related('itinerary'):
        copiar_cabines_do_navio(vinculo, forcar=True)
