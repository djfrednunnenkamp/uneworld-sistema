"""A CLÁUSULA PADRÃO VALE EM TODO ROTEIRO — tirar é que é decisão.

A cláusula marcada com a estrelinha (`ContractClause.is_default`) é a regra da
casa: ela entra em todo contrato sem ninguém precisar lembrar de marcá-la. Antes,
isso só valia para o roteiro criado DEPOIS de ela virar padrão — quem já tinha
cem roteiros no ar precisava abrir os cem e marcar a nova à mão, e um esquecido
significa um contrato assinado sem a regra.

Agora a padrão conta como marcada em qualquer roteiro, e o que o roteiro guarda
é a EXCEÇÃO: `Itinerary.clauses_removed`, a lista das padrão que ele tirou de
propósito. Guardar a exceção (e não a marcação) é o que faz a regra nova chegar
sozinha aos roteiros antigos e o que impede a retirada de ser desfeita no próximo
carregamento.

Tirar uma padrão exige permissão própria (`roteiros_clausulas_padrao`): é abrir
mão de uma regra que a casa decidiu que vale para todos os contratos. Sem ela, a
tela não deixa desmarcar e o servidor recusa a mudança — a trava está nos dois
lados porque a da tela é conveniência, não segurança.
"""


def ids_padrao():
    "Ids das cláusulas com a estrelinha."
    from config_api.models import ContractClause
    return set(ContractClause.objects.filter(is_default=True).values_list('id', flat=True))


def clausulas_do_roteiro(itinerary, padrao=None):
    """Os ids que valem para o contrato deste roteiro: as marcadas + as PADRÃO
    que ele não tirou."""
    marcadas = set(itinerary.clauses.values_list('id', flat=True))
    tiradas = {int(i) for i in (itinerary.clauses_removed or []) if str(i).isdigit()}
    return (marcadas | ((padrao if padrao is not None else ids_padrao()) - tiradas)) - tiradas


def pode_tirar_padrao(user):
    "Quem pode desmarcar uma cláusula padrão de um roteiro."
    from users_api.permissions import has_any_perm
    return bool(user and (user.is_superuser or has_any_perm(user, 'roteiros_clausulas_padrao')))


def sanear_remocoes(pedidas, atuais, user):
    """O que pode virar `clauses_removed` depois deste pedido.

    Sem a permissão, ninguém ACRESCENTA uma retirada — mas devolver uma cláusula
    (tirar da lista de removidas) continua livre: voltar a seguir a regra da casa
    não precisa de autorização nenhuma.
    """
    pedidas = {int(i) for i in (pedidas or []) if str(i).isdigit()}
    atuais = {int(i) for i in (atuais or []) if str(i).isdigit()}
    if pode_tirar_padrao(user):
        return sorted(pedidas)
    return sorted(pedidas & atuais)
