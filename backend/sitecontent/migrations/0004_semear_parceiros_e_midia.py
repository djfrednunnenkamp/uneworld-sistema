"""Carga inicial de "Parceiros e certificações" e "Na mídia".

As duas listas estavam escritas no código do site (`uneworld-lp`). Esta migração
as copia para o banco, para a tela da intranet já nascer preenchida com o que o
site mostra hoje. Os logos entram por `logo_external_url` (os arquivos moram no
WordPress antigo) — nenhum arquivo é baixado nem enviado no deploy.

Fotos de capa NÃO são semeadas: enquanto a lista estiver vazia, o site usa o
catálogo embutido nele.

Regras de migração do projeto (guia, "NENHUMA MIGRAÇÃO PODE DERRUBAR O
SERVIDOR"): só INSERT em tabela recém-criada, sem esquema junto; cada lista só é
semeada se a tabela estiver VAZIA (rodar de novo não duplica, e não ressuscita
o que alguém apagou); a volta é no-op.
"""
from django.db import migrations

# (nome, link, logo)
PARCEIROS = [
    ('Kompas', 'https://www.kompas.net/',
     'https://uneworld.com.br/wp-content/uploads/2025/12/kompas.png'),
    ('ABAV', 'http://www.abav.com.br/',
     'https://uneworld.com.br/wp-content/uploads/2022/12/ABAV-LOGO-300x150.png'),
    ('NCL', 'https://www.ncl.com/br/pt/',
     'https://uneworld.com.br/wp-content/uploads/2023/01/logo_ncl_-_Pesquisa_Google_-_Google_Chrome-removebg-preview.png'),
    ('Azamara', 'https://www.azamara.com/',
     'https://uneworld.com.br/wp-content/uploads/2023/01/logo_azamara_-_Pesquisa_Google_-_Google_Chrome-removebg-preview-300x130.png'),
    ('MSC', 'https://www.msccruzeiros.com.br/',
     'https://uneworld.com.br/wp-content/uploads/2023/01/logo_msc_-_Pesquisa_Google_-_Google_Chrome-removebg-preview-300x126.png'),
    ('RIU', 'https://www.riu.com/pt/home.jsp',
     'https://uneworld.com.br/wp-content/uploads/2023/01/logo_riu_hoteis_-_Pesquisa_Google_-_Google_Chrome-removebg-preview.png'),
    ('A-ROSA', 'https://www.a-rosa-resorts.de/en/',
     'https://uneworld.com.br/wp-content/uploads/2023/01/a_rosa_alva_cruzieros_-_Pesquisa_Google_-_Google_Chrome-removebg-preview-300x129.png'),
    ('IATA', 'https://www.iata.org/',
     'https://uneworld.com.br/wp-content/uploads/2022/12/IATA-LOGO-300x150.png'),
    ('UGART', 'https://www.ugart.com.br/',
     'https://uneworld.com.br/wp-content/uploads/2022/12/Design-sem-nome32-300x150.png'),
    ('EMBRATUR', 'https://embratur.com.br/',
     'https://uneworld.com.br/wp-content/uploads/2022/12/EMBRATUR-LOGO-300x150.png'),
    ('SINDETURSP', 'https://www.sindetursp.org.br/',
     'https://uneworld.com.br/wp-content/uploads/2023/01/Design_sem_nome-removebg-preview-300x150.png'),
]

# (veículo, título, link, logo)
NA_MIDIA = [
    ('Travel3', 'Uneworld chega oficialmente a Minas Gerais',
     'https://www.travel3.com.br/acontece-no-turismo/uneworld-chega-oficialmente-a-minas-gerais/',
     'https://uneworld.com.br/wp-content/uploads/2024/12/logo-travel3-2020.png'),
    ('Mídia', 'Uneworld comemora 33 anos de atividade e anuncia investimentos em novos mercados',
     'https://www.instagram.com/p/CwNfx57OcXm/',
     'https://uneworld.com.br/wp-content/uploads/2023/08/Design-sem-nome-92.png'),
    ('Mercado & Eventos', 'Uneworld celebra 33 anos de história com crescimento de 50% no primeiro semestre',
     'https://www.mercadoeeventos.com.br/noticias/agencias-e-operadoras/uneworld-celebra-33-anos-de-historia-com-crescimento-de-50-no-primeiro-semestre/',
     'https://uneworld.com.br/wp-content/uploads/2023/08/Design-sem-nome-94.png'),
    ('Panrotas', 'Uneworld celebra 33 anos com expansão em novos mercados',
     'https://www.panrotas.com.br/mercado/operadoras/2023/08/uneworld-celebra-33-anos-com-expansao-em-novos-mercados_199086.html',
     'https://uneworld.com.br/wp-content/uploads/2023/08/logo.png'),
    ('Panrotas', 'Operadoras formam pool para vender Tunísia no Brasil',
     'https://www.panrotas.com.br/mercado/operadoras/2023/01/operadoras-formam-pool-para-vender-tunisia-no-brasil_194485.html',
     'https://uneworld.com.br/wp-content/uploads/2023/08/logo.png'),
]


def semear(apps, schema_editor):
    SitePartner = apps.get_model('sitecontent', 'SitePartner')
    SitePressItem = apps.get_model('sitecontent', 'SitePressItem')

    if not SitePartner.objects.exists():
        SitePartner.objects.bulk_create([
            SitePartner(name=nome, link=link, logo_external_url=logo, order=i, is_active=True)
            for i, (nome, link, logo) in enumerate(PARCEIROS)
        ])

    if not SitePressItem.objects.exists():
        SitePressItem.objects.bulk_create([
            SitePressItem(outlet=veiculo, title=titulo, link=link, logo_external_url=logo,
                          order=i, is_active=True)
            for i, (veiculo, titulo, link, logo) in enumerate(NA_MIDIA)
        ])


class Migration(migrations.Migration):

    dependencies = [
        ('sitecontent', '0003_listas_do_site'),
    ]

    operations = [
        migrations.RunPython(semear, migrations.RunPython.noop),
    ]
