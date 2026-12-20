# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Accesso dell'app Genitore per l'istanza solo-famiglia (ADR-0022, ADR-0031)."""

import pytest
from django.contrib.auth import get_user_model
from eduwisp_users.models import AppToken
from rest_framework.test import APIRequestFactory, force_authenticate

from eduwisp_family import urls_accesso
from eduwisp_family.accesso import Esci, Io

pytestmark = pytest.mark.django_db
fab = APIRequestFactory()


def _genitore(nome="genitore"):
    user = get_user_model().objects.create_user(nome)
    token, _ = AppToken.issue(user, "telefono")
    return user, token


def test_io_mostra_utente_senza_scuola():
    user, token = _genitore()
    req = fab.get("/io")
    force_authenticate(req, user=user, token=token)
    r = Io.as_view()(req)
    assert r.status_code == 200
    assert r.data["utente"]["nome"] == "genitore"
    assert r.data["utente"]["amministratore"] is False
    # Famiglia senza Membership scolastica: nessun ruolo, nessun menu scuola.
    assert r.data["ruoli"] == []
    assert r.data["ruolo_attuale"] is None
    assert r.data["coordinatore_di"] == []
    assert r.data["menu"] == []


def test_esci_revoca_il_token():
    user, token = _genitore()
    req = fab.post("/esci")
    force_authenticate(req, user=user, token=token)
    r = Esci.as_view()(req)
    assert r.status_code == 204
    token.refresh_from_db()
    assert token.revoked is True


def test_urls_accesso_hanno_tutti_i_percorsi():
    nomi = {p.name for p in urls_accesso.urlpatterns}
    assert {"accedi", "accedi_codice", "sicurezza", "sicurezza_totp", "esci", "io"} <= nomi
