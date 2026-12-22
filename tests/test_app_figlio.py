# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Dati per il QR della prima accensione (ADR-0039)."""

import pytest
from rest_framework.test import APIClient

from .test_family import P, familiare

pytestmark = pytest.mark.django_db


def test_senza_apk_pubblicato():
    _, api = familiare("mamma-qr")
    assert api.get(P + "app-figlio").json() == {"disponibile": False}


def test_con_apk_pubblicato(settings):
    settings.EDUWISP_FAMILY_CHILD_APP = {
        "download_url": "https://family.example/app/eduwisp-controllo-familiare.apk",
        "signature_checksum": "abc_DEF-123",
    }
    _, api = familiare("papa-qr")
    d = api.get(P + "app-figlio").json()
    assert d["disponibile"] is True
    assert d["componente"] == "org.eduwisp.family/.servizio.Amministratore"
    assert d["signature_checksum"] == "abc_DEF-123"


def test_solo_https_e_solo_genitori(settings):
    settings.EDUWISP_FAMILY_CHILD_APP = {
        "download_url": "http://x.example/a.apk",
        "signature_checksum": "x",
    }
    _, api = familiare("nonno-qr")
    assert api.get(P + "app-figlio").json() == {"disponibile": False}
    assert APIClient().get(P + "app-figlio").status_code in (401, 403)
