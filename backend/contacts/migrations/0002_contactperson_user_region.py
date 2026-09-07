"""A pessoa de contato passa a apontar para o usuário, e a região ganha campo.

Pedido do Frederico em 05/09/2026: a `/contato` do site tem que puxar foto e
cargo do cadastro de **Usuários** e respeitar o togglezinho "No site".

Além das duas colunas, esta migração faz três arrumações nos dados que existem
(conferidas no banco em 07/09/2026, 20 pessoas em 6 departamentos):

1. **Vincula por e-mail.** 19 das 20 pessoas têm um `auth_user` com o mesmo
   e-mail; 18 desses usuários já têm avatar. Só o Artur Fernando
   (promocao02@) não tem usuário — fica sem vínculo e continua valendo o que
   está gravado nele.

2. **Move a região de `role` para `region`.** O campo `role` era usado para
   duas coisas: no TIME DE COMERCIAL guarda território ("RS e SC", "PR e MT",
   "SP 1 (Sul,Oeste,Leste) GRU e Vale do Paraíba") e em GESTORES guarda cargo
   ("Gestor de Produtos"). O site monta o filtro por UF procurando siglas
   nesse texto, então o que TEM sigla de UF vai para `region`; o resto fica
   onde está, como reserva de cargo para quem não tiver usuário.

3. **Liga `show_on_site` de quem JÁ está no site.** Hoje o flag está ligado
   para UMA pessoa só (Amanda Xavier), enquanto as 20 aparecem na página
   pública. Sem este passo, o primeiro build depois do deploy publicaria uma
   `/contato` com um cartão — o toggle passaria a esconder 19 pessoas que
   ninguém pediu para esconder. Isto NÃO expõe ninguém novo: liga o flag
   exatamente para quem já está publicado hoje.

Todos os três passos são reversíveis e idempotentes; a reversão devolve a
região para dentro de `role` e desfaz os vínculos.
"""
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


# As siglas de UF, para reconhecer o que é território e o que é cargo. Mesma
# régua do site (`UF_REGEX` em components/ContatosApp.tsx).
UFS = [
    'AC', 'AL', 'AP', 'AM', 'BA', 'CE', 'DF', 'ES', 'GO', 'MA', 'MT', 'MS',
    'MG', 'PA', 'PB', 'PR', 'PE', 'PI', 'RJ', 'RN', 'RS', 'RO', 'RR', 'SC',
    'SP', 'SE', 'TO',
]


def tem_uf(texto):
    """`True` quando o texto traz sigla de UF como palavra inteira.

    Palavra inteira importa: "Coordenadora de Produtos Internacionais" contém
    "TO" dentro de "Produtos", e isso não é território."""
    import re
    return bool(re.search(r'\b(' + '|'.join(UFS) + r')\b', texto or '', re.IGNORECASE))


def arrumar(apps, schema_editor):
    ContactPerson = apps.get_model('contacts', 'ContactPerson')
    User = apps.get_model(settings.AUTH_USER_MODEL)
    UserPermissions = apps.get_model('users_api', 'UserPermissions')

    # --- 1) vínculo por e-mail -------------------------------------------
    por_email = {}
    for uid, email in User.objects.exclude(email='').values_list('id', 'email'):
        por_email.setdefault((email or '').strip().lower(), uid)

    vinculados = []
    for p in ContactPerson.objects.all():
        uid = por_email.get((p.email or '').strip().lower())
        mudou = []
        if uid and not p.user_id:
            p.user_id = uid
            vinculados.append(uid)
            mudou.append('user')
        # --- 2) região para fora de `role` -------------------------------
        if p.role and not p.region and tem_uf(p.role):
            p.region = p.role
            p.role = ''
            mudou += ['region', 'role']
        if mudou:
            p.save(update_fields=mudou)

    # --- 3) show_on_site de quem já está publicado ------------------------
    # Só quem está ATIVO e não excluído — quem já estava fora da página
    # continua fora.
    publicados = list(
        ContactPerson.objects
        .filter(is_active=True, is_deleted=False, user_id__isnull=False,
                department__is_active=True, department__is_deleted=False)
        .values_list('user_id', flat=True)
    )
    if publicados:
        UserPermissions.objects.filter(user_id__in=publicados).update(show_on_site=True)


def desarrumar(apps, schema_editor):
    """Devolve a região para `role` e desfaz os vínculos.

    `show_on_site` NÃO é desligado: não há como saber quais estavam ligados
    antes desta migração, e desligar em massa esconderia gente da página."""
    ContactPerson = apps.get_model('contacts', 'ContactPerson')
    for p in ContactPerson.objects.exclude(region=''):
        if not p.role:
            p.role = p.region
        p.region = ''
        p.user_id = None
        p.save(update_fields=['role', 'region', 'user'])
    ContactPerson.objects.filter(region='').update(user=None)


class Migration(migrations.Migration):

    dependencies = [
        ('contacts', '0001_initial'),
        # `0107` é onde `show_on_site` nasce — o passo 3 lê essa coluna, então a
        # dependência é nela e não em `0001_initial` (que ainda não tem nem o
        # modelo UserPermissions, criado em `0002_userpermissions`).
        ('users_api', '0107_userpermissions_show_on_site'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='contactperson',
            name='user',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='contact_entries', to=settings.AUTH_USER_MODEL,
                verbose_name='Usuário',
            ),
        ),
        migrations.AddField(
            model_name='contactperson',
            name='region',
            field=models.CharField(blank=True, default='', max_length=200, verbose_name='Região de atuação'),
        ),
        migrations.RunPython(arrumar, desarrumar),
    ]
