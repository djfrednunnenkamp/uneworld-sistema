from rest_framework.permissions import BasePermission
from .models import UserPermissions

PERMISSION_FIELDS = [
    # Legado (mantidos para compatibilidade — não exibidos na UI de permissões)
    'manage_users',
    'manage_settings',
    'view_audit_log',
    'log_view',
    # Visão Geral (Dashboard)
    'dashboard_view_passengers',
    'dashboard_view_lists',
    'dashboard_view_enrollments',
    'dashboard_view_birthdays',
    # Log de e-mails
    'email_log_view',
    'email_log_preview',
    'email_resend_actions',
    # Passageiros
    'passengers_view_basic',
    'passengers_view_full',
    'passengers_edit',
    'passengers_delete',
    'passengers_download_docs',
    'passengers_upload_docs',
    'passengers_view_logs',
    # Agências
    'agencies_view',
    'agencies_edit',
    'agencies_delete',
    'agencies_import',
    'agencies_export',
    'agencies_view_logs',
    # Fornecedores
    'fornecedores_view',
    'fornecedores_create',
    'fornecedores_edit',
    'fornecedores_status',
    'fornecedores_delete',
    'fornecedores_import',
    'fornecedores_export',
    'fornecedores_view_logs',
    # Contratos
    'contracts_view',
    'contracts_edit',
    'contracts_delete',
    'contracts_view_logs',
    'contracts_change_seller',
    'contracts_edit_exchange_rate',
    'contracts_custom_clauses',
    'contracts_optionals_price',
    'contracts_clauses_edit',
    'contracts_review',
    'contracts_invoice_view',
    'contracts_invoice',
    'contracts_book_occupied',
    'contratos_sign',
    # Reservas
    'reservas_view',
    'reservas_create',
    'reservas_create_agency',
    'reservas_cancel',
    'reservas_view_all',
    'reservas_overbook',
    'reservas_delete',
    'reservas_over_reserved',
    'reservas_over_capacity',
    'reservas_view_availability',
    # Comissões dos vendedores
    'commissions_view',
    'commissions_view_all',
    'commissions_export',
    'panels_view',
    'panels_view_values',
    # Financeiro
    'financeiro_view',
    'financeiro_receivables',
    'financeiro_payables',
    'financeiro_cashflow',
    'financeiro_past',
    'financeiro_settle',
    # Roteiros
    'roteiros_view',
    'roteiros_open',
    'roteiros_edit',
    'roteiros_create',
    'roteiros_delete',
    'roteiros_view_logs',
    'roteiros_publish',
    'roteiros_edit_published',
    'roteiros_docs_view',
    'roteiros_docs_view_own',
    'roteiros_docs_create',
    'roteiros_docs_edit',
    'roteiros_docs_delete',
    'roteiros_docs_delete_own',
    'roteiros_images_from_gallery',
    'roteiros_laminas_edit',
    'roteiros_videos_edit',
    # Tirar de um roteiro uma cláusula PADRÃO (a da estrelinha): é abrir mão de
    # uma regra que a casa decidiu que vale para todos os contratos.
    'roteiros_clausulas_padrao',
    # Botões de IA do roteiro (um por botão)
    'roteiros_ia_roteiro',
    'roteiros_ia_diaadia',
    'roteiros_ia_info',
    'roteiros_ia_voos',
    'roteiros_ia_hoteis',
    'roteiros_ia_veiculos',
    'roteiros_ia_pontos',
    'roteiros_ia_slides',
    # As ações em lote da lista de roteiros, uma permissão por botão.
    'roteiros_lote_visibilidade',
    'roteiros_lote_selo',
    'roteiros_lote_bagagem',
    'roteiros_lote_reservas',
    'roteiros_lote_arredondamento',
    'roteiros_lote_pagamentos',
    # Contatos (departamentos + pessoas da página pública /contato)
    'contacts_view',
    'contacts_create',
    'contacts_edit',
    'contacts_delete',
    # Treinamentos (vídeos/palestras exibidos na página pública /treinamentos-uneworld)
    'trainings_view',
    'trainings_create',
    'trainings_edit',
    'trainings_delete',
    'trainings_publish',
    # Conteúdo da home (textos e imagens da página inicial do site)
    'home_content_view',
    'home_content_edit',
    # Leads (contatos deixados nos formulários do site público)
    'leads_view',
    'leads_edit',
    'leads_delete',
    'leads_export',
    # Currículos (o "Trabalhe conosco" do site)
    'curriculos_view',
    'curriculos_edit',
    'curriculos_delete',
    'curriculos_export',
    # Lâminas
    'laminas_view',
    'laminas_agency_logo',
    'laminas_agency',
    # Meus Documentos (Drive pessoal)
    'documentos_view',
    'documentos_create',
    'documentos_upload',
    'documentos_upload_any',
    'documentos_edit',
    'documentos_share',
    'documentos_receive',
    'documentos_delete',
    'documentos_purge',
    'documentos_public_link',
    'documentos_empresa_view', 'documentos_empresa_upload', 'documentos_empresa_edit_any',
    # Galeria
    'gallery_view',
    'gallery_view_images',
    'gallery_view_videos',
    'gallery_view_laminas',
    'gallery_upload_images',
    'gallery_upload_videos',
    'gallery_upload_laminas',
    'gallery_delete_images',
    'gallery_delete_videos',
    'gallery_delete_laminas',
    'gallery_edit',
    'gallery_delete',
    # Listas de Passageiros
    'lists_view',
    'lists_edit',
    'lists_delete',
    'lists_view_logs',
    'lists_download',
    # Vouchers
    'voucher_view',
    'voucher_edit',
    'voucher_publish',
    'voucher_agency',
    'voucher_agency_past',
    'voucher_flight',
    'voucher_labels',
    # Combo pré-viagem: monta a pasta da viagem (impressos + arquivos do grupo).
    'voucher_combo',
    'voucher_past',
    # Passageiros na Lista
    'lists_passengers_add',
    'lists_passengers_edit',
    'lists_passengers_remove',
    # Calendário
    'calendar_view',
    'calendar_view_birthdays',
    'calendar_view_all_deadlines',
    # Guias
    'guides_view',
    # Usuários
    'users_view',
    'users_edit',
    'users_block',
    'users_delete',
    'users_manage_permissions',
    'users_set_password',
    'users_export',
    'users_view_logs',
    'users_storage_view',
    'users_storage_limit',
    # Arquivos de outra pessoa (o Drive dela, aberto pelo painel de Usuários)
    'users_files_view',
    'users_files_share',
    'users_files_delete',
    'users_files_bulk_delete',
    'log_page_views',
    # Configurações — acesso global
    'settings_view',
    'settings_csv_import',
    'settings_csv_export',
    'settings_view_logs',
    # Configurações — legado
    'settings_professions', 'settings_languages', 'settings_countries',
    'settings_genders', 'settings_vaccines', 'settings_doc_types',
    'settings_prof_cards', 'settings_user_profiles',
    'settings_list_additionals', 'settings_crew_roles', 'settings_special_needs',
    # Passo a passo de acionamento do seguro (combo pré-viagem).
    'settings_insurance',
    # Configurações — granular
    'settings_insurance_view', 'settings_insurance_edit',
    'settings_special_needs_view', 'settings_special_needs_edit', 'settings_special_needs_delete', 'settings_special_needs_bulk_delete', 'settings_special_needs_bulk_import', 'settings_special_needs_export',
    'settings_allergies_view', 'settings_allergies_edit', 'settings_allergies_delete', 'settings_allergies_bulk_delete', 'settings_allergies_bulk_import', 'settings_allergies_export',
    'settings_professions_view', 'settings_professions_edit', 'settings_professions_delete', 'settings_professions_bulk_delete', 'settings_professions_bulk_import', 'settings_professions_import_web', 'settings_professions_export',
    'settings_languages_view', 'settings_languages_edit', 'settings_languages_delete', 'settings_languages_bulk_delete', 'settings_languages_bulk_import', 'settings_languages_import_web', 'settings_languages_export',
    'settings_countries_view', 'settings_countries_edit', 'settings_countries_delete', 'settings_countries_bulk_delete', 'settings_countries_bulk_import', 'settings_countries_import_web', 'settings_countries_export',
    'settings_genders_view', 'settings_genders_edit', 'settings_genders_delete', 'settings_genders_bulk_delete', 'settings_genders_bulk_import', 'settings_genders_export',
    'settings_vaccines_view', 'settings_vaccines_edit', 'settings_vaccines_delete', 'settings_vaccines_bulk_delete', 'settings_vaccines_bulk_import', 'settings_vaccines_import_web', 'settings_vaccines_export',
    'settings_doc_types_view', 'settings_doc_types_edit', 'settings_doc_types_delete', 'settings_doc_types_bulk_delete', 'settings_doc_types_bulk_import', 'settings_doc_types_export',
    'settings_prof_cards_view', 'settings_prof_cards_edit', 'settings_prof_cards_delete', 'settings_prof_cards_bulk_delete', 'settings_prof_cards_bulk_import', 'settings_prof_cards_import_web', 'settings_prof_cards_export',
    'settings_user_profiles_view', 'settings_user_profiles_edit', 'settings_user_profiles_delete', 'settings_user_profiles_bulk_import', 'settings_user_profiles_export',
    'settings_list_additionals_view', 'settings_list_additionals_edit', 'settings_list_additionals_delete', 'settings_list_additionals_bulk_delete', 'settings_list_additionals_bulk_import', 'settings_list_additionals_export',
    'settings_crew_roles_view', 'settings_crew_roles_edit', 'settings_crew_roles_delete', 'settings_crew_roles_bulk_delete', 'settings_crew_roles_bulk_import', 'settings_crew_roles_export',
    'settings_accommodations_view', 'settings_accommodations_edit', 'settings_accommodations_delete', 'settings_accommodations_bulk_delete', 'settings_accommodations_bulk_import', 'settings_accommodations_export',
    'settings_ship_cabins_view', 'settings_ship_cabins_edit', 'settings_ship_cabins_delete', 'settings_ship_cabins_bulk_import', 'settings_ship_cabins_export',
    'settings_airports_view', 'settings_airports_edit', 'settings_airports_delete', 'settings_airports_bulk_delete', 'settings_airports_bulk_import', 'settings_airports_import_web', 'settings_airports_export',
    'settings_airlines_view', 'settings_airlines_edit', 'settings_airlines_delete', 'settings_airlines_bulk_delete', 'settings_airlines_bulk_import', 'settings_airlines_import_web', 'settings_airlines_export',
    'settings_bus_maps_view', 'settings_bus_maps_edit', 'settings_bus_maps_delete', 'settings_bus_maps_bulk_import', 'settings_bus_maps_export',
    'settings_contract_clauses_view', 'settings_contract_clauses_edit', 'settings_contract_clauses_delete', 'settings_contract_clauses_bulk_import', 'settings_contract_clauses_export',
    'settings_payment_methods_view', 'settings_payment_methods_edit', 'settings_payment_methods_delete', 'settings_payment_methods_bulk_import', 'settings_payment_methods_export',
    'settings_doc_models_view', 'settings_doc_models_edit', 'settings_doc_models_publish',
    'settings_exchange_rates_view', 'settings_exchange_rates_edit', 'settings_exchange_rates_delete', 'settings_exchange_rates_advanced', 'settings_exchange_rates_rounding', 'settings_exchange_rates_update_now', 'settings_exchange_rates_bulk_import', 'settings_exchange_rates_export',
    'settings_terms_view', 'settings_terms_edit', 'settings_terms_bulk_import', 'settings_terms_export',
    'settings_operating_company_view', 'settings_operating_company_edit', 'settings_operating_company_bulk_import', 'settings_operating_company_export',
    'settings_itinerary_categories_view', 'settings_itinerary_categories_edit', 'settings_itinerary_categories_delete', 'settings_itinerary_categories_bulk_delete', 'settings_itinerary_categories_bulk_import', 'settings_itinerary_categories_export',
    'settings_maritime_companies_view', 'settings_maritime_companies_edit', 'settings_maritime_companies_delete',
    'settings_currencies_view', 'settings_currencies_edit', 'settings_currencies_delete',
    'settings_banks_view', 'settings_banks_edit', 'settings_banks_delete',
    'settings_ai_prompts_view', 'settings_ai_prompts_edit', 'settings_ai_prompts_delete',
    'settings_bank_account_types_view', 'settings_bank_account_types_edit', 'settings_bank_account_types_delete',
    'settings_cost_categories_view', 'settings_cost_categories_edit', 'settings_cost_categories_delete', 'settings_cost_categories_bulk_import', 'settings_cost_categories_export',
    'settings_job_roles_view', 'settings_job_roles_edit', 'settings_job_roles_delete',
    'settings_teams_view', 'settings_teams_edit', 'settings_teams_delete',
    'settings_flight_segments_view', 'settings_flight_segments_edit', 'settings_flight_segments_delete',
    'settings_flight_classes_view', 'settings_flight_classes_edit', 'settings_flight_classes_delete', 'settings_flight_classes_bulk_import', 'settings_flight_classes_export',
    'settings_inclusions_view', 'settings_inclusions_edit', 'settings_inclusions_delete', 'settings_inclusions_bulk_import', 'settings_inclusions_export',
    'settings_special_dates_view', 'settings_special_dates_edit', 'settings_special_dates_delete', 'settings_special_dates_bulk_import', 'settings_special_dates_export',
    'settings_hotels_view', 'settings_hotels_edit', 'settings_hotels_delete', 'settings_hotels_bulk_import', 'settings_hotels_export',
    'settings_boats_view', 'settings_boats_edit', 'settings_boats_delete', 'settings_boats_bulk_import', 'settings_boats_export',
    'settings_terrestre_companies_view', 'settings_terrestre_companies_edit', 'settings_terrestre_companies_delete', 'settings_terrestre_companies_bulk_import', 'settings_terrestre_companies_export',
    'settings_ai_connectors_view', 'settings_ai_connectors_edit', 'settings_ai_connectors_delete', 'settings_ai_connectors_bulk_import', 'settings_ai_connectors_export',
    # Operadora — por aba
    'settings_operating_company_dados_view', 'settings_operating_company_dados_edit',
    'settings_operating_company_pix_view', 'settings_operating_company_pix_edit',
    'settings_operating_company_assinatura_view', 'settings_operating_company_assinatura_edit',
    'settings_operating_company_logos_view', 'settings_operating_company_logos_edit',
    'settings_operating_company_cores_view', 'settings_operating_company_cores_edit',
    # Templates do Roteiro (permissão individual por template)
    'settings_tpl_general_view', 'settings_tpl_general_edit', 'settings_tpl_general_delete', 'settings_tpl_general_bulk_import', 'settings_tpl_general_export',
    'settings_tpl_included_view', 'settings_tpl_included_edit', 'settings_tpl_included_delete', 'settings_tpl_included_bulk_import', 'settings_tpl_included_export',
    'settings_tpl_not_included_view', 'settings_tpl_not_included_edit', 'settings_tpl_not_included_delete', 'settings_tpl_not_included_bulk_import', 'settings_tpl_not_included_export',
    'settings_tpl_optionals_view', 'settings_tpl_optionals_edit', 'settings_tpl_optionals_delete', 'settings_tpl_optionals_bulk_import', 'settings_tpl_optionals_export',
    'settings_tpl_documents_view', 'settings_tpl_documents_edit', 'settings_tpl_documents_delete', 'settings_tpl_documents_bulk_import', 'settings_tpl_documents_export',
    'settings_tpl_insurance_view', 'settings_tpl_insurance_edit', 'settings_tpl_insurance_delete', 'settings_tpl_insurance_bulk_import', 'settings_tpl_insurance_export',
    'settings_tpl_extras_view', 'settings_tpl_extras_edit', 'settings_tpl_extras_delete', 'settings_tpl_extras_bulk_import', 'settings_tpl_extras_export',
    'settings_tpl_lamina_view', 'settings_tpl_lamina_edit', 'settings_tpl_lamina_delete', 'settings_tpl_lamina_bulk_import', 'settings_tpl_lamina_export',
    'settings_tpl_flights_view', 'settings_tpl_flights_edit', 'settings_tpl_flights_delete', 'settings_tpl_flights_bulk_import', 'settings_tpl_flights_export',
    'settings_tpl_hotels_view', 'settings_tpl_hotels_edit', 'settings_tpl_hotels_delete', 'settings_tpl_hotels_bulk_import', 'settings_tpl_hotels_export',
    'settings_tpl_accommodation_view', 'settings_tpl_accommodation_edit', 'settings_tpl_accommodation_delete', 'settings_tpl_accommodation_bulk_import', 'settings_tpl_accommodation_export',
    'settings_tpl_terrestre_view', 'settings_tpl_terrestre_edit', 'settings_tpl_terrestre_delete', 'settings_tpl_terrestre_bulk_import', 'settings_tpl_terrestre_export',
    'settings_tpl_boat_view', 'settings_tpl_boat_edit', 'settings_tpl_boat_delete', 'settings_tpl_boat_bulk_import', 'settings_tpl_boat_export',
    'settings_tpl_weather_view', 'settings_tpl_weather_edit', 'settings_tpl_weather_delete', 'settings_tpl_weather_bulk_import', 'settings_tpl_weather_export',
    'settings_tpl_what_to_bring_view', 'settings_tpl_what_to_bring_edit', 'settings_tpl_what_to_bring_delete', 'settings_tpl_what_to_bring_bulk_import', 'settings_tpl_what_to_bring_export',
]

# Permissões que, se concedidas, fazem o usuário ser considerado "staff"
# (acesso administrativo — libera /usuarios, /configuracoes e /log no menu).
STAFF_PERMISSION_FIELDS = [
    # Legacy (mantidos para compatibilidade com usuários existentes).
    # view_audit_log/log_view foram retirados daqui de propósito: são chaves
    # de log aposentadas (somem da UI) e não devem mais marcar a pessoa como
    # "Administrador" — senão um usuário sem nenhuma permissão visível, mas com
    # esse campo ainda ligado no banco, aparece como admin sem ser.
    'manage_users', 'manage_settings',
    # Usuários
    'users_view', 'users_edit', 'users_block', 'users_delete', 'users_manage_permissions', 'users_set_password',
    'users_storage_view', 'users_storage_limit',
    'users_files_view', 'users_files_share', 'users_files_delete', 'users_files_bulk_delete',
    # Configurações
    'settings_view', 'settings_csv_import', 'settings_csv_export',
    'settings_professions', 'settings_languages', 'settings_countries',
    'settings_genders', 'settings_vaccines', 'settings_doc_types',
    'settings_prof_cards', 'settings_user_profiles',
    'settings_list_additionals', 'settings_crew_roles',
    'settings_professions_view', 'settings_professions_edit', 'settings_professions_delete', 'settings_professions_bulk_delete', 'settings_professions_bulk_import', 'settings_professions_import_web', 'settings_professions_export',
    'settings_languages_view', 'settings_languages_edit', 'settings_languages_delete', 'settings_languages_bulk_delete', 'settings_languages_bulk_import', 'settings_languages_import_web', 'settings_languages_export',
    'settings_countries_view', 'settings_countries_edit', 'settings_countries_delete', 'settings_countries_bulk_delete', 'settings_countries_bulk_import', 'settings_countries_import_web', 'settings_countries_export',
    'settings_genders_view', 'settings_genders_edit', 'settings_genders_delete', 'settings_genders_bulk_delete', 'settings_genders_bulk_import', 'settings_genders_export',
    'settings_vaccines_view', 'settings_vaccines_edit', 'settings_vaccines_delete', 'settings_vaccines_bulk_delete', 'settings_vaccines_bulk_import', 'settings_vaccines_import_web', 'settings_vaccines_export',
    'settings_doc_types_view', 'settings_doc_types_edit', 'settings_doc_types_delete', 'settings_doc_types_bulk_delete', 'settings_doc_types_bulk_import', 'settings_doc_types_export',
    'settings_prof_cards_view', 'settings_prof_cards_edit', 'settings_prof_cards_delete', 'settings_prof_cards_bulk_delete', 'settings_prof_cards_bulk_import', 'settings_prof_cards_import_web', 'settings_prof_cards_export',
    'settings_user_profiles_view', 'settings_user_profiles_edit', 'settings_user_profiles_delete', 'settings_user_profiles_bulk_import', 'settings_user_profiles_export',
    'settings_list_additionals_view', 'settings_list_additionals_edit', 'settings_list_additionals_delete', 'settings_list_additionals_bulk_delete', 'settings_list_additionals_bulk_import', 'settings_list_additionals_export',
    'settings_crew_roles_view', 'settings_crew_roles_edit', 'settings_crew_roles_delete', 'settings_crew_roles_bulk_delete', 'settings_crew_roles_bulk_import', 'settings_crew_roles_export',
    'settings_accommodations_view', 'settings_accommodations_edit', 'settings_accommodations_delete', 'settings_accommodations_bulk_delete', 'settings_accommodations_bulk_import', 'settings_accommodations_export',
    'settings_ship_cabins_view', 'settings_ship_cabins_edit', 'settings_ship_cabins_delete', 'settings_ship_cabins_bulk_import', 'settings_ship_cabins_export',
    'settings_airports_view', 'settings_airports_edit', 'settings_airports_delete', 'settings_airports_bulk_delete', 'settings_airports_bulk_import', 'settings_airports_import_web', 'settings_airports_export',
    'settings_airlines_view', 'settings_airlines_edit', 'settings_airlines_delete', 'settings_airlines_bulk_delete', 'settings_airlines_bulk_import', 'settings_airlines_import_web', 'settings_airlines_export',
    'settings_bus_maps_view', 'settings_bus_maps_edit', 'settings_bus_maps_delete', 'settings_bus_maps_bulk_import', 'settings_bus_maps_export',
    'settings_contract_clauses_view', 'settings_contract_clauses_edit', 'settings_contract_clauses_delete', 'settings_contract_clauses_bulk_import', 'settings_contract_clauses_export',
    'settings_payment_methods_view', 'settings_payment_methods_edit', 'settings_payment_methods_delete', 'settings_payment_methods_bulk_import', 'settings_payment_methods_export',
    'settings_doc_models_view', 'settings_doc_models_edit', 'settings_doc_models_publish',
    'settings_exchange_rates_view', 'settings_exchange_rates_edit', 'settings_exchange_rates_delete', 'settings_exchange_rates_advanced', 'settings_exchange_rates_rounding', 'settings_exchange_rates_update_now', 'settings_exchange_rates_bulk_import', 'settings_exchange_rates_export',
    'settings_terms_view', 'settings_terms_edit', 'settings_terms_bulk_import', 'settings_terms_export',
    'settings_operating_company_view', 'settings_operating_company_edit', 'settings_operating_company_bulk_import', 'settings_operating_company_export',
    'settings_itinerary_categories_view', 'settings_itinerary_categories_edit', 'settings_itinerary_categories_delete', 'settings_itinerary_categories_bulk_delete', 'settings_itinerary_categories_bulk_import', 'settings_itinerary_categories_export',
    'settings_maritime_companies_view', 'settings_maritime_companies_edit', 'settings_maritime_companies_delete',
    'settings_currencies_view', 'settings_currencies_edit', 'settings_currencies_delete',
    'settings_banks_view', 'settings_banks_edit', 'settings_banks_delete',
    'settings_ai_prompts_view', 'settings_ai_prompts_edit', 'settings_ai_prompts_delete',
    'settings_bank_account_types_view', 'settings_bank_account_types_edit', 'settings_bank_account_types_delete',
    'settings_cost_categories_view', 'settings_cost_categories_edit', 'settings_cost_categories_delete', 'settings_cost_categories_bulk_import', 'settings_cost_categories_export',
    'settings_job_roles_view', 'settings_job_roles_edit', 'settings_job_roles_delete',
    'settings_teams_view', 'settings_teams_edit', 'settings_teams_delete',
    'settings_flight_segments_view', 'settings_flight_segments_edit', 'settings_flight_segments_delete',
    'settings_flight_classes_view', 'settings_flight_classes_edit', 'settings_flight_classes_delete', 'settings_flight_classes_bulk_import', 'settings_flight_classes_export',
    'settings_inclusions_view', 'settings_inclusions_edit', 'settings_inclusions_delete', 'settings_inclusions_bulk_import', 'settings_inclusions_export',
    'settings_special_dates_view', 'settings_special_dates_edit', 'settings_special_dates_delete', 'settings_special_dates_bulk_import', 'settings_special_dates_export',
    'settings_hotels_view', 'settings_hotels_edit', 'settings_hotels_delete', 'settings_hotels_bulk_import', 'settings_hotels_export',
    'settings_boats_view', 'settings_boats_edit', 'settings_boats_delete', 'settings_boats_bulk_import', 'settings_boats_export',
    'settings_terrestre_companies_view', 'settings_terrestre_companies_edit', 'settings_terrestre_companies_delete', 'settings_terrestre_companies_bulk_import', 'settings_terrestre_companies_export',
    'settings_ai_connectors_view', 'settings_ai_connectors_edit', 'settings_ai_connectors_delete', 'settings_ai_connectors_bulk_import', 'settings_ai_connectors_export',
    # Operadora — por aba
    'settings_operating_company_dados_view', 'settings_operating_company_dados_edit',
    'settings_operating_company_pix_view', 'settings_operating_company_pix_edit',
    'settings_operating_company_assinatura_view', 'settings_operating_company_assinatura_edit',
    'settings_operating_company_logos_view', 'settings_operating_company_logos_edit',
    'settings_operating_company_cores_view', 'settings_operating_company_cores_edit',
    # Templates do Roteiro (permissão individual por template)
    'settings_tpl_general_view', 'settings_tpl_general_edit', 'settings_tpl_general_delete', 'settings_tpl_general_bulk_import', 'settings_tpl_general_export',
    'settings_tpl_included_view', 'settings_tpl_included_edit', 'settings_tpl_included_delete', 'settings_tpl_included_bulk_import', 'settings_tpl_included_export',
    'settings_tpl_not_included_view', 'settings_tpl_not_included_edit', 'settings_tpl_not_included_delete', 'settings_tpl_not_included_bulk_import', 'settings_tpl_not_included_export',
    'settings_tpl_optionals_view', 'settings_tpl_optionals_edit', 'settings_tpl_optionals_delete', 'settings_tpl_optionals_bulk_import', 'settings_tpl_optionals_export',
    'settings_tpl_documents_view', 'settings_tpl_documents_edit', 'settings_tpl_documents_delete', 'settings_tpl_documents_bulk_import', 'settings_tpl_documents_export',
    'settings_tpl_insurance_view', 'settings_tpl_insurance_edit', 'settings_tpl_insurance_delete', 'settings_tpl_insurance_bulk_import', 'settings_tpl_insurance_export',
    'settings_tpl_extras_view', 'settings_tpl_extras_edit', 'settings_tpl_extras_delete', 'settings_tpl_extras_bulk_import', 'settings_tpl_extras_export',
    'settings_tpl_lamina_view', 'settings_tpl_lamina_edit', 'settings_tpl_lamina_delete', 'settings_tpl_lamina_bulk_import', 'settings_tpl_lamina_export',
    'settings_tpl_flights_view', 'settings_tpl_flights_edit', 'settings_tpl_flights_delete', 'settings_tpl_flights_bulk_import', 'settings_tpl_flights_export',
    'settings_tpl_hotels_view', 'settings_tpl_hotels_edit', 'settings_tpl_hotels_delete', 'settings_tpl_hotels_bulk_import', 'settings_tpl_hotels_export',
    'settings_tpl_accommodation_view', 'settings_tpl_accommodation_edit', 'settings_tpl_accommodation_delete', 'settings_tpl_accommodation_bulk_import', 'settings_tpl_accommodation_export',
    'settings_tpl_terrestre_view', 'settings_tpl_terrestre_edit', 'settings_tpl_terrestre_delete', 'settings_tpl_terrestre_bulk_import', 'settings_tpl_terrestre_export',
    'settings_tpl_boat_view', 'settings_tpl_boat_edit', 'settings_tpl_boat_delete', 'settings_tpl_boat_bulk_import', 'settings_tpl_boat_export',
    'settings_tpl_weather_view', 'settings_tpl_weather_edit', 'settings_tpl_weather_delete', 'settings_tpl_weather_bulk_import', 'settings_tpl_weather_export',
    'settings_tpl_what_to_bring_view', 'settings_tpl_what_to_bring_edit', 'settings_tpl_what_to_bring_delete', 'settings_tpl_what_to_bring_bulk_import', 'settings_tpl_what_to_bring_export',
    # Log do sistema. log_view (acesso amplo legado) saiu: ver log não torna
    # ninguém Administrador. log_page_views continua porque é uma permissão
    # ativa e concedida de propósito.
    'log_page_views',
]


def get_user_permissions(user):
    """Retorna (criando se necessário) o registro de UserPermissions do usuário.

    Memoizado na instância do usuário: dentro de uma mesma request as checagens
    repetidas (permission class + view + serializer por linha) reutilizam a
    MESMA linha em vez de reler o banco a cada chamada. Aproveita também o
    `select_related('permissions')` quando o queryset já trouxe o registro."""
    cached = getattr(user, '_uw_perms_cache', None)
    if cached is not None:
        return cached
    try:
        perms = user.permissions
    except UserPermissions.DoesNotExist:
        perms, _ = UserPermissions.objects.get_or_create(user=user)
    user._uw_perms_cache = perms
    return perms


def _prefetched_memberships(user):
    """Lista de AgencyMember quando o queryset fez prefetch de
    'agency_memberships'; None quando não há prefetch (aí o chamador consulta o
    banco como sempre). Evita 1-3 queries por usuário nas listagens."""
    cache = getattr(user, '_prefetched_objects_cache', None)
    if cache is not None and 'agency_memberships' in cache:
        return list(cache['agency_memberships'])
    return None


def memberships_com_agencia(user):
    """As agências do usuário (objetos AgencyMember, com `.agency` pronto).

    Aproveita o prefetch da listagem quando ele existe. Escrever
    `user.agency_memberships.select_related('agency')` à mão DESCARTA o
    prefetch — cada chamada monta um queryset novo e vai ao banco. Numa lista
    de 2.100 usuários isso eram 2.100 consultas e ~2,5s só nisso."""
    membros = _prefetched_memberships(user)
    if membros is not None:
        return membros
    return list(user.agency_memberships.select_related('agency').all())


def permissoes_ligadas_em_lote(user_ids=None):
    """`{user_id: [permissão…]}` de todo mundo (ou só de `user_ids`), numa
    consulta só.

    A listagem precisa das permissões ligadas de cada linha. Perguntando uma a
    uma (`permissions_ligadas`), o Django monta um objeto de 465 colunas
    booleanas por usuário: com 2.100 usuários são ~1 milhão de conversões de
    tipo e outro tanto de `setattr`, e a resposta levava mais de um segundo —
    quase tudo isso, e nada de banco (o SQL em si leva milissegundos).

    Aqui a leitura é crua: uma consulta, tuplas, e os nomes montados no zip.
    Mesma resposta, cinco vezes mais rápido. `quote_name` mantém isso válido em
    SQLite (dev), Postgres e MySQL, que citam identificador de jeitos
    diferentes."""
    from django.db import connection
    from .models import UserPermissions

    citar = connection.ops.quote_name
    colunas = ', '.join(citar(campo) for campo in PERMISSION_FIELDS)
    sql = f'SELECT {citar("user_id")}, {colunas} FROM {citar(UserPermissions._meta.db_table)}'
    # Uma lista curta (a lixeira, o pop-up de um usuário) não precisa varrer as
    # 465 colunas de todo mundo — são 2.100 linhas para responder por quatro.
    parametros = []
    if user_ids is not None:
        ids = list(user_ids)
        if not ids:
            return {}
        sql += f' WHERE {citar("user_id")} IN ({", ".join(["%s"] * len(ids))})'
        parametros = ids
    with connection.cursor() as cursor:
        cursor.execute(sql, parametros)
        return {
            linha[0]: [campo for campo, ligada in zip(PERMISSION_FIELDS, linha[1:]) if ligada]
            for linha in cursor.fetchall()
        }


def permissions_ligadas(user):
    """Só os nomes das permissões LIGADAS — a forma enxuta para listagens.

    São 465 permissões; mandar o dicionário inteiro de cada usuário custava
    ~17 KB por linha (35 MB na lista de usuários deste sistema) para dizer
    quase sempre a mesma coisa: as ~22 que estão ligadas. O front reexpande
    para o dicionário completo (`api/index.js`), então quem consome não muda."""
    if user.is_superuser:
        return list(PERMISSION_FIELDS)
    perms = get_user_permissions(user)
    return [key for key in PERMISSION_FIELDS if getattr(perms, key, False)]


def permissions_dict(user):
    """Dict {permissão: bool} pronto para enviar ao frontend. Superusuário = tudo True."""
    if user.is_superuser:
        return {key: True for key in PERMISSION_FIELDS}
    perms = get_user_permissions(user)
    return {key: getattr(perms, key) for key in PERMISSION_FIELDS}


def has_any_perm(user, *perm_keys):
    """True se o usuário for superusuário ou tiver QUALQUER uma das permissões informadas."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    perms = get_user_permissions(user)
    return any(getattr(perms, key, False) for key in perm_keys)


def agency_scope_ids(user):
    """IDs das agências às quais o usuário pertence QUANDO ele é um 'usuário de
    agência' — membro de ao menos uma agência e SEM ser equipe interna (não staff
    nem superusuário). Nesse caso, o acesso a dados é limitado a essas agências.

    Retorna None quando NÃO há escopo (superusuário, equipe interna/staff, ou
    usuário sem nenhuma agência) — aí vê tudo, sujeito só às permissões normais."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    if user.is_superuser or user.is_staff:
        return None
    members = _prefetched_memberships(user)
    if members is not None:
        ids = [m.agency_id for m in members]
    else:
        ids = list(user.agency_memberships.values_list('agency_id', flat=True))
    return ids or None


def is_operadora_user(user):
    """True quando o usuário é uma conta EXTERNA de operadora — membro de ao menos
    uma agência do tipo 'operadora' e SEM ser equipe interna (não staff nem
    superusuário). Usado para restringir o que a operadora vê (ex.: galeria só
    com as lâminas padrão dos roteiros públicos e abertos)."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or user.is_staff:
        return False
    members = _prefetched_memberships(user)
    if members is not None:
        return any(m.agency.agency_type == 'operadora' for m in members)
    return user.agency_memberships.filter(agency__agency_type='operadora').exists()


def apply_profile(user, profile, actor=None):
    """Vincula o usuário ao perfil de permissão e copia as permissões dele.

    O vínculo é VIVO: ao editar o perfil nas Configurações, chamamos isto de novo
    para cada usuário vinculado, mantendo tudo sincronizado (ver
    PermissionProfileViewSet._reapply_to_linked_users).

    SEGURANÇA (A-01): quem NÃO é superusuário só concede as permissões que ele
    mesmo tem — inclusive via perfil. Sem esse filtro, um usuário com
    users_manage_permissions podia se autoatribuir (ou dar a outro) o perfil
    "Administrador" e escalar privilégios, contornando _filter_grantable_permissions.
    Passe `actor` (usuário da requisição) para aplicar esse limite. actor=None ou
    superusuário → aplicação plena (template completo; seeds/superadmin)."""
    if user.is_superuser:
        return
    perms = get_user_permissions(user)
    perms.profile = profile
    src = profile.permissions if (profile and isinstance(profile.permissions, dict)) else {}
    # Um perfil define o conjunto COMPLETO de permissões: chave AUSENTE no perfil
    # vale False (não mantém o valor antigo). Sem isso, permissões antigas do
    # usuário (ex.: um superadmin rebaixado) sobreviviam e ele seguia como staff.
    if actor is not None and not actor.is_superuser:
        # Não-super: só toca nas chaves que o ator pode conceder. As demais ficam
        # com o valor atual do alvo — nem escala (não dá o que não tem) nem rebaixa
        # o que ele não gerencia.
        actor_perms = get_user_permissions(actor)
        for key in PERMISSION_FIELDS:
            if getattr(actor_perms, key, False):
                setattr(perms, key, bool(src.get(key)))
    else:
        for key in PERMISSION_FIELDS:
            setattr(perms, key, bool(src.get(key)))
    perms.save()
    sync_is_staff(user)


def agency_admin_ids(user):
    """IDs das agências onde o usuário é ADMIN (AgencyMember.role='admin') e é um
    usuário de agência (não interno). Um admin de agência pode gerenciar os
    usuários dessas agências: criar, excluir, ajustar permissões (limitado às que
    ele próprio tem) e redefinir senha. Retorna [] para interno/superusuário —
    esses usam as permissões normais, não a via de admin de agência."""
    if not user or not getattr(user, 'is_authenticated', False):
        return []
    if user.is_superuser or user.is_staff:
        return []
    members = _prefetched_memberships(user)
    if members is not None:
        return [m.agency_id for m in members if m.role == 'admin']
    return list(user.agency_memberships.filter(role='admin').values_list('agency_id', flat=True))


def can_manage_agency_user(actor, target):
    """True se `actor` (admin de agência) pode gerenciar `target`: o alvo é membro
    de alguma agência administrada por `actor` e NÃO é interno (staff/superusuário).
    Nunca deixa um admin de agência mexer numa conta interna (fronteira de
    privilégio) nem em si mesmo por esta via."""
    if not target or target.is_superuser or target.is_staff:
        return False
    if actor and target.pk == actor.pk:
        return False
    ids = agency_admin_ids(actor)
    if not ids:
        return False
    return target.agency_memberships.filter(agency_id__in=ids).exists()


def drop_agency_memberships_if_internal(user):
    """Conta INTERNA (staff/superusuário) não é usuário de agência → remove os
    vínculos de agência dela. Sem isso, um usuário que foi de agência e virou
    interno continuava aparecendo como membro da agência."""
    if user and (user.is_staff or user.is_superuser):
        from django.apps import apps
        from audit.tracking import log_bulk_delete
        AgencyMember = apps.get_model('agencies', 'AgencyMember')
        members = list(AgencyMember.objects.filter(user=user))
        log_bulk_delete(members, model_name='AgencyMember', model_label='Membro de agência')
        AgencyMember.objects.filter(pk__in=[m.pk for m in members]).delete()


def sync_is_staff(user):
    """Recalcula user.is_staff a partir das permissões administrativas atuais."""
    if user.is_superuser:
        return
    perms = get_user_permissions(user)
    should_be_staff = any(getattr(perms, key) for key in STAFF_PERMISSION_FIELDS)
    if user.is_staff != should_be_staff:
        user.is_staff = should_be_staff
        user.save(update_fields=['is_staff'])


def RequirePermission(*perm_keys):
    """Factory de permission class do DRF: libera se o usuário tiver QUALQUER uma das permissões."""

    class _RequirePermission(BasePermission):
        message = 'Você não tem permissão para executar esta ação.'

        def has_permission(self, request, view):
            return has_any_perm(request.user, *perm_keys)

    return _RequirePermission


class IsSuperUser(BasePermission):
    """SÓ O SUPERUSUÁRIO. Sem permissão configurável, sem cascata.

    Serve ao punhado de ações que mexem no sistema inteiro de uma vez — baixar
    o catálogo de lugares do mundo, por exemplo. Não é questão de confiança: é
    que uma ação dessas roda por minutos, baixa centenas de megabytes e muda o
    que todo o resto usa; quem a dispara tem de ser quem responde pelo sistema,
    e não quem recebeu a permissão de mexer em Configurações.
    """
    message = 'Só o superusuário pode fazer isto.'

    def has_permission(self, request, view):
        u = getattr(request, 'user', None)
        return bool(u and u.is_authenticated and u.is_superuser)
