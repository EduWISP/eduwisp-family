# SPDX-License-Identifier: AGPL-3.0-or-later
"""La scuola non vede il controllo familiare, anche sulla stessa installazione (ADR-0024).

Il modulo famiglia fa parte del progetto scuola e può girare sullo stesso server e sullo
stesso database della scuola. La separazione «la scuola non vede il GPS» non è di deployment
ma di **accesso ai dati**. Dal 2026-12-11 l'amministrazione è divisa in due siti (ADR-0031):
``/school`` e ``/family``. Questi test bloccano ogni regressione su quattro garanzie:

1. nessun modello del controllo familiare è nell'amministrazione scuola (né in quella
   predefinita di Django): stanno solo in ``/family``;
2. chi amministra la scuola senza essere superuser non entra in ``/family``;
3. anche dove si entra in ``/family``, posizioni e luoghi sono cifrati: il pannello non
   mostra mai coordinate in chiaro;
4. l'API è filtrata per familiare: nessun ruolo della scuola — neppure un superuser — vede
   un figlio di cui non è familiare, né la sua posizione.
"""

from datetime import UTC, datetime

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from eduwisp_api.models import AppToken
from eduwisp_users import due_passaggi, totp
from eduwisp_users.admin_sites import family_admin, school_admin
from eduwisp_users.models import Membership, Organization, Role
from rest_framework.test import APIClient

from eduwisp_family import models as fam
from eduwisp_family import services

from .test_family import P, familiare, telefono

pytestmark = pytest.mark.django_db


@pytest.fixture
def famiglia():
    madre, api_madre = familiare("madre")
    r = api_madre.post(P + "figli", {"nome": "Luca", "data_nascita": "2013-05-10"}, format="json")
    assert r.status_code == 201
    return {"madre": madre, "api": api_madre, "figlio": r.json()["id"]}


def api_per(user):
    """Dà all'utente la 2FA e un token d'app, e restituisce un client già autenticato."""
    segreto, _ = due_passaggi.inizia(user)
    due_passaggi.conferma(user, totp.codice(segreto, totp.passo_attuale()))
    _, credenziale = AppToken.issue(user, "telefono")
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION="Bearer " + credenziale)
    return api


# Coordinate riconoscibili: se comparissero in una pagina, sarebbero in chiaro.
LAT, LON = 45.4642123, 9.1900456


def test_nessun_modello_famiglia_nell_admin_scuola():
    """I modelli di eduwisp_family stanno solo nel sito /family (ADR-0024, ADR-0031)."""
    for sito in (admin.site, school_admin):
        famiglia = sorted(
            m._meta.label for m in sito._registry if m._meta.app_label == "eduwisp_family"
        )
        assert famiglia == [], f"Modelli del controllo familiare esposti in {sito.name}: {famiglia}"
        # Difesa esplicita sui modelli sensibili, anche se rinominati in futuro.
        for modello in (fam.Child, fam.FamilyDevice, fam.LastLocation, fam.Place):
            assert modello not in sito._registry, f"{modello.__name__} non va in {sito.name}"
    assert school_admin._registry, "La verifica è utile solo se l'admin scuola registra qualcosa."
    assert fam.Child in family_admin._registry


@pytest.mark.parametrize("ruolo", [Role.SCHOOL_ADMIN, Role.IT_ADMIN])
def test_amministratore_scuola_non_entra_in_family(client, ruolo):
    """Chi amministra la scuola senza essere superuser entra in /school ma non in /family."""
    istituto = Organization.objects.create(name="Istituto di prova", slug="istituto-prova")
    utente = get_user_model().objects.create_user("dirigente", is_staff=True)
    Membership.objects.create(user=utente, organization=istituto, role=ruolo)
    client.force_login(utente)

    assert client.get("/school/").status_code == 200
    percorsi = ("/family/", "/family/eduwisp_family/lastlocation/", "/family/eduwisp_family/child/")
    for percorso in percorsi:
        r = client.get(percorso)
        assert r.status_code == 302 and "/login/" in r["Location"], percorso


def test_pannello_famiglia_non_mostra_coordinate(client, famiglia):
    """Posizioni e luoghi sono cifrati: anche il superuser in /family non vede coordinate."""
    _, device = telefono(famiglia["api"], famiglia["figlio"])
    pos = fam.LastLocation.scrivi(device, LAT, LON, 12, datetime.now(UTC))
    luogo = fam.Place(child_id=famiglia["figlio"])
    luogo.scrivi({"nome": "casa", "lat": LAT, "lon": LON, "raggio": 100})
    luogo.save()
    assert pos.leggi()["lat"] == LAT  # la posizione c'è davvero, solo cifrata

    client.force_login(get_user_model().objects.create_superuser("gestore", "g@example.org", "x"))
    pagine = [
        "/family/eduwisp_family/lastlocation/",
        f"/family/eduwisp_family/lastlocation/{pos.pk}/change/",
        "/family/eduwisp_family/place/",
        f"/family/eduwisp_family/place/{luogo.pk}/change/",
    ]
    for pagina in pagine:
        r = client.get(pagina)
        assert r.status_code == 200, pagina
        testo = r.content.decode()
        for valore in (str(LAT), str(LON), "45.464", "9.190"):
            assert valore not in testo, f"Coordinate in chiaro in {pagina}"


def test_superuser_scuola_non_vede_figli_altrui(famiglia):
    """Un superuser (ruolo scuola/piattaforma) che non è familiare non vede alcun figlio."""
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    f = famiglia["figlio"]

    staff = get_user_model().objects.create_superuser("preside", "preside@scuola.example", "x")
    api_staff = api_per(staff)

    # Né il filtro di servizio né l'API mostrano figli di cui non si è familiari.
    assert list(services.children_for(staff)) == []
    assert api_staff.get(P + "figli").json()["figli"] == []
    assert api_staff.get(f"{P}figli/{f}").status_code == 404
    # In particolare: nessun accesso alla posizione in tempo reale di un figlio altrui.
    assert api_staff.post(f"{P}telefoni/{device.pk}/segui").status_code == 404
    assert api_staff.get(f"{P}telefoni/{device.pk}").status_code in (404, 405)


def test_posizione_solo_al_familiare(famiglia):
    """La posizione è visibile al familiare e a nessun altro, e non esce in chiaro altrove."""
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    _, api_altro = familiare("estraneo")
    # Il familiare può chiedere di seguire il proprio figlio...
    assert famiglia["api"].post(f"{P}telefoni/{device.pk}/segui").status_code in (200, 204)
    # ...un estraneo no.
    assert api_altro.post(f"{P}telefoni/{device.pk}/segui").status_code == 404
    # La posizione è cifrata a riposo (ADR-0025): il campo salvato non è leggibile in chiaro.
    pos = fam.LastLocation.scrivi(device, LAT, LON, 12, datetime.now(UTC))
    for valore in ("lat", "lon", str(LAT), str(LON)):
        assert valore not in pos.data_encrypted
