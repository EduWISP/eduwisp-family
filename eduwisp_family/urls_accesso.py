# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Accesso dell'app Genitore quando famiglia gira senza eduwisp_api.

Da includere nel progetto SOLO se eduwisp_api non è installato, altrimenti è
l'api a servire questi stessi percorsi:
    path("", include("eduwisp_family.urls_accesso"))
"""

from django.urls import path
from eduwisp_users import apiauth  # viste di accesso comuni (modulo base)

from . import accesso

app_name = "eduwisp_family_accesso"

P = "api/app/v1/"
urlpatterns = [
    path(P + "accedi", apiauth.Accedi.as_view(), name="accedi"),
    path(P + "accedi/codice", apiauth.AccediCodice.as_view(), name="accedi_codice"),
    path(P + "sicurezza", apiauth.Sicurezza.as_view(), name="sicurezza"),
    path(P + "sicurezza/totp/<slug:azione>", apiauth.Sicurezza.as_view(), name="sicurezza_totp"),
    path(P + "esci", accesso.Esci.as_view(), name="esci"),
    path(P + "io", accesso.Io.as_view(), name="io"),
]
