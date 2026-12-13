"""O navio passa a ter SETORES; a categoria de cabine deixa de ser dele.

Antes cada navio guardava a lista inteira de cabines (setor + categoria) e a
foto de cada setor numa tabela à parte. Só o setor é característica do barco —
"Balcão Juliet Inferior" existe no casco, e é a mesma coisa em qualquer roteiro.
Quais categorias são vendidas ali dentro (Duplo Casal, Twin, Single) é decisão
comercial, e agora vem do modelo padrão na hora de entrar no roteiro.

A ordem das operações importa. Os setores nascem PRIMEIRO, herdando o nome dos
setores que estavam nas cabines do navio e a foto que estava na tabela de fotos;
só depois as cabines por navio e a tabela de fotos são apagadas. Invertida, a
migração jogaria fora a única informação que existia sobre os setores de cada
barco.

O modelo padrão (Configurações) também muda: ele guardava setor + categoria
(3 × 3 = 9 linhas) e passa a guardar só as categorias (3). As linhas repetidas
saem; os nomes dos setores que estavam ali foram exportados antes para
`backup-antes-de-remover/modelo_padrao_de_cabines.csv`.

As cabines DE ROTEIRO não são tocadas: são cópia congelada, e roteiro vendido
não muda porque o modelo mudou.
"""
import config_api.models
import core.storages
from django.db import migrations, models
from core.migracoes import operacao_descarregar_gatilhos
import django.db.models.deletion


def criar_setores(apps, schema_editor):
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    ConfigBoatCabinPhoto = apps.get_model('config_api', 'ConfigBoatCabinPhoto')
    ConfigBoatSector = apps.get_model('config_api', 'ConfigBoatSector')

    # Nome do setor → foto, por navio (a foto pode existir sem cabine nenhuma).
    fotos = {}
    for f in ConfigBoatCabinPhoto.objects.all():
        fotos[(f.boat_id, (f.category or '').strip())] = f.image

    nomes = set(fotos.keys())
    for c in ConfigShipCabin.objects.filter(boat__isnull=False, itinerary__isnull=True):
        nome = (c.category or '').strip()
        if nome:
            nomes.add((c.boat_id, nome))

    ConfigBoatSector.objects.bulk_create([
        ConfigBoatSector(boat_id=boat_id, name=nome, image=fotos.get((boat_id, nome)) or None)
        for boat_id, nome in sorted(nomes)
    ])


def desfazer_setores(apps, schema_editor):
    """Volta cada setor para uma foto (quando tinha) — as cabines por navio não
    dá para recompor, porque as categorias delas deixaram de existir."""
    ConfigBoatCabinPhoto = apps.get_model('config_api', 'ConfigBoatCabinPhoto')
    ConfigBoatSector = apps.get_model('config_api', 'ConfigBoatSector')
    ConfigBoatCabinPhoto.objects.bulk_create([
        ConfigBoatCabinPhoto(boat_id=s.boat_id, category=s.name, image=s.image)
        for s in ConfigBoatSector.objects.exclude(image='').exclude(image=None)
    ])


def enxugar_modelo_padrao(apps, schema_editor):
    """O modelo padrão guarda só as CATEGORIAS: tira o setor e junta o repetido."""
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    vistas = set()
    for c in ConfigShipCabin.objects.filter(boat__isnull=True, itinerary__isnull=True).order_by('id'):
        chave = c.name.strip().lower()
        if chave in vistas:
            c.delete()
            continue
        vistas.add(chave)
        if c.category:
            c.category = ''
            c.save(update_fields=['category'])


def apagar_cabines_por_navio(apps, schema_editor):
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    ConfigShipCabin.objects.filter(boat__isnull=False).delete()


def nada(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('config_api', '0124_foto_por_categoria_de_cabine'),
    ]

    operations = [
        migrations.CreateModel(
            name='ConfigBoatSector',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=200, verbose_name='Setor')),
                ('image', models.ImageField(blank=True, null=True, storage=core.storages.public_media_storage,
                                            upload_to=config_api.models.cabin_photo_path, verbose_name='Foto')),
                ('boat', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                           related_name='sectors', to='config_api.configboat')),
            ],
            options={
                'verbose_name': 'Setor de cabines',
                'verbose_name_plural': 'Setores de cabines',
                'ordering': ['name'],
            },
        ),
        migrations.AddConstraint(
            model_name='configboatsector',
            constraint=models.UniqueConstraint(fields=('boat', 'name'), name='uniq_setor_do_navio'),
        ),
        migrations.RunPython(criar_setores, desfazer_setores),
        migrations.RunPython(enxugar_modelo_padrao, nada),
        migrations.RunPython(apagar_cabines_por_navio, nada),

        # ── PostgreSQL: descarrega os gatilhos pendentes antes do ALTER ──
        # Os três RunPython acima mexem em LINHAS de `config_api_configshipcabin`
        # (o último apaga as cabines por navio). No Postgres as checagens de chave
        # estrangeira são DEFERRABLE INITIALLY DEFERRED: ficam pendentes até o fim
        # da transação. Vem então o `RemoveField(boat)`, que é um ALTER TABLE na
        # MESMA tabela, na MESMA transação — e o banco recusa:
        #
        #   cannot ALTER TABLE "config_api_configshipcabin"
        #   because it has pending trigger events
        #
        # `SET CONSTRAINTS ALL IMMEDIATE` obriga essas checagens a acontecerem
        # agora, esvaziando a fila. Depois disso o ALTER passa.
        #
        # Isto não apareceu em desenvolvimento porque o SQLite não tem gatilho
        # adiantado, e no servidor de dev não há cabines cadastradas — o DELETE
        # não mexia em linha nenhuma e não deixava nada pendente. Só a produção,
        # com dados reais, tinha o que enfileirar. (05/09, API fora do ar 40 min.)
        operacao_descarregar_gatilhos(),

        # Só agora as colunas somem.
        migrations.RemoveConstraint(model_name='configshipcabin', name='uniq_navio_cabin'),
        migrations.RemoveConstraint(model_name='configshipcabin', name='uniq_global_cabin'),
        migrations.RemoveField(model_name='configshipcabin', name='boat'),
        migrations.AddConstraint(
            model_name='configshipcabin',
            constraint=models.UniqueConstraint(condition=models.Q(('itinerary__isnull', True)),
                                               fields=('category', 'name'), name='uniq_global_cabin'),
        ),
        migrations.AlterModelOptions(
            name='configshipcabin',
            options={'ordering': ['category', 'name'], 'verbose_name': 'Categoria de cabine',
                     'verbose_name_plural': 'Categorias de cabine'},
        ),
        migrations.DeleteModel(name='ConfigBoatCabinPhoto'),
    ]
