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
from django.db.models import Q


def equipe_interna():
    return (User.objects
            .filter(is_active=True)
            .filter(Q(permissions__is_deleted=False) | Q(permissions__isnull=True))
            .filter(Q(agency_memberships__isnull=True) | Q(is_staff=True) | Q(is_superuser=True))
            .distinct())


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
