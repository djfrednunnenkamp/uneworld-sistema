"""Sinais do Roteiro — a propagação do NOME e a lista que vai junto ao apagar.

Renomear um roteiro renomeia a(s) Lista(s) de Passageiros vinculada(s): o roteiro
é a fonte da verdade do nome (a lista nasce dele e não edita esse campo). E como
o Voucher não guarda nome próprio — ele lê `passenger_list.name` — renomear a
lista já renomeia o voucher junto, sem precisar tocar em nada lá.

Isto vive num SIGNAL (e não só no serializer do roteiro) de propósito: assim a
regra vale para qualquer caminho que mude o nome — API, admin, comando de
gestão, importação, script — e não só pela tela de "Informações básicas".
"""
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver


@receiver(pre_save, sender='itineraries.Itinerary')
def _remember_old_name(sender, instance, update_fields=None, **kwargs):
    """Guarda o nome que está no banco para o post_save saber se mudou.

    Salvamentos que declaram `update_fields` sem o nome (o caso comum e frequente:
    marcar pendência, publicar) nem chegam a consultar o banco."""
    instance._old_name = None
    if not instance.pk or (update_fields is not None and 'name' not in update_fields):
        return
    instance._old_name = (
        sender.objects.filter(pk=instance.pk).values_list('name', flat=True).first()
    )


@receiver(post_save, sender='itineraries.Itinerary')
def rename_linked_passenger_lists(sender, instance, created, **kwargs):
    """Nome novo no roteiro → mesmo nome na(s) lista(s) vinculada(s)."""
    if created or getattr(instance, 'is_deleted', False):
        return
    old = getattr(instance, '_old_name', None)
    novo = (instance.name or '').strip()
    if not novo or old is None or old == novo:
        return
    # Renomeia TODAS as listas vinculadas (o normal é uma só, mas um roteiro pode
    # ter mais de uma). Salva uma a uma para a auditoria registrar cada mudança.
    for pl in instance.passenger_lists.filter(is_deleted=False).exclude(name=novo):
        pl.name = novo
        pl.save(update_fields=['name'])


@receiver(post_save, sender='itineraries.Itinerary')
def lista_vai_junto_para_a_lixeira(sender, instance, created, **kwargs):
    """ROTEIRO MANDADO PARA A LIXEIRA → A LISTA DELE VAI JUNTO.

    A tela já fazia isso (`itineraries/views.py::destroy`, que também apaga os
    passageiros quando quem exclui pede). Aqui a regra passa a valer para
    QUALQUER caminho — script, admin, comando de gestão —, pelo mesmo motivo da
    propagação do nome: regra que só existe numa porta some pela outra.

    Só age na TRANSIÇÃO para a lixeira. Salvar um roteiro que já estava
    excluído não mexe em lista nenhuma — senão restaurar a lista sem restaurar
    o roteiro seria impossível.
    """
    from django.utils import timezone
    from trips.models import PassengerList

    if created or not getattr(instance, 'is_deleted', False):
        return
    if not getattr(instance, '_foi_para_a_lixeira_agora', False):
        return
    ids = list(instance.passenger_lists.filter(is_deleted=False).values_list('pk', flat=True))
    if ids:
        PassengerList.objects.filter(pk__in=ids).update(is_deleted=True, deleted_at=timezone.now())


@receiver(pre_delete, sender='itineraries.Itinerary')
def _lembrar_listas_do_roteiro(sender, instance, **kwargs):
    """Guarda quais listas estão ligadas ANTES de o vínculo sumir.

    No `post_delete` a tabela de ligação (M2M) já foi limpa pelo Django: de lá
    não dá mais para saber quem era do roteiro."""
    try:
        instance._listas_vinculadas = list(
            instance.passenger_lists.filter(is_deleted=False).values_list('pk', flat=True))
    except Exception:
        instance._listas_vinculadas = []


@receiver(post_delete, sender='itineraries.Itinerary')
def lista_vinculada_vai_junto(sender, instance, **kwargs):
    """ROTEIRO APAGADO DE VEZ → A LISTA DELE VAI PARA A LIXEIRA.

    Excluir um roteiro pela tela já mandava a lista vinculada para a lixeira
    (`itineraries/views.py::destroy`). O que faltava era o outro caminho: quando
    o roteiro é apagado DE VEZ — purge da lixeira, `delete()` num script, um
    comando de gestão —, o vínculo é uma tabela M2M e apagar o roteiro só
    remove a linha dela. A lista ficava viva, sem roteiro nenhum, e o voucher
    dela também: era a sujeira que o Fred encontrou no servidor de testes
    (25/09/2026), listas de roteiros que já não existiam.

    Marcado no post_delete (e não no pre) para a lista só ir embora se o
    roteiro tiver ido mesmo. Vai para a LIXEIRA, e não apagada: a lista pode
    ter passageiros, e uma exclusão definitiva em cascata disparada por um
    `delete()` é o tipo de coisa que ninguém desfaz.
    """
    from django.utils import timezone
    from trips.models import PassengerList

    ids = getattr(instance, '_listas_vinculadas', None) or []
    if not ids:
        return
    PassengerList.objects.filter(pk__in=ids, is_deleted=False).update(
        is_deleted=True, deleted_at=timezone.now())


@receiver(pre_save, sender='itineraries.Itinerary')
def _viu_ir_para_a_lixeira(sender, instance, **kwargs):
    """Marca a TRANSIÇÃO para a lixeira, para o post_save saber que foi agora.

    Fica separado do sinal do nome porque aquele sai cedo quando o salvamento
    declara `update_fields` sem 'name' — e excluir é exatamente um desses
    salvamentos."""
    instance._foi_para_a_lixeira_agora = False
    if not instance.pk or not getattr(instance, 'is_deleted', False):
        return
    antes = sender.objects.filter(pk=instance.pk).values_list('is_deleted', flat=True).first()
    instance._foi_para_a_lixeira_agora = (antes is False)
