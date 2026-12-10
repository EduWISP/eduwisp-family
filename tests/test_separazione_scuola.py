# SPDX-License-Identifier: AGPL-3.0-or-later
"""La scuola non vede il controllo familiare, anche sulla stessa installazione (ADR-0024).

Il modulo famiglia fa parte del progetto scuola e può girare sullo stesso server e sullo
stesso database della scuola. La separazione «la scuola non vede il GPS» non è di deployment
ma di **accesso ai dati**, ed è imposta da due controlli che questi test bloccano contro ogni
regressione:

1. nessun modello del controllo familiare è registrato nell'amministrazione di Django, così
   nemmeno chi amministra la piattaforma può vedere figli, telefoni o posizioni da lì;
2. l'accesso all'API è filtrato per familiare: nessun ruolo della scuola — neppure un
   superuser — vede un figlio di cui non è familiare, né la sua posizione.
"""

import pytest
from django.contrib import admin
from eduwisp_api.models import AppToken
from eduwisp_users import due_passaggi, totp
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


def test_nessun_modello_famiglia_nell_admin():
    """Nessun modello di eduwisp_family deve comparire nell'admin di Django (ADR-0024)."""
    registrati = {m._meta.label for m in admin.site._registry}
    famiglia = {
        m._meta.label for m in admin.site._registry if m._meta.app_label == "eduwisp_family"
    }
    assert famiglia == set(), (
        "Modelli del controllo familiare esposti nell'admin: "
        f"{sorted(famiglia)}. Contro ADR-0024: la scuola/piattaforma non deve vederli."
    )
    # Difesa esplicita sui modelli sensibili, anche se rinominati in futuro.
    for modello in (fam.Child, fam.FamilyDevice, fam.LastLocation, fam.Place):
        assert modello not in admin.site._registry, (
            f"{modello.__name__} non deve essere nell'admin."
        )
    assert registrati, "La verifica è utile solo se l'admin registra qualcosa."


def test_superuser_scuola_non_vede_figli_altrui(famiglia):
    """Un superuser (ruolo scuola/piattaforma) che non è familiare non vede alcun figlio."""
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    f = famiglia["figlio"]

    from django.contrib.auth import get_user_model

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
    pos = fam.LastLocation.objects.filter(device=device).first()
    if pos is not None:
        assert "lat" not in pos.data_encrypted and "lon" not in pos.data_encrypted
