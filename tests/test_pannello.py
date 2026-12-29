# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Pannello web del genitore con l'interfaccia ad albero (ADR-0044)."""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from eduwisp_users import due_passaggi, totp

from eduwisp_family import services
from eduwisp_family.models import ExtraTimeRequest, RequestStatus

pytestmark = pytest.mark.django_db


def _genitore(nome, verifica=True):
    user = get_user_model().objects.create_user(nome, password="una-password-lunga")
    if verifica:
        segreto, _ = due_passaggi.inizia(user)
        due_passaggi.conferma(user, totp.codice(segreto, totp.passo_attuale()))
    c = Client()
    c.force_login(user)
    return user, c


def test_senza_accesso_va_alla_pagina_di_accesso():
    r = Client().get("/genitore/")
    assert r.status_code == 302 and r["Location"].startswith("/genitore/accedi/")


def test_pagina_di_accesso():
    assert Client().get("/genitore/accedi/").status_code == 200


def test_senza_verifica_in_due_passaggi_niente_dati():
    user, c = _genitore("senza", verifica=False)
    services.create_child(user, "Miky")
    r = c.get("/genitore/")
    assert r.status_code == 403
    assert "Miky" not in r.content.decode()


def test_albero_con_i_figli_e_attivita():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    r = c.get("/genitore/")
    testo = r.content.decode()
    assert r.status_code == 200
    assert 'role="tree"' in testo and "Attività recenti" in testo
    assert f"/genitore/figli/{figlio.pk}/posizione/" in testo


def test_schede_del_figlio_e_frammento():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    for scheda in ["riepilogo", "dispositivi", "regole", "posizione", "richieste"]:
        r = c.get(f"/genitore/figli/{figlio.pk}/{scheda}/")
        assert r.status_code == 200, scheda
    r = c.get(f"/genitore/figli/{figlio.pk}/regole/", HTTP_X_FRAMMENTO="1")
    testo = r.content.decode()
    assert "<html" not in testo and 'role="tablist"' in testo
    assert c.get(f"/genitore/figli/{figlio.pk}/altro/").status_code == 404


def test_un_genitore_non_vede_i_figli_degli_altri():
    altro, _ = _genitore("altro")
    figlio_altrui = services.create_child(altro, "Estraneo")
    _, c = _genitore("papa")
    assert "Estraneo" not in c.get("/genitore/").content.decode()
    assert c.get(f"/genitore/figli/{figlio_altrui.pk}/").status_code == 404
    assert c.post(f"/genitore/figli/{figlio_altrui.pk}/pausa/", {"minuti": "30"}).status_code == 404


def test_pausa_dal_pannello():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    r = c.post(f"/genitore/figli/{figlio.pk}/pausa/", {"minuti": "30"})
    assert r.status_code == 302
    figlio.rules.refresh_from_db()
    assert figlio.rules.pause_until is not None
    c.post(f"/genitore/figli/{figlio.pk}/pausa/", {"minuti": "0"})
    figlio.rules.refresh_from_db()
    assert figlio.rules.pause_until is None


def test_la_pausa_si_chiede_solo_con_post():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    assert c.get(f"/genitore/figli/{figlio.pk}/pausa/").status_code == 405


def test_decidere_una_richiesta_di_tempo_extra():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    richiesta = ExtraTimeRequest.objects.create(child=figlio, minutes=15)
    r = c.post(f"/genitore/richieste/{richiesta.pk}/", {"approva": "1"})
    assert r.status_code == 302
    richiesta.refresh_from_db()
    assert richiesta.status == RequestStatus.APPROVATA
    # Una richiesta già decisa non si decide di nuovo.
    assert c.post(f"/genitore/richieste/{richiesta.pk}/", {"approva": "0"}).status_code == 404


def test_la_posizione_si_registra_solo_nella_sua_scheda():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    c.get(f"/genitore/figli/{figlio.pk}/")
    assert figlio.location_views.count() == 0


def test_regole_dal_pannello():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    versione = figlio.rules.version
    r = c.post(
        f"/genitore/figli/{figlio.pk}/regole/salva/",
        {"limite": "90", "notte_dalle": "21:30", "notte_fino": "07:00", "approva_nuove": "1"},
    )
    assert r.status_code == 302
    figlio.rules.refresh_from_db()
    assert figlio.rules.daily_limit_minutes == 90
    assert figlio.rules.bedtime_start.strftime("%H:%M") == "21:30"
    assert figlio.rules.approve_new is True
    assert figlio.rules.block_calls is False
    assert figlio.rules.version > versione
    # Campi vuoti: nessun limite e nessuna notte.
    c.post(
        f"/genitore/figli/{figlio.pk}/regole/salva/",
        {"limite": "", "notte_dalle": "", "notte_fino": ""},
    )
    figlio.rules.refresh_from_db()
    assert figlio.rules.daily_limit_minutes is None
    assert figlio.rules.bedtime_start is None


def test_regole_non_valide_non_cambiano_nulla():
    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    for dati in (
        {"limite": "tanti"},
        {"limite": "2000"},
        {"notte_dalle": "22:00"},
        {"blocca_chiamate": "1"},  # nessun numero consentito
    ):
        r = c.post(f"/genitore/figli/{figlio.pk}/regole/salva/", dati, follow=True)
        assert r.status_code == 200
        assert 'role="alert"' in r.content.decode()
    figlio.rules.refresh_from_db()
    assert figlio.rules.daily_limit_minutes is None
    assert figlio.rules.bedtime_start is None
    assert figlio.rules.block_calls is False


def test_regole_solo_dei_propri_figli_e_solo_con_post():
    user, _ = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    _, altro = _genitore("altro")
    assert (
        altro.post(f"/genitore/figli/{figlio.pk}/regole/salva/", {"limite": "5"}).status_code == 404
    )
    _, c = _genitore("papa2")
    assert c.get(f"/genitore/figli/{figlio.pk}/regole/salva/").status_code == 405


def test_app_e_siti_dal_pannello():
    from datetime import date

    from django.utils import timezone

    from eduwisp_family.models import FamilyDevice

    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    figlio.birth_date = date(timezone.localdate().year - 12, 1, 1)
    figlio.save()
    d = FamilyDevice.objects.create(child=figlio, model="Tablet", secret_hash="x" * 64)
    d.installed_apps = {"com.gioco": "Gioco", "com.chat": "Chat"}
    d.blocked_apps = ["com.vecchia"]
    d.save()
    pagina = c.get(f"/genitore/figli/{figlio.pk}/app/").content.decode()
    assert "Gioco" in pagina and "limite:com.chat" in pagina
    r = c.post(
        f"/genitore/dispositivi/{d.pk}/app/salva/",
        {"bloccata": ["com.gioco", "com.estranea"], "limite:com.chat": "45"},
    )
    assert r.status_code == 302
    d.refresh_from_db()
    assert sorted(d.blocked_apps) == ["com.gioco", "com.vecchia"]  # la non installata resta
    assert d.app_limits == {"com.chat": 45}
    # Minuti non validi: niente cambia.
    c.post(f"/genitore/dispositivi/{d.pk}/app/salva/", {"limite:com.chat": "tanti"})
    d.refresh_from_db()
    assert d.app_limits == {"com.chat": 45}
    # Filtro dei siti.
    assert "Categorie bloccate" in c.get(f"/genitore/figli/{figlio.pk}/siti/").content.decode()
    c.post(
        f"/genitore/figli/{figlio.pk}/siti/salva/",
        {"categoria": ["adulti"], "consentiti": "wikipedia.org\n", "bloccati": "esempio.it"},
    )
    figlio.rules.refresh_from_db()
    w = figlio.rules.web
    assert w["consentiti"] == ["wikipedia.org"] and w["bloccati"] == ["esempio.it"]
    assert w["categorie"]["adulti"] is True and w["categorie"]["azzardo"] is False


def test_app_di_un_altro_genitore_non_si_toccano():
    from eduwisp_family.models import FamilyDevice

    altro, _ = _genitore("altro")
    suo = services.create_child(altro, "Sara")
    d = FamilyDevice.objects.create(child=suo, model="Tablet", secret_hash="y" * 64)
    _, c = _genitore("papa")
    assert c.post(f"/genitore/dispositivi/{d.pk}/app/salva/", {}).status_code == 404
    assert c.post(f"/genitore/figli/{suo.pk}/siti/salva/", {}).status_code == 404


def test_codice_numeri_e_richieste_di_siti_dal_pannello():
    from eduwisp_family.models import FamilyDevice, WebUnblockRequest

    user, c = _genitore("papa")
    figlio = services.create_child(user, "Miky")
    r = c.post(f"/genitore/figli/{figlio.pk}/codice/")
    assert r.status_code == 200 and "Codice per collegare" in r.content.decode()
    assert figlio.pairing_codes.count() == 1
    # Numeri sempre consentiti.
    c.post(f"/genitore/figli/{figlio.pk}/numeri/", {"nome": "Mamma", "numero": "+39 333 1234567"})
    numeri = services.numbers_for_child(figlio)
    assert [n["nome"] for n in numeri] == ["Mamma"]
    assert "Mamma" in c.get(f"/genitore/figli/{figlio.pk}/regole/").content.decode()
    c.post(f"/genitore/figli/{figlio.pk}/numeri/{numeri[0]['id']}/togli/")
    assert services.numbers_for_child(figlio) == []
    # Richiesta di aprire un sito.
    d = FamilyDevice.objects.create(child=figlio, model="Tablet", secret_hash="x" * 64)
    services.request_web_unblock(d, "esempio.it", "per la ricerca")
    richiesta = WebUnblockRequest.objects.get()
    assert "esempio.it" in c.get(f"/genitore/figli/{figlio.pk}/siti/").content.decode()
    c.post(f"/genitore/siti/{richiesta.pk}/", {"approva": "1"})
    richiesta.refresh_from_db()
    assert richiesta.status == "approved"
