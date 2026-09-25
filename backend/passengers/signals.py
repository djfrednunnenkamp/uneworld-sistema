"""DOCUMENTO NOVO NO CADASTRO → ENTRA NAS VIAGENS QUE AINDA NÃO TÊM.

O caminho é este, e é comum: a pessoa entra na lista sem passaporte (ou com
um documento que não serve para aquela viagem), fica com o X na coluna, e
alguém vai à ficha dela e cadastra o que faltava. Sem isto, a lista continuaria
mostrando o X até alguém voltar lá e escolher na mão — e a informação errada
fica na tela justamente depois de o problema ter sido resolvido.

Duas coisas que este gancho NÃO faz, de propósito:

  · não troca escolha existente. Cadastrar um segundo passaporte não muda o da
    viagem — quem tem dois sabe qual vai usar, e a troca silenciosa mandaria
    alguém ao aeroporto com o documento errado;
  · não alcança viagem que já passou. Mexer no documento de uma viagem
    concluída reescreveria história, e ninguém está esperando por isso.
"""
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import PassengerDocument


@receiver(post_save, sender=PassengerDocument)
def documento_novo_entra_nas_viagens(sender, instance, **kwargs):
    # Importado aqui: `trips` conhece `passengers`, e o contrário só vale dentro
    # da função, quando os apps já subiram.
    from trips.models import ListEnrollment

    from django.db.models import Q

    hoje = timezone.localdate()
    # Documento novo pode preencher a vaga do DOCUMENTO da viagem ou a do
    # VISTO — um visto recém-cadastrado do país que a viagem pede entra sozinho,
    # do mesmo jeito que o passaporte entra.
    inscricoes = (ListEnrollment.objects
                  .filter(Q(selected_passport__isnull=True) | Q(selected_visa__isnull=True),
                          passenger_id=instance.passenger_id,
                          passenger_list__is_deleted=False)
                  .exclude(passenger_list__end_date__lt=hoje)
                  .select_related('passenger_list', 'passenger'))
    for inscricao in inscricoes:
        # A regra de qual documento serve é a mesma de quando a pessoa entrou na
        # lista (trips/documentos.py) — inclusive a de ignorar o que ainda não
        # foi conferido, que é o caso do que o cliente manda pelo link.
        inscricao.escolher_documento_da_viagem(salvar=True)
        inscricao.escolher_visto_da_viagem(salvar=True)
