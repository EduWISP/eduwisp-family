# SPDX-License-Identifier: AGPL-3.0-or-later
"""Registrazione dei genitori dal sito (ADR-0038)."""

import re
from datetime import timedelta

import pytest
from django.contrib.auth import authenticate, get_user_model
from django.core import mail
from django.utils import timezone

from eduwisp_family import registrazione
from eduwisp_family.models import GuardianSignup

pytestmark = pytest.mark.django_db

URL = "/registrati/"
PASSWORD = "Una-Password-Lunga-42"
DATI = {
    "nome": "Anna",
    "email": "Anna.Rossi@Example.org",
    "password": PASSWORD,
    "password2": PASSWORD,
    "dichiarazione": "on",
    "sito_web": "",
}


@pytest.fixture
def aperta(settings):
    settings.EDUWISP_FAMILY_SIGNUP = True
    settings.EDUWISP_FAMILY_SIGNUP_SHOW_LINK = False
    settings.ADMINS = [("Admin", "admin@example.org")]
    return settings


def _token_dalla_mail():
    return re.search(r"/registrati/conferma/([^/\s]+)/", mail.outbox[-1].body).group(1)


def test_spenta_di_default(client):
    assert client.get(URL).status_code == 404
    assert client.post(URL, DATI).status_code == 404
    assert client.get("/registrati/conferma/qualcosa/").status_code == 404


def test_percorso_completo(client, aperta):
    r = client.post(URL, DATI)
    assert r.status_code == 200 and "Controlla la posta" in r.content.decode()
    utente = get_user_model().objects.get(email="anna.rossi@example.org")
    assert utente.username == "anna.rossi@example.org" and not utente.is_active
    assert authenticate(username=utente.username, password=PASSWORD) is None

    token = _token_dalla_mail()
    richiesta = GuardianSignup.objects.get(user=utente)
    assert token not in richiesta.token_hash  # solo l'hash

    # GET mostra solo il pulsante: un filtro antispam che apre il link non conferma nulla.
    assert client.get(f"/registrati/conferma/{token}/").status_code == 200
    richiesta.refresh_from_db()
    assert richiesta.email_verified_at is None
    r = client.post(f"/registrati/conferma/{token}/")
    assert "Indirizzo confermato" in r.content.decode()
    richiesta.refresh_from_db()
    assert richiesta.email_verified_at and richiesta.token_hash is None
    assert any("da approvare" in m.subject for m in mail.outbox)  # avviso agli amministratori
    utente.refresh_from_db()
    assert not utente.is_active  # ancora spento finché non approva un amministratore

    # Il link è monouso.
    r = client.post(f"/registrati/conferma/{token}/")
    assert "Link non valido" in r.content.decode()

    admin_ = get_user_model().objects.create_superuser("gestore", "g@example.org", "x")
    assert registrazione.approva(richiesta, admin_)
    utente.refresh_from_db()
    assert utente.is_active
    assert authenticate(username=utente.username, password=PASSWORD) is not None
    assert mail.outbox[-1].to == ["anna.rossi@example.org"] and "attivo" in mail.outbox[-1].subject


def test_non_si_approva_senza_email_confermata(client, aperta):
    client.post(URL, DATI)
    richiesta = GuardianSignup.objects.get()
    admin_ = get_user_model().objects.create_superuser("gestore", "g@example.org", "x")
    assert not registrazione.approva(richiesta, admin_)
    assert not richiesta.user.is_active


def test_indirizzo_gia_usato_non_si_rivela(client, aperta):
    get_user_model().objects.create_user("esistente", email="anna.rossi@example.org")
    r = client.post(URL, DATI)
    assert r.status_code == 200 and "Controlla la posta" in r.content.decode()
    assert GuardianSignup.objects.count() == 0 and mail.outbox == []


def test_campo_esca(client, aperta):
    r = client.post(URL, {**DATI, "sito_web": "https://spam.example"})
    assert r.status_code == 200 and "Controlla la posta" in r.content.decode()
    assert GuardianSignup.objects.count() == 0 and mail.outbox == []


@pytest.mark.parametrize(
    "modifica",
    [
        {"dichiarazione": ""},
        {"password2": "diversa-Password-99"},
        {"password": "corta", "password2": "corta"},
        {"email": "non-una-email"},
    ],
)
def test_modulo_non_valido(client, aperta, modifica):
    r = client.post(URL, {**DATI, **modifica})
    assert r.status_code == 200 and 'role="alert"' in r.content.decode()
    assert GuardianSignup.objects.count() == 0


def test_link_scaduto_e_pulizia(client, aperta):
    client.post(URL, DATI)
    token = _token_dalla_mail()
    GuardianSignup.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    assert "Link non valido" in client.post(f"/registrati/conferma/{token}/").content.decode()
    registrazione.pulisci_scadute()
    assert GuardianSignup.objects.count() == 0
    assert not get_user_model().objects.filter(email="anna.rossi@example.org").exists()


def test_link_a_schermo_solo_se_abilitato(client, aperta):
    aperta.EDUWISP_FAMILY_SIGNUP_SHOW_LINK = True
    r = client.post(URL, DATI)
    assert "/registrati/conferma/" in r.content.decode()
    assert mail.outbox == []


def test_tetto_alle_richieste_in_sospeso(client, aperta, monkeypatch):
    monkeypatch.setattr(registrazione, "MAX_IN_SOSPESO", 1)
    client.post(URL, DATI)
    r = client.post(URL, {**DATI, "email": "altro@example.org"})
    assert "riprova" in r.content.decode()
    assert GuardianSignup.objects.count() == 1


def test_approvazione_dal_pannello_famiglia(client, aperta):
    client.post(URL, DATI)
    client.post(f"/registrati/conferma/{_token_dalla_mail()}/")
    richiesta = GuardianSignup.objects.get()
    client.force_login(get_user_model().objects.create_superuser("gestore", "g@example.org", "x"))
    elenco = "/family/eduwisp_family/guardiansignup/"
    assert "anna.rossi@example.org" in client.get(elenco).content.decode()
    client.post(elenco, {"action": "approva", "_selected_action": [richiesta.pk]})
    richiesta.refresh_from_db()
    assert richiesta.approved_at is not None and richiesta.user.is_active


def test_rifiuto_cancella_l_utente(client, aperta):
    client.post(URL, DATI)
    richiesta = GuardianSignup.objects.get()
    assert registrazione.rifiuta(richiesta)
    assert not get_user_model().objects.filter(email="anna.rossi@example.org").exists()
