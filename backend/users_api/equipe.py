"""Quem é da EQUIPE INTERNA — e pode, por isso, assumir um lead ou um currículo.

Uma regra só para os dois lados da mesma pergunta: a LISTA que o seletor
"Responsável" mostra (`views.user_responsaveis`) e a VALIDAÇÃO de quem é gravado
como responsável (`leads`/`curriculos` serializers). Com a regra só na lista, a
tela não oferecia ninguém de agência, mas um PATCH direto na API aceitava
qualquer id de usuário — inclusive de agência, que não enxerga a tela.

Interno = ativo, fora da lixeira e sem vínculo de agência (ou staff/superusuário
mesmo com vínculo) — o mesmo critério de `linhas_da_listagem`.
"""
from django.contrib.auth.models import User
from django.db.models import BooleanField, Case, Exists, OuterRef, Q, Value, When


def equipe_interna():
    return (User.objects
            .filter(is_active=True)
            .filter(Q(permissions__is_deleted=False) | Q(permissions__isnull=True))
            .filter(Q(agency_memberships__isnull=True) | Q(is_staff=True) | Q(is_superuser=True))
            .distinct())


# A mesma pergunta, feita a uma LINHA em vez de a uma lista: este usuário é da
# operadora? Serve para ORDENAR e para ETIQUETAR um seletor sem repetir a regra.
#
# Pedido do Fred (29/09/2026), no filtro de usuário do Log: *"quero diferença
# entre os usuários da operadora e os de agência; as primeiras opções são
# sempre os da operadora"*. É a casa dele: procurar quem fez alguma coisa
# começa pela equipe, e as duas mil contas de agência vinham antes por ordem
# alfabética.
def e_da_operadora():
    """Uma EXPRESSÃO, não um filtro: dá para anotar e ordenar por ela.

    Usa `Exists` em vez de olhar `agency_memberships__isnull`, e a diferença
    não é estilo: a segunda forma JUNTA a tabela de vínculos, e quem atende por
    duas agências vira DUAS linhas na lista — a mesma pessoa oferecida duas
    vezes no menu. O `Exists` pergunta sem juntar.
    """
    from agencies.models import AgencyMember
    tem_vinculo = Exists(AgencyMember.objects.filter(user_id=OuterRef('pk')))
    return Case(
        When(Q(is_staff=True) | Q(is_superuser=True), then=Value(True)),
        When(condition=tem_vinculo, then=Value(False)),
        default=Value(True),
        output_field=BooleanField(),
    )


def validar_responsavel(serializer, usuario):
    """`validate_responsavel` dos serializers de atendimento.

    Vazio é "ninguém assumiu" e vale. Manter o responsável que JÁ estava gravado
    também vale, mesmo que ele tenha saído da equipe depois: salvar uma anotação
    não pode exigir trocar o dono antes.
    """
    from rest_framework import serializers
    if usuario is None:
        return None
    atual = getattr(getattr(serializer, 'instance', None), 'responsavel_id', None)
    if atual is not None and usuario.pk == atual:
        return usuario
    if not equipe_interna().filter(pk=usuario.pk).exists():
        raise serializers.ValidationError('Responsável precisa ser da equipe interna, ativo.')
    return usuario
