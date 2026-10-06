"""DOCUMENTO NOVO NO CADASTRO → ENTRA NAS VIAGENS, E BAIXA O QUE ESTAVA SENDO FEITO.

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

from .models import DocumentInProgress, PassengerDocument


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


@receiver(post_save, sender=PassengerDocument)
def _baixa_automatica(sender, instance, created, **kwargs):
    """CHEGOU O DOCUMENTO → A MARCA DE "está sendo feito" CAI SOZINHA.

    É a promessa cumprida: alguém registrou que a pessoa estava refazendo o
    passaporte, ela mandou o novo, e a coluna volta ao verde sem ninguém
    precisar lembrar de desmarcar. Sem isto, a lista mostraria o ↻ (ou o ⏰ de
    atraso, e o e-mail diário insistindo) depois de o problema ter sido
    resolvido — justamente o defeito que esta marca existe para não ter.

    A marca não é apagada: ganha `resolved_at` e o documento que a resolveu,
    para o histórico poder dizer que ela existiu e o que a fechou. `resolved_by`
    fica nulo de propósito — é assim que se lê, depois, que ela caiu sozinha e
    não na mão de alguém.

    SÓ NA CRIAÇÃO. Editar um documento que já existia (girar a foto, corrigir o
    número) não é a entrega de nada.
    """
    if not created:
        return
    # O MESMO normalizador do resto da casa. Dentro da função pela mesma razão
    # do gancho acima: `trips` conhece `passengers`, e o contrário só vale
    # depois de os apps subirem.
    from trips.documentos import _pais

    abertas = DocumentInProgress.objects.filter(
        passenger_id=instance.passenger_id,
        doc_type=instance.doc_type,
        resolved_at__isnull=True,
    )
    for marca in abertas:
        # O PAÍS CONTA quando a marca diz um: quem está tirando o visto dos
        # Estados Unidos não resolveu nada cadastrando o do Japão. Marca sem
        # país aceita qualquer documento daquele tipo.
        if marca.country and _pais(marca.country) != _pais(instance.issued_by):
            continue
        marca.resolved_at = timezone.now()
        marca.resolved_document = instance
        marca.save(update_fields=['resolved_at', 'resolved_document'])
