# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Registrazione dei genitori dal sito (ADR-0038).

Tre passi, e l'account resta spento finché non sono fatti tutti:

1. il genitore compila il modulo: nasce un utente **non attivo** e un token monouso;
2. apre il link ricevuto per email e conferma: l'indirizzo è verificato;
3. un amministratore dell'istanza approva la richiesta: l'account si accende.

Il token si conserva solo come hash e scade. Una richiesta mai confermata si cancella
alla scadenza, con il suo utente (minimizzazione). Con l'indirizzo di un account già
esistente non succede nulla, e la risposta è la stessa: il modulo non rivela chi è iscritto.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import mail_admins, send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext
from eduwisp_users.secrets import hash_secret, new_secret

from .models import GuardianSignup, impronta_codice_fiscale

VALIDITA = timedelta(hours=48)
"""Tempo per confermare l'indirizzo email."""
MAX_IN_SOSPESO = 200
"""Tetto alle richieste non ancora confermate: argine contro chi riempie il database."""


def attiva():
    """La registrazione è aperta solo dove l'istanza la abilita (spenta di default)."""
    return bool(getattr(settings, "EDUWISP_FAMILY_SIGNUP", False))


def link_a_schermo():
    """Solo negli ambienti di prova: il link di conferma si mostra invece di spedirlo."""
    return bool(getattr(settings, "EDUWISP_FAMILY_SIGNUP_SHOW_LINK", False))


def pulisci_scadute():
    """Cancella le richieste mai confermate e scadute, insieme ai loro utenti mai attivati."""
    scadute = GuardianSignup.objects.filter(
        email_verified_at__isnull=True, expires_at__lte=timezone.now()
    )
    utenti = list(scadute.values_list("user_id", flat=True))
    get_user_model().objects.filter(
        pk__in=utenti, is_active=False, last_login__isnull=True
    ).delete()


class Piena(Exception):
    """Troppe richieste in sospeso: si riprova più tardi."""


class NomeUtenteUsato(Exception):
    """Il nome utente scelto c'è già: il genitore ne sceglie un altro."""


def richiedi(
    nome, email, password, *, cognome="", nome_utente="", nascita=None, luogo="", codice=""
):
    """Crea l'utente spento e restituisce il token da mandare per email.

    Restituisce ``None`` se l'indirizzo o il codice fiscale sono già usati: chi chiama
    risponde come sempre, così la pagina non rivela chi è già registrato.
    """
    pulisci_scadute()
    email = email.strip().lower()
    nome_utente = (nome_utente or email).strip()
    User = get_user_model()
    if User.objects.filter(username__iexact=nome_utente).exists():
        raise NomeUtenteUsato
    if (
        User.objects.filter(username__iexact=email).exists()
        or User.objects.filter(email__iexact=email).exists()
        # Un'email altrui come nome utente: stessa risposta, senza dire che esiste.
        or ("@" in nome_utente and User.objects.filter(email__iexact=nome_utente).exists())
    ):
        return None
    if (
        codice
        and GuardianSignup.objects.filter(tax_code_digest=impronta_codice_fiscale(codice)).exists()
    ):
        return None
    if GuardianSignup.objects.filter(email_verified_at__isnull=True).count() >= MAX_IN_SOSPESO:
        raise Piena
    token = new_secret()
    adesso = timezone.now()
    with transaction.atomic():
        utente = User.objects.create_user(
            username=nome_utente,
            email=email,
            password=password,
            first_name=nome.strip(),
            last_name=cognome.strip(),
            is_active=False,
        )
        richiesta = GuardianSignup(
            user=utente,
            token_hash=hash_secret(token),
            expires_at=adesso + VALIDITA,
            adult_declared_at=adesso,
            birth_date=nascita,
            birth_place=luogo.strip(),
        )
        if codice:
            richiesta.imposta_codice_fiscale(codice)
        richiesta.save()
    return token


def da_token(token):
    """La richiesta ancora valida per questo token, o ``None``."""
    if not token or len(token) > 100:
        return None
    return (
        GuardianSignup.objects.select_related("user")
        .filter(
            token_hash=hash_secret(token),
            email_verified_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .first()
    )


def conferma(token):
    """Segna l'indirizzo come verificato (una volta sola) e avvisa gli amministratori."""
    richiesta = da_token(token)
    if richiesta is None:
        return None
    richiesta.email_verified_at = timezone.now()
    richiesta.token_hash = None
    richiesta.save(update_fields=["email_verified_at", "token_hash"])
    mail_admins(
        "Nuova registrazione di un genitore da approvare",
        "Un genitore ha confermato il proprio indirizzo email e attende l'approvazione.\n"
        "Si approva dall'amministrazione famiglia, alla voce «Registrazioni dei genitori».",
        fail_silently=True,
    )
    return richiesta


def approva(richiesta, da):
    """Accende l'account di un genitore con l'email già confermata."""
    if richiesta.email_verified_at is None or richiesta.approved_at is not None:
        return False
    with transaction.atomic():
        richiesta.approved_at = timezone.now()
        richiesta.approved_by = da
        richiesta.save(update_fields=["approved_at", "approved_by"])
        richiesta.user.is_active = True
        richiesta.user.save(update_fields=["is_active"])
    send_mail(
        gettext("Il tuo account EduWISP è attivo"),
        gettext(
            "Ciao %(nome)s,\n\n"
            "la tua registrazione è stata approvata. Accedi dall'app EduWISP Famiglia con il tuo "
            "indirizzo email e la password che hai scelto: al primo accesso l'app ti guiderà ad "
            "attivare la verifica in due passaggi.\n"
        )
        % {"nome": richiesta.user.first_name},
        None,
        [richiesta.user.email],
        fail_silently=True,
    )
    return True


def rifiuta(richiesta):
    """Cancella una richiesta non approvata, con il suo utente mai attivato."""
    if richiesta.approved_at is not None:
        return False
    richiesta.user.delete()
    return True
