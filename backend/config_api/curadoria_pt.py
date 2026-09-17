"""O QUE A FONTE AUTOMÁTICA ERRA — a curadoria dos nomes em português.

Os nomes em português vêm de fora (ver `management/commands/gerar_nomes_em_portugues.py`):
do GeoNames para estados e cidades, do padrão pt-BR para países. As duas fontes
são boas no geral e erradas em casos específicos, e o erro sempre tem a mesma
cara: **português de Portugal** ("Vietname", "Irão", "Quinxassa") ou **nome que
não é tradução nenhuma** (o GeoNames devolve "Victoria" como nome português de
Hong Kong e "Chaozhou" para Maoming — outra cidade).

Quem vende viagem escreve "Pequim", "Istambul" e "Nova York". Não escreve
"Pionguiangue" nem "Fuquiém". Por isso esta tabela existe e por isso ela manda:
é ela que decide nos casos em que a fonte automática não serve.

COMO ISTO É USADO

Só na GERAÇÃO do mapa de nomes (`config_api/data/nomes_pt.json`). Quem aplica a
renomeação lê o arquivo pronto, e o arquivo já vem curado — assim o servidor de
produção aplica exatamente o mesmo resultado que o desenvolvimento, sem
internet e sem depender de nada que possa mudar de resposta amanhã.

COMO ACRESCENTAR UM CASO

  · nome ruim que deve ficar como está → `BLOQUEIOS`
  · nome ruim que deve virar outro     → `TROCAS`
  · país                               → `PAISES`

Depois rode `python manage.py gerar_nomes_em_portugues` e confira o diff do
arquivo gerado.
"""

#: PAÍSES — O NOME QUE CADA SIGLA ISO DEVE TER. Os 249, não só os que mudam.
#:
#: País é o único nível em que a renomeação acha o lugar pela SIGLA, e não pelo
#: nome (ver `nomesEmPortugues.achar_lugar`) — o nome do país é o que se quer
#: trocar, então procurar por ele seria circular. Isso tem uma consequência
#: prática que só aparece em servidor: **o nome que está lá não importa**. Se o
#: catálogo de um servidor tiver "Netherlands" onde este tem "Holanda", uma
#: tabela com apenas os nomes que mudam NO DESENVOLVIMENTO não conserta aquele
#: servidor — ele fica com o inglês para sempre. Com os 249 aqui, cada sigla
#: recebe o nome certo venha de onde vier o catálogo.
#:
#: A lista nasceu do catálogo depois da passada de pt-BR. Os nomes vinham do
#: `mledoze/countries`, que traz a tradução — em português de PORTUGAL:
#: "Vietname", "Irão", "Polónia". A passada corrigiu 42, de três tipos: a
#: variante brasileira, o erro de digitação que estava no catálogo
#: ("Azerbeijão", "São Vincente") e a ambiguidade que atrapalha de verdade
#: (havia "Ilhas Virgens" e "Ilhas Virgens dos Estados Unidos": qual é a
#: britânica?).
#:
#: O que foi DEIXADO como está, de propósito: "Holanda" (é como se vende, e é
#: português), "Palestina", "Hong Kong", "Macau", "Bahrein", "Kiribati",
#: "Burkina Faso", "Anguilla" e "República Democrática do Congo" — o padrão
#: pt-BR sugere outro nome para cada um ("Países Baixos", "Territórios
#: palestinos", "Hong Kong, RAE da China", "Barein", "Quiribati", "Burquina
#: Faso", "Anguila", "Congo - Kinshasa"), e nenhum deles é o nome que alguém
#: usa aqui.
#:
#: Mudou de nome de verdade (um país se renomeou)? Troque aqui e rode
#: `gerar_nomes_em_portugues`.
PAISES = {
    'AD': 'Andorra',
    'AE': 'Emirados Árabes Unidos',
    'AF': 'Afeganistão',
    'AG': 'Antígua e Barbuda',
    'AI': 'Anguilla',
    'AL': 'Albânia',
    'AM': 'Armênia',
    'AO': 'Angola',
    'AQ': 'Antártida',
    'AR': 'Argentina',
    'AS': 'Samoa Americana',
    'AT': 'Áustria',
    'AU': 'Austrália',
    'AW': 'Aruba',
    'AX': 'Ilhas Aland',
    'AZ': 'Azerbaijão',
    'BA': 'Bósnia e Herzegovina',
    'BB': 'Barbados',
    'BD': 'Bangladesh',
    'BE': 'Bélgica',
    'BF': 'Burkina Faso',
    'BG': 'Bulgária',
    'BH': 'Bahrein',
    'BI': 'Burundi',
    'BJ': 'Benin',
    'BL': 'São Bartolomeu',
    'BM': 'Bermudas',
    'BN': 'Brunei',
    'BO': 'Bolívia',
    'BQ': 'Países Baixos Caribenhos',
    'BR': 'Brasil',
    'BS': 'Bahamas',
    'BT': 'Butão',
    'BV': 'Ilha Bouvet',
    'BW': 'Botsuana',
    'BY': 'Bielorrússia',
    'BZ': 'Belize',
    'CA': 'Canadá',
    'CC': 'Ilhas Cocos (Keeling)',
    'CD': 'República Democrática do Congo',
    'CF': 'República Centro-Africana',
    'CG': 'República do Congo',
    'CH': 'Suíça',
    'CI': 'Costa do Marfim',
    'CK': 'Ilhas Cook',
    'CL': 'Chile',
    'CM': 'Camarões',
    'CN': 'China',
    'CO': 'Colômbia',
    'CR': 'Costa Rica',
    'CU': 'Cuba',
    'CV': 'Cabo Verde',
    'CW': 'Curaçao',
    'CX': 'Ilha do Natal',
    'CY': 'Chipre',
    'CZ': 'República Tcheca',
    'DE': 'Alemanha',
    'DJ': 'Djibuti',
    'DK': 'Dinamarca',
    'DM': 'Dominica',
    'DO': 'República Dominicana',
    'DZ': 'Argélia',
    'EC': 'Equador',
    'EE': 'Estônia',
    'EG': 'Egito',
    'EH': 'Saara Ocidental',
    'ER': 'Eritreia',
    'ES': 'Espanha',
    'ET': 'Etiópia',
    'FI': 'Finlândia',
    'FJ': 'Fiji',
    'FK': 'Ilhas Malvinas',
    'FM': 'Micronésia',
    'FO': 'Ilhas Faroé',
    'FR': 'França',
    'GA': 'Gabão',
    'GB': 'Reino Unido',
    'GD': 'Granada',
    'GE': 'Geórgia',
    'GF': 'Guiana Francesa',
    'GG': 'Guernsey',
    'GH': 'Gana',
    'GI': 'Gibraltar',
    'GL': 'Groenlândia',
    'GM': 'Gâmbia',
    'GN': 'Guiné',
    'GP': 'Guadalupe',
    'GQ': 'Guiné Equatorial',
    'GR': 'Grécia',
    'GS': 'Ilhas Geórgia do Sul e Sandwich do Sul',
    'GT': 'Guatemala',
    'GU': 'Guam',
    'GW': 'Guiné-Bissau',
    'GY': 'Guiana',
    'HK': 'Hong Kong',
    'HM': 'Ilhas Heard e McDonald',
    'HN': 'Honduras',
    'HR': 'Croácia',
    'HT': 'Haiti',
    'HU': 'Hungria',
    'ID': 'Indonésia',
    'IE': 'Irlanda',
    'IL': 'Israel',
    'IM': 'Ilha de Man',
    'IN': 'Índia',
    'IO': 'Território Britânico do Oceano Índico',
    'IQ': 'Iraque',
    'IR': 'Irã',
    'IS': 'Islândia',
    'IT': 'Itália',
    'JE': 'Jersey',
    'JM': 'Jamaica',
    'JO': 'Jordânia',
    'JP': 'Japão',
    'KE': 'Quênia',
    'KG': 'Quirguistão',
    'KH': 'Camboja',
    'KI': 'Kiribati',
    'KM': 'Comores',
    'KN': 'São Cristóvão e Nevis',
    'KP': 'Coreia do Norte',
    'KR': 'Coreia do Sul',
    'KW': 'Kuwait',
    'KY': 'Ilhas Cayman',
    'KZ': 'Cazaquistão',
    'LA': 'Laos',
    'LB': 'Líbano',
    'LC': 'Santa Lúcia',
    'LI': 'Liechtenstein',
    'LK': 'Sri Lanka',
    'LR': 'Libéria',
    'LS': 'Lesoto',
    'LT': 'Lituânia',
    'LU': 'Luxemburgo',
    'LV': 'Letônia',
    'LY': 'Líbia',
    'MA': 'Marrocos',
    'MC': 'Mônaco',
    'MD': 'Moldávia',
    'ME': 'Montenegro',
    'MG': 'Madagascar',
    'MH': 'Ilhas Marshall',
    'MK': 'Macedônia do Norte',
    'ML': 'Mali',
    'MM': 'Mianmar',
    'MN': 'Mongólia',
    'MO': 'Macau',
    'MP': 'Ilhas Marianas do Norte',
    'MQ': 'Martinica',
    'MR': 'Mauritânia',
    'MS': 'Montserrat',
    'MT': 'Malta',
    'MU': 'Maurício',
    'MV': 'Maldivas',
    'MW': 'Malaui',
    'MX': 'México',
    'MY': 'Malásia',
    'MZ': 'Moçambique',
    'NA': 'Namíbia',
    'NC': 'Nova Caledônia',
    'NE': 'Níger',
    'NF': 'Ilha Norfolk',
    'NG': 'Nigéria',
    'NI': 'Nicarágua',
    'NL': 'Holanda',
    'NO': 'Noruega',
    'NP': 'Nepal',
    'NR': 'Nauru',
    'NU': 'Niue',
    'NZ': 'Nova Zelândia',
    'OM': 'Omã',
    'PA': 'Panamá',
    'PE': 'Peru',
    'PF': 'Polinésia Francesa',
    'PG': 'Papua-Nova Guiné',
    'PH': 'Filipinas',
    'PK': 'Paquistão',
    'PL': 'Polônia',
    'PM': 'São Pedro e Miquelão',
    'PN': 'Ilhas Pitcairn',
    'PR': 'Porto Rico',
    'PS': 'Palestina',
    'PT': 'Portugal',
    'PW': 'Palau',
    'PY': 'Paraguai',
    'QA': 'Catar',
    'RE': 'Reunião',
    'RO': 'Romênia',
    'RS': 'Sérvia',
    'RU': 'Rússia',
    'RW': 'Ruanda',
    'SA': 'Arábia Saudita',
    'SB': 'Ilhas Salomão',
    'SC': 'Seicheles',
    'SD': 'Sudão',
    'SE': 'Suécia',
    'SG': 'Singapura',
    'SH': 'Santa Helena, Ascensão e Tristão da Cunha',
    'SI': 'Eslovênia',
    'SJ': 'Svalbard e Jan Mayen',
    'SK': 'Eslováquia',
    'SL': 'Serra Leoa',
    'SM': 'San Marino',
    'SN': 'Senegal',
    'SO': 'Somália',
    'SR': 'Suriname',
    'SS': 'Sudão do Sul',
    'ST': 'São Tomé e Príncipe',
    'SV': 'El Salvador',
    'SX': 'Sint Maarten',
    'SY': 'Síria',
    'SZ': 'Suazilândia',
    'TC': 'Ilhas Turcas e Caicos',
    'TD': 'Chade',
    'TF': 'Terras Austrais e Antárticas Francesas',
    'TG': 'Togo',
    'TH': 'Tailândia',
    'TJ': 'Tadjiquistão',
    'TK': 'Tokelau',
    'TL': 'Timor-Leste',
    'TM': 'Turcomenistão',
    'TN': 'Tunísia',
    'TO': 'Tonga',
    'TR': 'Turquia',
    'TT': 'Trinidad e Tobago',
    'TV': 'Tuvalu',
    'TW': 'Taiwan',
    'TZ': 'Tanzânia',
    'UA': 'Ucrânia',
    'UG': 'Uganda',
    'UM': 'Ilhas Menores Distantes dos Estados Unidos',
    'US': 'Estados Unidos',
    'UY': 'Uruguai',
    'UZ': 'Uzbequistão',
    'VA': 'Cidade do Vaticano',
    'VC': 'São Vicente e Granadinas',
    'VE': 'Venezuela',
    'VG': 'Ilhas Virgens Britânicas',
    'VI': 'Ilhas Virgens Americanas',
    'VN': 'Vietnã',
    'VU': 'Vanuatu',
    'WF': 'Wallis e Futuna',
    'WS': 'Samoa',
    'XK': 'Kosovo',
    'YE': 'Iêmen',
    'YT': 'Mayotte',
    'ZA': 'África do Sul',
    'ZM': 'Zâmbia',
    'ZW': 'Zimbábue',
}

#: NOMES QUE NÃO ENTRAM — a cidade/estado fica com o nome que já tem.
#:
#: A chave é o nome ATUAL (como está no catálogo) e o valor é o nome recusado
#: (ou a lista deles, quando a fonte tem mais de uma proposta ruim para o mesmo
#: lugar). O nome recusado fica escrito aqui para a recusa ser auditável:
#: quem ler a tabela vê o que a fonte propôs e por que não serviu. Se amanhã o GeoNames propuser outro nome para a
#: mesma cidade, ele passa — o bloqueio é do nome, não da cidade.
BLOQUEIOS = {
    # Não é tradução: é outra cidade, ou o nome antigo, ou a capital de dentro.
    'Hong Kong':        'Victoria',
    'Maoming':          'Chaozhou',
    'Chattogram':       'Chittagong',
    'Prayagraj':        'Allahabad',
    'Gqeberha':         'Porto Elizabeth',
    'Ciudad Juárez':    'Juárez',
    'Callao':           'El Callao',
    'Yekaterinburg':    'Ekaterinburg',
    'Sholapur':         'Solapur',
    'Bordeaux':         'Bordéus',        # aqui se vende Bordeaux
    # Transliteração portuguesa que aqui ninguém escreve.
    'Karachi':          'Carachi',
    'Kinshasa':         'Quinxassa',
    'Pyongyang':        'Pionguiangue',
    'Yangon':           'Rangum',
    'Mashhad':          'Mexed',
    'Peshawar':         'Pexauar',
    'Fuzhou':           'Fucheu',
    'Tbilisi':          'Tiblíssi',
    'Ghāziābād':        'Gaziabade',
    'Kazan':            'Cazã',
    'Kharkiv':          'Carcóvia',
    'Surat':            'Surate',
    'Navi Mumbai':      'Nova Bombaim',
    'New Taipei City':  'Nova Taipé',
    'Córdoba':          'Córdova',        # a de Argentina se vende como Córdoba
    # ── Estados: transliteração que aqui ninguém escreve ────────────────────
    # Os estados americanos são o caso mais claro: "Connecticut" se escreve
    # Connecticut, e o roteiro que diga "Coneticute" perde a confiança de quem
    # lê. Os que o Brasil REALMENTE traduz (Alasca, Havaí, Carolina do Norte,
    # Nova York…) passam normalmente — não estão aqui.
    'Connecticut':      'Coneticute',
    'Delaware':         'Delauare',
    'Illinois':         'Ilinóis',
    'Iowa':             'Iova',
    'Kansas':           'Cansas',
    'Louisiana':        'Luisiana',
    'Michigan':         'Michigão',
    'Minnesota':        'Minesota',
    'Mississippi':      'Mississípi',
    'Missouri':         'Missúri',
    'Nebraska':         'Nebrasca',
    'Oklahoma':         'Oclaoma',
    'Tennessee':        'Tenessi',
    'Utah':             'Utá',
    'Vermont':          'Vermonte',
    'Rhode Island':     'Ilha de Rodes',      # Rodes é outra ilha, na Grécia
    # Índia, sudeste asiático e Oriente Médio: a fonte transliterou.
    'Andhra Pradesh':   'Andra Pradexe',
    'Arunachal Pradesh': 'Arunachal Pradexe',
    'Bihar':            'Biar',
    'Gujarat':          'Gujarate',
    'Himachal Pradesh': 'Himachal Pradexe',
    'Madhya Pradesh':   'Madia Pradexe',
    'Maharashtra':      'Maarastra',
    'Uttar Pradesh':    'Utar Pradexe',
    'Sindh':            'Sind',
    'Johor':            'Jor',
    'Kedah':            'Quedá',
    'Sabah':            'Sabá',
    'Bengkulu':         'Benculu',
    'Maluku':           'Maluco',
    'Central Sulawesi': 'Celebes Central',    # Celebes é o nome antigo da ilha
    'North Sulawesi':   'Celebes Setentrional',
    'Isfahan Province': 'Ispaão',
    'Kerman Province':  'Carmânia',
    # "Khorasan" virou "Coração" — a fonte traduziu o que não era tradução.
    'North Khorasan Province':  'Coração do Norte',
    'South Khorasan Province':  'Coração do Sul',
    'Razavi Khorasan Province': 'Coração Razavi',
    # ── Nome próprio que a fonte traduziu palavra por palavra ───────────────
    'La Libertad':      'Liberdade',
    'Madre de Dios':    'Madre de Deus',
    'Free State':       'Estado Livre',
    'Centre-Val de Loire': 'Centro',
    'Grand Est':        'Grande Leste',
    'Hauts-de-France':  'Altos da França',
    'Pays de la Loire': 'País do Loire',
    'Île-de-France':    'Ilha de França',
    'Rhône-Alpes':      'Auvérnia-Ródano-Alpes',   # é a região fundida, outro recorte
    'Oriental':         'A Oriental',
    # ── Nome que INCHA em vez de traduzir ───────────────────────────────────
    'Madeira':          'Região Autônoma da Madeira',
    'Phuket':           'Ilhas Phuket',
    'Coahuila':         'Coahuila de Zaragoza',
    'Nakhon Si Thammarat': 'Província de Nakhon Si Thammarat',
    'Nghệ An':          'Província de Nghe An',
    'Điện Biên':        'Província de Điện Biên',
    'Harghita County':  'Condado de Harghita',
    'Vaslui County':    'Condado de Vaslui',
    'Moquegua':         'Departamento de Moquegua',
    'Tacna':            'Departamento de Tacna',
    # ── Junta/separa a palavra sem traduzir nada ────────────────────────────
    'Bueng Kan':        'Bungkan',
    'Lopburi':          'Lop Buri',
    'Phang Nga':        'Phangnga',
    # ── Português de Portugal ───────────────────────────────────────────────
    'Autonomous Region in Muslim Mindanao': 'Região Autónoma do Mindanau Muçulmano',
    'Chernivtsi Oblast': 'Oblast de Čėrnivci',
    # ── O oblast não é a cidade ─────────────────────────────────────────────
    'Kyiv Oblast':      ('Kiev', 'Cidade de Kyiv'),
    'Nayarit':          'Naiarite',
    'Yucatán':          'Iucatã',
    'Aydın Province':   'Aidim',
    'Fujian':           'Fuquiém',
    'Sichuan':          'Sujuão',
    'Tianjin':          'Tianjim',
}

#: OS EXÔNIMOS QUE NINGUÉM RECONHECE — a cidade fica com o nome que tem.
#:
#: O português tem nome próprio para meia Europa, e boa parte dele saiu de uso:
#: "Edelberga" é Heidelberg, "Ratisbona" é Regensburg, "Aquisgrão" é Aachen,
#: "Oxónia" é Oxford, "Ruão" é Rouen. Estão corretos e estão em dicionário —
#: e um roteiro que diga "Edelberga" não é encontrado por ninguém. A régua aqui
#: é o RECONHECIMENTO: "Munique", "Colônia" e "Estrasburgo" passam porque são
#: como se vende; estes não.
EXONIMOS_FORA_DE_USO = {
    'DE|Heidelberg':    'Edelberga',
    'DE|Regensburg':    'Ratisbona',
    'DE|Aachen':        'Aquisgrão',
    'DE|Trier':         'Tréveris',
    'DE|Leipzig':       'Lípsia',
    'DE|Stuttgart':     'Estugarda',
    'DE|Nuremberg':     'Nuremberga',       # aqui se escreve Nuremberg
    'DE|Meissen':       'Meißen',
    'DE|Gotha':         'Gota',
    'FR|Orléans':       'Orleães',
    'FR|Rouen':         'Ruão',
    'FR|Perpignan':     'Perpinhã',
    'FR|Besançon':      'Besanção',
    'FR|Bédarieux':     'Bedarius',
    'FR|Val Thorens':   'Vale Thorens',
    'GB|Oxford':        'Oxónia',
    'NL|Maastricht':    'Mastrique',
    'NL|Dordrecht':     'Dordreque',
    'NL|Utrecht':       'Utreque',
    'NL|Arnhem':        'Arnhemia',
    'NL|Leiden':        'Leida',
    'HR|Dubrovnik':     'Dubrovnique',
    'KG|Bishkek':       'Bisqueque',
    'LA|Vientiane':     'Vienciana',
    'MM|Nay Pyi Taw':   'Naipidau',
    'JP|Nagasaki':      'Nangasaque',
    'JP|Hiroshima':     'Hiroxima',         # os dois existem; aqui se vende Hiroshima
    'IT|Alessandria':   'Alexandria',       # confunde com a do Egito
    'IT|Assisi':        'Assis',
    'IT|Cascia':        'Cássia',
    'IT|Pantelleria':   'Pantelária',
}

#: NOME QUE NÃO É TRADUÇÃO: é outra cidade, o nome oficial estendido, o nome
#: colonial de volta, um bairro, ou simplesmente erro de digitação da fonte.
RUIDO_DA_FONTE = {
    'IT|Lavello':               'Lavelo',
    'IT|Terento':               'Terenten',
    'IT|Moio Alcantara':        'Mojo Alcantara',
    'IT|Castello Lavazzo':      'Castellavazzo',
    'IT|Castel Vittorio':       'Castelvittorio',
    'IT|Belvedere Spinello':    'Belvedere di Spinello',
    'IT|Montegrosso':           "Montegrosso d'Asti",
    'IT|Fiumefreddo Sicilia':   'Fiumefreddo di Sicilia',
    'IT|Borgonovo Valtidone':   'Borgonovo Val Tidone',
    'IT|Reggio Calabria':       'Reggio di Calabria',
    'IT|Cantagallo':            'Cantagalo',
    'FR|Patrimonio':            'Patrimônio',
    'FR|Marchiennes':           'Marchienne',
    'FR|Vivario':               'Vivariu',
    'FR|Tiffauges':             'Tifauges',
    'FR|Saint-Yvi':             'Saint-Yvy',
    'FR|Bassillac':             'Bassilac',
    'DE|Freiburg':              'Freiburg im Breisgau',
    'DE|Halle (Saale)':         'Halle an der Saale',
    'DE|Sulzemoos':             'Sulzermoos',
    'DE|Rotenburg an der Fulda': 'Rotemburgo do Fulda',
    'GB|Sutton Coldfield':      'Royal Sutton Coldfield',
    'NL|Witmarsum':             'Wytmarsum',
    'IE|South Dublin':          'Condado de South Dublin',
    'IE|Portlaoise':            'Port Laoise',
    'RU|Velikiy Novgorod':      'Novgorod',            # é outra cidade
    'RU|Makhachkala':           'Mahackala',
    'RU|Bryansk':               'Brianski',
    'MD|Bender':                'Tighina',
    'MY|George Town':           'Penang',              # Penang é o estado
    'BZ|Belize City':           'Belize',              # Belize é o país
    'RW|Musanze':               'Ruhengeri',
    'ZA|Kariega':               'Uitenhage',
    'CI|Séguéla':               'Segu',
    'PK|Bahawalnagar':          'Bahawalpur',          # é outra cidade
    'LK|Sri Jayewardenepura Kotte': 'Kotte',
    'CN|Tongshan':              'Xuzhou',
    'CN|Lijiang':               'Cidade Antiga de Lijiang',
    'JP|Ichinomiya':            'Owari-ichinomiya',
    'JP|Honchō':                'Funabashi',
    'JP|Kakogawachō-honmachi':  'Kakogawa',
    'VN|Bà Ria':                'Thanh Pho Ba Ria',
    'VN|Trà Vinh':              'Thanh pho Tra Vinh',
    'VN|Đồng Xoài':             'Gjong Xoai',
    'PH|Magugpo Poblacion':     'Tagum',
    'MM|Pyay':                  'Prome',
    'MM|Taungoo':               'Taungû',
    'BB|Greenland':             'Groenlândia',         # é uma paróquia de Barbados
    "GD|Saint George's":        'Saint George.s',
    'HT|Jérémie':               'Jeremias',
    # ── a leva dos territórios que faltavam no catálogo ─────────────────────
    'MK|Skopje':                'Escópia',             # aqui se escreve Skopje
    'GG|Saint Peter Port':      'St Peter Port',       # abreviar não é traduzir
    'AS|Eastern District':      'Eastern',             # sobra um adjetivo inglês
    'AS|Western District':      'Western',
    'XK|Gjakovë':               'Gjakova',
    'XK|Mitrovicë':             'Mitrovica',
    'XK|Podujeva':              'Podujevo',
    'EH|Laayoune':              'El Aaiún',            # é o nome espanhol
    'CZ|Pilsen':                'Plzeň',               # aqui se escreve Pilsen
    'NR|Denigomodu District':   'distritos de Nauru',  # é a lista, não o distrito
    'KG|Manas':                 'Jalal-Abad',          # é outra cidade
    'CA|Greater Sudbury':       'Sudbury',
    'NG|Benin City':            'Benim',               # Benim é o país vizinho
    'PL|Wrocław':               'Breslávia',           # o nome alemão/antigo
    'PL|Szczecin':              'Estetino',
    'SD|Ad Dabbah':             'Al Dabbah',
    'BS|Port Nelson':           'Porto Nelson',
    'GE|Sokhumi':               'Sukhumi',
    'GE|Mtskheta':              'Mtscheta',
    'FR|Le Lardin-Saint-Lazare': 'Lardin-Saint-Lazare',  # tira o artigo, não traduz
    'FR|Champlitte':            'Champlite',
    # ── Grafia que PIORA: o sinal se perde ou vira duas letras ──────────────
    'AT|Güssing':               'Guessing',
    'AT|Schärding':             'Schaerding',
    'CH|Vandœuvres':            'Vendoeuvres',
    'DK|Åbybro':                'Aabybro',
    'TM|Änew':                  'Aenew',
    'CN|Xi’an':                 'Xian',
    'GR|Kalýves':               'Kalives',
    'GR|Pélla':                 'Pela',
    'GR|Sitia':                 'Siteía',
    'IL|Eilat':                 'Éilat',
    'IL|Qiryat Shmona':         'Qiryat-Chemoná',
    'AL|Laç':                   'Lach',
    'ET|Jijiga':                'Djidjiga',
    'UZ|Bukhara':               'Bucara',
    'NA|Windhoek':              'Vinduque',
    'CA|Vancouver':             'Vancôver',
    'CA|Ottawa':                'Otava',
    'CA|New Glasgow':           'Nova Glasgow',
    'AU|Central Coast':         'Costa Central',
    'AU|Sunshine Coast':        'Costa do Sunshine',   # traduziu metade
    'NG|Awka':                  'Avka',
    'IR|Shiraz':                'Xiraz',
    'LK|Puttalam':              'Putalão',
    'LK|Negombo':               'Negumbo',
    'KE|Siakago':               'Siacago',
    'KE|Mweiga':                'Mueiga',
    'KE|Masalani':              'Massalani',
    'NR|Baiti':                 'Baitsi',
    'ML|Ménaka':                'Menaca',
    'MR|Nouadhibou':            'Nouadibou',
    # ── Espanha: a fonte troca de língua (castelhano ↔ catalão ↔ basco) ────
    #
    # As cidades espanholas têm exônimo português de uso corrente — Sevilha,
    # Saragoça, Corunha, Valência, Múrcia, Palência, Tordesilhas — e é por isso
    # que a Espanha entra pela fonte automática. O preço é este: para as
    # cidades pequenas, o que a fonte chama de "português" é o nome na OUTRA
    # língua oficial da região ("Elche" → "Elx", "Calp" → "Calpe") ou uma
    # tradução ao pé da letra do nome próprio ("Tres Cantos" → "Três Cantos").
    'ES|Bilbao':                'Bilbau',
    'ES|Donostia / San Sebastián': 'São Sebastião',
    'ES|Gasteiz / Vitoria':     'Vitória',
    'ES|La Laguna':             'San Cristóbal de La Laguna',
    'ES|Las Palmas de Gran Canaria': 'Las Palmas',
    'ES|Elche':                 'Elx',
    'ES|Calp':                  'Calpe',
    'ES|Alcoy':                 'Alcoi',
    'ES|Alicante':              'Alacante',
    'ES|Crevillente':           'Crevillent',
    'ES|Castelló de la Plana':  'Castellón de la Plana',
    'ES|Peníscola':             'Penhíscola',
    'ES|Tres Cantos':           'Três Cantos',
    'ES|Ciudad Rodrigo':        'Cidade Rodrigo',
    'ES|Benquerencia':          'Bona Querencia',
    'ES|Alcañices':             'Alcanizes',
    'ES|Aldeadávila de la Ribera': 'Aldeiadávila da Ribera',
    'ES|Villarino de los Aires': 'Villarino dos Ares',
    'ES|Santa Eulària des Riu': 'Santa Eulalia del Río',
    "ES|Caldes d'Estrac":       'Caldas de Estrach',
    'ES|Sant Pere de Ribes':    'San Pedro de Ribas',
    "ES|Santa Cristina d'Aro":  'Santa Cristina de Aro',
    'ES|Markina-Xemein':        'Marquina-Jeméin',
    'ES|Vallehermosa':          'Vallehermoso',
    'ES|Valencia de Alcántara': 'Valência de Alcântara',
    'ES|Molina de Aragón':      'Molina de Aragão',
    'ES|Laujar de Andarax':     'Láujar de Andarax',
    # ── "State" que é parte do nome, não a palavra "estado" ────────────────
    'ZA|Free State':            ('Estado Livre', 'Free'),
}

#: A soma das três tabelas de recusa — é ela que o gerador consulta.
BLOQUEIOS = {**BLOQUEIOS, **EXONIMOS_FORA_DE_USO, **RUIDO_DA_FONTE}

#: NOMES ESCRITOS À MÃO — estes valem mais do que qualquer fonte.
#:
#: A chave é o nome ATUAL no catálogo. Serve para dois casos: o nome que a fonte
#: dá em português de Portugal e tem forma brasileira ("Salónica" →
#: "Tessalônica"), e o destino conhecido que a fonte não alcança.
TROCAS = {
    # ── o que a fonte escreve em português de Portugal ──────────────────────
    'GR|Thessaloníki':  'Tessalônica',    # a fonte diz "Salónica"
    'DK|Copenhagen':    'Copenhague',     # a fonte diz "Copenhaga"
    'FI|Helsinki':      'Helsinque',      # a fonte diz "Helsínquia"
    'NL|Rotterdam':     'Roterdã',        # a fonte diz "Roterdão"
    'IT|Genoa':         'Gênova',         # a fonte diz "Génova"
    'KH|Phnom Penh':    'Pnom Penh',      # a fonte diz "Pnom Pene"
    'US|New York City': 'Nova York',      # a fonte diz "Nova Iorque"
    'US|New York':      'Nova York',      # o estado
    'US|New Jersey':    'Nova Jersey',    # a fonte diz "Nova Jérsei"
    'US|New Orleans':   'Nova Orleans',   # a fonte diz "Nova Orleães"
    'ES|Galicia':       'Galícia',        # "Galiza" é de Portugal
    # ── o que a fonte erra ──────────────────────────────────────────────────
    'AT|Vienna':        'Viena',          # a fonte diz "Viana", que é outra cidade
    'EG|Giza Governorate': 'Gizé',        # a fonte diz "Guizé"
    'MD|Chișinău Municipality': 'Chișinău',   # a fonte perde os sinais
    'ES|Cadiz':         'Cádiz',          # falta o acento; "Cádis" é de Portugal
    # ── o que a exclusão por país deixaria de fora ──────────────────────────
    # Estes países não entram pela fonte automática (ver
    # `PAISES_SO_CURADOS` no gerador), e é aqui que o nome em português deles
    # é escrito, um por um.
    'PT|Lisbon':        'Lisboa',
    'US|Philadelphia':  'Filadélfia',
    'IN|Kolkata':       'Calcutá',
    'IN|New Delhi':     'Nova Delhi',
    'MX|Mexico City':   'Cidade do México',
    'UY|Montevideo':    'Montevidéu',
    'UY|Colonia del Sacramento': 'Colônia do Sacramento',
    'GT|Guatemala City': 'Cidade da Guatemala',
    'PA|Panama City':   'Cidade do Panamá',
    'CL|Santiago':      'Santiago do Chile',
    # ── destino conhecido que o corte de população deixaria de fora ─────────
    'CH|Luzern':        'Lucerna',
    'ES|Madrid':        'Madri',
    # ── estados que nem a fonte nem a regra da embalagem alcançam ──────────
    'BE|Brussels-Capital Region': 'Região de Bruxelas-Capital',
    'BE|East Flanders': 'Flandres Oriental',
    'BE|West Flanders': 'Flandres Ocidental',
    'CA|Ontario':       'Ontário',
    'CA|British Columbia': 'Colúmbia Britânica',
    'CA|Nova Scotia':   'Nova Escócia',
    'CA|Newfoundland and Labrador': 'Terra Nova e Labrador',
    'CA|Prince Edward Island': 'Ilha do Príncipe Eduardo',
    'CA|Northwest Territories': 'Territórios do Noroeste',
    'AU|New South Wales': 'Nova Gales do Sul',
    'AU|Western Australia': 'Austrália Ocidental',
    'AU|South Australia': 'Austrália Meridional',
    'AU|Northern Territory': 'Território do Norte',
    'AU|Tasmania':      'Tasmânia',
    'NZ|North Island':  'Ilha do Norte',
    'NZ|South Island':  'Ilha do Sul',
    'ZA|Free State':    'Estado Livre do Orange',
    'AR|Autonomous City Of Buenos Aires': 'Cidade de Buenos Aires',
    'AR|Buenos Aires Province': 'Buenos Aires',
    'CL|Magellan and the Chilean Antarctic Region': 'Magalhães e Antártica Chilena',
    'CN|Guangxi Zhuang Autonomous Region': 'Guangxi',
    'CN|Ningxia Hui Autonomous Region': 'Ningxia',
    'KR|North Gyeongsang Province': 'Gyeongsang do Norte',
    'KR|South Gyeongsang Province': 'Gyeongsang do Sul',
    'KR|North Jeolla Province': 'Jeolla do Norte',
    'KR|South Jeolla Province': 'Jeolla do Sul',
    'KR|South Chungcheong Province': 'Chungcheong do Sul',
    'UY|Montevideo Department': 'Montevidéu',   # a fonte diz "Department de Montevidéu"
    'BG|Sofia City Province': 'Cidade de Sófia',
    'SI|Ig Municipality': 'Ig',
    'VA|Vatican City':  'Cidade do Vaticano',
    'MC|Monaco':        'Mônaco',         # a fonte diz "Mónaco", de Portugal
    # ── a fonte devolve o nome começando em minúscula ──────────────────────
    'CH|canton of Zürich': 'Cantão de Zurique',   # a fonte diz "cantão Zurique"
    'SY|Damascus Governorate': 'Damasco',         # a fonte diz "província de Damasco"
    'ZA|KwaZulu-Natal': 'KwaZulu-Natal',
}
