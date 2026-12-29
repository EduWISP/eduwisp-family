# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Pagine pubbliche della registrazione dei genitori (ADR-0038).

Spente se l'istanza non abilita la registrazione (404). Nessun servizio esterno: contro i
programmi automatici bastano un campo esca, il limite di richieste di nginx e il tetto alle
richieste in sospeso.
"""

from django import forms
from django.conf import settings
from django.contrib.auth import password_validation
from django.core.mail import send_mail
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from . import registrazione

MINIMO_PASSWORD = 12
"""Come in produzione; vale anche se le impostazioni non hanno validatori (modulo pubblico)."""


class RegistratiForm(forms.Form):
    nome = forms.CharField(label=gettext_lazy("Nome"), max_length=60)
    email = forms.EmailField(label=gettext_lazy("Indirizzo email"), max_length=150)
    password = forms.CharField(
        label=gettext_lazy("Password"), widget=forms.PasswordInput, max_length=128
    )
    password2 = forms.CharField(
        label=gettext_lazy("Ripeti la password"), widget=forms.PasswordInput, max_length=128
    )
    dichiarazione = forms.BooleanField(
        label=gettext_lazy(
            "Dichiaro di essere maggiorenne e di esercitare la responsabilità genitoriale "
            "(o la tutela) sui figli che aggiungerò."
        )
    )
    # Campo esca: invisibile alle persone, i programmi automatici lo compilano.
    sito_web = forms.CharField(required=False, label=gettext_lazy("Lascia vuoto questo campo"))

    def clean(self):
        dati = super().clean()
        if dati.get("password") and dati.get("password") != dati.get("password2"):
            self.add_error("password2", gettext("Le due password non coincidono."))
        elif dati.get("password") and len(dati["password"]) < MINIMO_PASSWORD:
            self.add_error(
                "password", gettext("Usa almeno %(n)s caratteri.") % {"n": MINIMO_PASSWORD}
            )
        elif dati.get("password"):
            try:
                password_validation.validate_password(dati["password"])
            except forms.ValidationError as e:
                self.add_error("password", e)
        return dati


def _richiede_attiva():
    if not registrazione.attiva():
        raise Http404


def _link(request, token):
    percorso = reverse("eduwisp_family:registrati_conferma", args=[token])
    base = getattr(settings, "EDUWISP_PUBLIC_URL", "").rstrip("/")
    return base + percorso if base else request.build_absolute_uri(percorso)


@sensitive_post_parameters("password", "password2")
@csrf_protect
@never_cache
def registrati(request):
    _richiede_attiva()
    if request.method != "POST":
        return render(request, "eduwisp_family/registrati.html", {"form": RegistratiForm()})
    form = RegistratiForm(request.POST)
    if not form.is_valid():
        return render(request, "eduwisp_family/registrati.html", {"form": form})
    contesto = {"email": form.cleaned_data["email"]}
    if form.cleaned_data["sito_web"]:
        # Programma automatico: stessa risposta, nessun account.
        return render(request, "eduwisp_family/registrati_inviata.html", contesto)
    try:
        token = registrazione.richiedi(
            form.cleaned_data["nome"], form.cleaned_data["email"], form.cleaned_data["password"]
        )
    except registrazione.Piena:
        form.add_error(None, gettext("Troppe registrazioni in attesa: riprova tra qualche ora."))
        return render(request, "eduwisp_family/registrati.html", {"form": form})
    if token:
        link = _link(request, token)
        if registrazione.link_a_schermo():
            contesto["link"] = link
        else:
            send_mail(
                gettext("Conferma la registrazione a EduWISP"),
                gettext(
                    "Ciao %(nome)s,\n\n"
                    "per confermare il tuo indirizzo email apri questo link entro 48 ore:\n\n"
                    "%(link)s\n\n"
                    "Dopo la conferma, un amministratore approverà la registrazione e riceverai "
                    "un'altra email. Se non sei stato tu, ignora questo messaggio: senza conferma "
                    "la richiesta si cancella da sola.\n"
                )
                % {"nome": form.cleaned_data["nome"], "link": link},
                None,
                [form.cleaned_data["email"]],
                fail_silently=True,
            )
    return render(request, "eduwisp_family/registrati_inviata.html", contesto)


@csrf_protect
@never_cache
def conferma(request, token):
    """GET mostra un pulsante, POST conferma: i filtri antispam che aprono i link non bastano."""
    _richiede_attiva()
    if registrazione.da_token(token) is None:
        return render(request, "eduwisp_family/registrati_conferma.html", {"non_valido": True})
    if request.method == "POST":
        registrazione.conferma(token)
        return render(request, "eduwisp_family/registrati_conferma.html", {"confermata": True})
    return render(request, "eduwisp_family/registrati_conferma.html", {})
