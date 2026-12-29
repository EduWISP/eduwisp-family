# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Pannello web del genitore con l'interfaccia ad albero (ADR-0044, passo 1).

Pagine fatte dal server: albero dei figli a sinistra, schede in alto, attività
recenti in basso. Con JavaScript attivo, rami e schede si aprono senza ricaricare
la pagina (pannello.js chiede solo il frammento centrale); senza, tutto funziona
lo stesso con pagine intere. Gli stessi permessi dell'app Genitore: solo i propri
figli, verifica in due passaggi obbligatoria (ADR-0025).
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import LogoutView, redirect_to_login
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST
from eduwisp_users import due_passaggi
from eduwisp_users.auth import is_read_only_account
from eduwisp_users.web_due_passaggi import LoginConCodice

from . import filtro_web, services
from .models import (
    Alert,
    Child,
    ExtraTimeRequest,
    FamilyDevice,
    FamilyNumber,
    RequestStatus,
    WebUnblockRequest,
)
from .views import _figlio

SCHEDE = [
    ("riepilogo", gettext_lazy("Riepilogo")),
    ("dispositivi", gettext_lazy("Dispositivi")),
    ("regole", gettext_lazy("Regole")),
    ("app", gettext_lazy("App")),
    ("siti", gettext_lazy("Siti")),
    ("posizione", gettext_lazy("Posizione")),
    ("richieste", gettext_lazy("Richieste")),
]
PAUSE = [15, 30, 60, 120]


class Accedi(LoginConCodice):
    template_name = "eduwisp_family/pannello/accedi.html"
    redirect_authenticated_user = True
    next_page = "eduwisp_family:pannello"


class Esci(LogoutView):
    next_page = "eduwisp_family:accedi"


def _genitore(vista):
    """Accesso fatto, verifica in due passaggi attiva e almeno un figlio da seguire."""

    @wraps(vista)
    def controlla(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("eduwisp_family:accedi"))
        if not (is_read_only_account(request.user) or due_passaggi.attiva(request.user)):
            return render(request, "eduwisp_family/pannello/verifica.html", status=403)
        return vista(request, *args, **kwargs)

    return controlla


def _mio_figlio(request, pk):
    try:
        return services.child_for(request.user, pk)
    except Child.DoesNotExist:
        raise Http404 from None


def _sola_lettura(request):
    return is_read_only_account(request.user) or bool(request.session.get("vedi_come"))


def _attivita(figli):
    """Ultimi avvisi dei figli: una vista di quello che c'è già, non un registro nuovo."""
    return Alert.objects.filter(child__in=figli).select_related("child", "device")[:10]


def _pagina(request, modello, contesto):
    """Pagina intera, o solo il frammento centrale se lo chiede pannello.js."""
    figli = list(services.children_for(request.user))
    contesto = {
        "figli": figli,
        "attivita": _attivita(figli),
        "sola_lettura": _sola_lettura(request),
        "schede": SCHEDE,
        **contesto,
    }
    if request.headers.get("X-Frammento") == "1":
        return render(request, modello, contesto)
    return render(request, "eduwisp_family/pannello/base.html", contesto | {"modello": modello})


@_genitore
def pannello(request):
    now = timezone.now()
    figli = services.children_for(request.user)
    return _pagina(
        request,
        "eduwisp_family/pannello/_tutti.html",
        {"riepiloghi": [_figlio(c, now) for c in figli]},
    )


@_genitore
def figlio(request, pk, scheda="riepilogo", extra=None):
    if scheda not in dict(SCHEDE):
        raise Http404
    child = _mio_figlio(request, pk)
    # La posizione si legge (e l'accesso si registra) solo nella sua scheda.
    chi = request.user if scheda == "posizione" else None
    dati = _figlio(child, timezone.now(), dettaglio=True, chi=chi)
    if scheda != "posizione":
        for t in dati["telefoni"]:
            t["posizione"] = None
    contesto = {"figlio": child, "dati": dati, "scheda": scheda, "pause": PAUSE}
    if scheda == "app":
        contesto["dispositivi_app"] = [_app_dispositivo(d) for d in _dispositivi(child)]
    elif scheda == "siti":
        contesto["web"] = services.web_for_parent(child)
    elif scheda == "regole":
        miei = set(services.family_numbers(request.user).values_list("pk", flat=True))
        contesto["numeri"] = [
            n | {"mio": n["id"] in miei} for n in services.numbers_for_child(child)
        ]
    contesto.update(extra or {})
    return _pagina(request, "eduwisp_family/pannello/_figlio.html", contesto)


def _dispositivi(child):
    return child.devices.filter(released_at__isnull=True).order_by("pk")


def _app_dispositivo(d):
    """App installate di un dispositivo, con blocco e limite (in chiaro solo in memoria)."""
    limiti = d.app_limits
    bloccate = set(d.blocked_apps)
    app = sorted(d.installed_apps.items(), key=lambda kv: kv[1].lower())
    return {
        "id": d.pk,
        "nome": d.model or d.get_kind_display(),
        "app": [
            {"pacchetto": p, "nome": n, "bloccata": p in bloccate, "limite": limiti.get(p)}
            for p, n in app
        ],
    }


@require_POST
@_genitore
def pausa(request, pk):
    if _sola_lettura(request):
        raise Http404
    child = _mio_figlio(request, pk)
    try:
        services.pause(child, int(request.POST.get("minuti", "")))
    except (ValueError, ValidationError):
        messages.error(request, gettext("Durata della pausa non valida."))
    return redirect("eduwisp_family:pannello_scheda", pk=child.pk, scheda="riepilogo")


def _minuti(valore):
    valore = (valore or "").strip()
    if not valore:
        return None
    if not valore.isdigit():
        raise ValidationError(
            gettext("Tempo al giorno: scrivi i minuti, o lascia vuoto per nessun limite.")
        )
    return int(valore)


@require_POST
@_genitore
def regole(request, pk):
    """Le regole principali anche dal web (ADR-0044, passo 2): stessi controlli dell'app."""
    if _sola_lettura(request):
        raise Http404
    child = _mio_figlio(request, pk)
    try:
        services.set_rules(
            child,
            {
                "limite_giornaliero": _minuti(request.POST.get("limite")),
                "notte_dalle": request.POST.get("notte_dalle", "").strip(),
                "notte_fino": request.POST.get("notte_fino", "").strip(),
                "approva_nuove": request.POST.get("approva_nuove") == "1",
                "blocca_chiamate": request.POST.get("blocca_chiamate") == "1",
            },
        )
    except ValidationError as e:
        for m in e.messages:
            messages.error(request, m)
    return redirect("eduwisp_family:pannello_scheda", pk=child.pk, scheda="regole")


@require_POST
@_genitore
def decidi(request, pk):
    if _sola_lettura(request):
        raise Http404
    richiesta = get_object_or_404(
        ExtraTimeRequest,
        pk=pk,
        child__in=services.children_for(request.user),
        status=RequestStatus.IN_ATTESA,
    )
    services.decide_extra(request.user, richiesta, request.POST.get("approva") == "1")
    return redirect("eduwisp_family:pannello_scheda", pk=richiesta.child_id, scheda="richieste")


@require_POST
@_genitore
def app(request, pk):
    """Blocchi e limiti per app di un dispositivo (ADR-0044, passo 2): stessi controlli dell'app."""
    if _sola_lettura(request):
        raise Http404
    device = get_object_or_404(
        FamilyDevice,
        pk=pk,
        child__in=services.children_for(request.user),
        released_at__isnull=True,
    )
    installate = device.installed_apps
    scelte = set(request.POST.getlist("bloccata")) & set(installate)
    # Le regole su app non più installate restano come sono.
    bloccate = [p for p in device.blocked_apps if p not in installate] + sorted(scelte)
    limiti = {p: m for p, m in device.app_limits.items() if p not in installate}
    try:
        for p in installate:
            v = request.POST.get("limite:" + p, "").strip()
            if v:
                if not v.isdigit():
                    raise ValidationError(
                        gettext("Limiti per app: scrivi i minuti, o lascia vuoto.")
                    )
                limiti[p] = int(v)
        services.set_device(request.user, device, {"app_bloccate": bloccate, "limiti_app": limiti})
    except ValidationError as e:
        for m in e.messages:
            messages.error(request, m)
    return redirect("eduwisp_family:pannello_scheda", pk=device.child_id, scheda="app")


def _righe(testo):
    return [r.strip() for r in (testo or "").splitlines() if r.strip()]


@require_POST
@_genitore
def siti(request, pk):
    """Filtro dei siti dal web (ADR-0042, ADR-0044): categorie, siti consentiti e bloccati."""
    if _sola_lettura(request):
        raise Http404
    child = _mio_figlio(request, pk)
    scelte = set(request.POST.getlist("categoria"))
    try:
        services.set_web(
            child,
            {
                "categorie": {c: c in scelte for c in filtro_web.CATEGORIE},
                "consentiti": _righe(request.POST.get("consentiti")),
                "bloccati": _righe(request.POST.get("bloccati")),
            },
        )
    except ValidationError as e:
        for m in e.messages:
            messages.error(request, m)
    return redirect("eduwisp_family:pannello_scheda", pk=child.pk, scheda="siti")


@require_POST
@_genitore
def codice(request, pk):
    """Codice per collegare un dispositivo del figlio: si mostra una volta sola, non si salva."""
    if _sola_lettura(request):
        raise Http404
    child = _mio_figlio(request, pk)
    extra = {
        "codice": services.new_pairing_code(request.user, child),
        "valido_minuti": int(services.CODICE_VALIDITA.total_seconds() // 60),
    }
    return figlio(request, pk=child.pk, scheda="dispositivi", extra=extra)


@require_POST
@_genitore
def numero_aggiungi(request, pk):
    """Numero che il figlio può sempre chiamare: vale per tutti i figli del familiare."""
    if _sola_lettura(request):
        raise Http404
    child = _mio_figlio(request, pk)
    try:
        services.add_number(
            request.user,
            {"nome": request.POST.get("nome", ""), "numero": request.POST.get("numero")},
        )
    except ValidationError as e:
        for m in e.messages:
            messages.error(request, m)
    return redirect("eduwisp_family:pannello_scheda", pk=child.pk, scheda="regole")


@require_POST
@_genitore
def numero_togli(request, pk, numero):
    if _sola_lettura(request):
        raise Http404
    child = _mio_figlio(request, pk)
    try:
        services.remove_number(request.user, services.number_for(request.user, numero))
    except FamilyNumber.DoesNotExist:
        raise Http404 from None
    except ValidationError as e:
        for m in e.messages:
            messages.error(request, m)
    return redirect("eduwisp_family:pannello_scheda", pk=child.pk, scheda="regole")


@require_POST
@_genitore
def decidi_sito(request, pk):
    if _sola_lettura(request):
        raise Http404
    richiesta = get_object_or_404(
        WebUnblockRequest, pk=pk, child__in=services.children_for(request.user)
    )
    services.decide_web_request(request.user, richiesta, request.POST.get("approva") == "1")
    return redirect("eduwisp_family:pannello_scheda", pk=richiesta.child_id, scheda="siti")
