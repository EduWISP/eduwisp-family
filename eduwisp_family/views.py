# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""API del Family Control (ADR-0024): ``/api/family/v1/``.

- ``telefono/…``: l'app del figlio, con la credenziale ottenuta dal codice di collegamento;
- tutto il resto: i familiari, con il token dell'app EduWISP Famiglia (eduwisp-api).

Ogni familiare vede solo i figli che gestisce: per gli altri la risposta è 404.
"""

from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext
from eduwisp_users import due_passaggi
from eduwisp_users.auth import AppTokenAuthentication, SolaLettura, is_read_only_account
from rest_framework import authentication, exceptions, permissions
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import filtro_web, indirizzi, services
from .models import (
    Alert,
    AlertKind,
    Child,
    ExtraTimeRequest,
    FamilyDevice,
    FamilyNumber,
    HelpRequest,
    LastLocation,
    Place,
    RequestStatus,
    UsageDay,
    WebUnblockRequest,
)


class _Base(APIView):
    def finalize_response(self, request, response, *args, **kwargs):
        risposta = super().finalize_response(request, response, *args, **kwargs)
        risposta["Cache-Control"] = "no-store"  # dati di minori: niente copie nelle cache
        return risposta

    def handle_exception(self, exc):
        if isinstance(exc, Http404 | Child.DoesNotExist):
            return Response({"errore": "Non trovato."}, status=404)
        if isinstance(exc, ValidationError):
            return Response({"errore": " ".join(exc.messages)}, status=400)
        if isinstance(exc, PermissionDenied):
            return Response({"errore": str(exc) or "Operazione non consentita."}, status=403)
        return super().handle_exception(exc)


# --- Telefono del figlio ----------------------------------------------------


class DeviceAuthentication(authentication.BaseAuthentication):
    """``Authorization: Bearer <id>.<segreto>`` del telefono del figlio."""

    def authenticate(self, request):
        schema, _, credenziale = request.headers.get("Authorization", "").partition(" ")
        if schema != "Bearer" or not credenziale:
            return None
        device = services.device_from_token(credenziale)
        if device is None:
            raise exceptions.AuthenticationFailed("Credenziale del telefono non valida.")
        return AnonymousUser(), device

    def authenticate_header(self, request):
        return "Bearer"


class IsDevice(permissions.BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, FamilyDevice)


class DeviceView(_Base):
    authentication_classes = [DeviceAuthentication]
    permission_classes = [IsDevice]


class Collega(_Base):
    """Codice di collegamento → credenziale del telefono (una sola volta)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        device, token = services.pair(
            request.data.get("codice"),
            request.data.get("modello", ""),
            request.data.get("versione", ""),
            request.data.get("tipo", ""),
        )
        return Response(
            {"telefono": str(device.pk), "token": token, "figlio": device.child.name}, status=201
        )


class Regole(DeviceView):
    def get(self, request):
        return Response(services.rules_for_device(request.auth))


class Novita(DeviceView):
    def get(self, request):
        return Response(services.device_news(request.auth))


class Stato(DeviceView):
    def post(self, request):
        device = services.report(request.auth, request.data)
        return Response(services.rules_for_device(device))


class TempoExtra(DeviceView):
    def post(self, request):
        r = services.request_extra(
            request.auth,
            request.data.get("minuti"),
            request.data.get("nota", ""),
            request.data.get("pacchetto", ""),
            request.data.get("nome", ""),
        )
        return Response({"richiesta": r.pk, "stato": r.status}, status=201)


class ChiediRimozione(DeviceView):
    def post(self, request):
        services.request_removal(request.auth)
        return Response(services.rules_for_device(request.auth))


class ConsensoPosizione(DeviceView):
    def post(self, request):
        device = services.set_location_consent(request.auth, request.data.get("consenso") is True)
        return Response(services.rules_for_device(device))


class ListaWeb(DeviceView):
    """Filtro di Bloom di una categoria (ADR-0042). Uguale per tutti: nessun dato del figlio."""

    def get(self, request, categoria):
        percorso = filtro_web.file_lista(categoria)
        if percorso is None:
            raise Http404
        versione = filtro_web.indice()[categoria]["versione"]
        if request.headers.get("If-None-Match") == f'"{versione}"':
            return Response(status=304)
        risposta = FileResponse(percorso.open("rb"), content_type="application/octet-stream")
        risposta["ETag"] = f'"{versione}"'
        return risposta


class SitoBloccato(DeviceView):
    def post(self, request):
        avviso = services.record_web_attempt(
            request.auth, request.data.get("sito"), request.data.get("categoria")
        )
        return Response({"avviso": avviso}, status=201)


class ChiediSito(DeviceView):
    def post(self, request):
        r = services.request_web_unblock(
            request.auth, request.data.get("sito"), request.data.get("nota", "")
        )
        return Response({"richiesta": r.pk, "stato": r.status}, status=201)


class ChiediAiuto(DeviceView):
    """ADR-0043: sempre disponibile, anche in pausa e a tempo finito."""

    def post(self, request):
        d = request.data
        r = services.request_help(
            request.auth,
            d.get("tipo"),
            d.get("testo", ""),
            d.get("luogo", ""),
            d.get("da_quando", ""),
            d.get("posizione"),
        )
        return Response({"richiesta": r.pk}, status=201)


class FiltroDaAdulto(DeviceView):
    def post(self, request):
        device = services.set_web_adult(request.auth, request.data.get("resta") is True)
        return Response(services.rules_for_device(device))


# --- Familiari --------------------------------------------------------------


class RichiedeVerifica(permissions.BasePermission):
    """Posizione e uso del telefono di un minore: serve la verifica in due passaggi (ADR-0025).

    Esclusi solo gli account in sola lettura degli ambienti di prova (dati fittizi)."""

    message = {
        "errore": "Per il controllo familiare attiva la verifica in due passaggi.",
        "codice": "totp_richiesto",
    }

    def has_permission(self, request, view):
        return is_read_only_account(request.user) or due_passaggi.attiva(request.user)


class ParentView(_Base):
    authentication_classes = [AppTokenAuthentication]
    permission_classes = [IsAuthenticated, SolaLettura, RichiedeVerifica]

    def child(self, pk):
        return services.child_for(self.request.user, pk)


def _regole_app(d):
    """Regole delle app di un dispositivo, o il modello del figlio (Rules)."""
    return {
        "app_bloccate": d.blocked_apps,
        "solo_scelte": d.only_chosen,
        "app_scelte": d.chosen_apps,
        "approva_nuove": d.approve_new,
        "limiti_app": d.app_limits,
        "sempre_consentite": d.always_allowed,
    }


def _dispositivo(d, now, chi=None, dettaglio=False):
    """``chi``: il familiare che guarda; se vede una posizione, l'accesso si registra."""
    posizione = None
    if d.location_allowed(timezone.localdate(now)):
        loc = LastLocation.objects.filter(device=d).first()
        if loc is not None:
            posizione = loc.leggi() | {"il": loc.taken_at.isoformat()}
            # Via e numero civico dall'indice locale: le coordinate non escono dal server.
            posizione["indirizzo"] = indirizzi.indirizzo(posizione["lat"], posizione["lon"])
            if chi is not None:
                services.record_location_view(chi, d.child, now)
    return {
        "id": str(d.pk),
        "modello": d.model,
        "tipo": d.kind,
        "posizione_attiva": d.location_enabled,
        "chiamate": d.calls_state,
        "dal_vivo": services.live_seconds(d, now),
        "limite_giornaliero": d.daily_limit_minutes,
        "versione": d.app_version,
        "collegato_il": d.paired_at.isoformat(),
        "ultimo_contatto": d.last_seen_at.isoformat() if d.last_seen_at else None,
        "protezioni": d.protections,
        "protetto": bool(d.protections) and all(d.protections.values()),
        # Spento o senza rete da più di 30 minuti: le protezioni sono quelle dell'ultimo contatto
        # e non vanno lette come «spente».
        "non_risponde": d.last_seen_at is None or now - d.last_seen_at > services.SILENZIO,
        "posizione": posizione,
        "rimozione_chiesta": d.removal_requested_at is not None and d.released_at is None,
        "rimozione_consentita": d.released_at is not None,
        "aggiornamento_disponibile": d.update_available,
        "aggiornamento_autorizzato": d.update_authorized,
        "spegni_alle": s.isoformat() if (s := services.spegnimento_in_attesa(d)) else None,
    } | (
        {
            # Ogni dispositivo ha le sue app e le sue regole: il PC non è il telefono.
            # Regole di questo dispositivo: tempo, notte e app.
            "regole": {
                "limite_giornaliero": d.daily_limit_minutes,
                "notte_dalle": d.bedtime_start.strftime("%H:%M") if d.bedtime_start else None,
                "notte_fino": d.bedtime_end.strftime("%H:%M") if d.bedtime_end else None,
                **_regole_app(d),
            },
            "app_installate": [
                {"pacchetto": p, "nome": n}
                for p, n in sorted(d.installed_apps.items(), key=lambda a: (a[1].lower(), a[0]))
            ],
            "app_da_approvare": services.device_apps_to_approve(d),
        }
        if dettaglio
        else {}
    )


def _uso(child, giorni, today):
    dal = today - timedelta(days=giorni - 1)
    righe = (
        UsageDay.objects.filter(device__child=child, day__gte=dal)
        .values("day", "package", "name")
        .annotate(secondi=Sum("seconds"))
        .order_by("day", "-secondi")
    )
    per_giorno = {}
    for r in righe:
        g = per_giorno.setdefault(r["day"].isoformat(), {"totale": 0, "app": []})
        g["totale"] += r["secondi"]
        g["app"].append({"pacchetto": r["package"], "nome": r["name"], "secondi": r["secondi"]})
    return per_giorno


def _regole(r):
    return {
        "limite_giornaliero": r.daily_limit_minutes,
        "notte_dalle": r.bedtime_start.strftime("%H:%M") if r.bedtime_start else None,
        "notte_fino": r.bedtime_end.strftime("%H:%M") if r.bedtime_end else None,
        "blocca_chiamate": r.block_calls,
        # Modello per i dispositivi nuovi; quelle in uso sono in ogni dispositivo («regole_app»).
        **_regole_app(r),
        "pausa_fino": r.pause_until.isoformat()
        if r.pause_until and r.pause_until > timezone.now()
        else None,
    }


def _figlio(child, now, dettaglio=False, chi=None):
    oggi = timezone.localdate(now)
    dati = {
        "id": child.pk,
        "nome": child.name,
        "data_nascita": child.birth_date.isoformat() if child.birth_date else None,
        "maggiorenne": child.is_adult(oggi),
        "telefoni": [
            _dispositivo(d, now, chi, dettaglio) for d in child.devices.order_by("paired_at")
        ],
        # Il pallino nell'elenco: gli avvisi che la scheda del figlio mostra, più le app ancora da
        # decidere. Nuove app e tempo extra hanno le loro sezioni
        # (e le richieste il loro conteggio).
        "avvisi_da_leggere": child.alerts.filter(read_at__isnull=True)
        .exclude(kind__in=[AlertKind.NUOVA_APP, AlertKind.TEMPO_EXTRA])
        .count()
        + len(services.apps_to_approve(child)),
        "richieste_in_attesa": child.extra_requests.filter(status=RequestStatus.IN_ATTESA).count(),
    }
    if dettaglio:
        dati |= {
            "regole": _regole(child.rules),
            "pin_impostato": bool(child.rules.pin_encrypted),
            "tempo_extra_oggi": services.extra_minutes_today(child, now),
            "tempo_extra_app": {
                p: sum(e["minuti"] for e in extra)
                for p, extra in services.extra_apps_today(child, now).items()
            },
            "uso": _uso(child, 7, oggi),
            "app_installate": services.installed_apps(child),
            "luoghi": [{"id": p.pk} | p.leggi() for p in child.places.all()],
            # Compatibilità con le app che mostrano la rubrica dentro il figlio.
            "numeri_consentiti": services.numbers_for_child(child),
            "app_da_approvare": services.apps_to_approve(child),
            "richieste": [
                {
                    "id": r.pk,
                    "minuti": r.minutes,
                    "pacchetto": r.package,
                    "nome": r.app_name,
                    "nota": r.note,
                    "stato": r.status,
                    "il": r.created_at.isoformat(),
                }
                for r in child.extra_requests.all()[:20]
            ],
            "avvisi": [
                {
                    "id": a.pk,
                    "tipo": a.kind,
                    "testo": a.get_kind_display(),
                    "dettaglio": a.detail,
                    "il": a.created_at.isoformat(),
                    "letto": a.read_at is not None,
                    "dispositivo": a.device.model if a.device else "",
                }
                for a in child.alerts.select_related("device")[:30]
            ],
            "accessi_posizione": [
                {"chi": v.viewer_name, "il": v.viewed_at.isoformat()}
                for v in child.location_views.all()[:20]
            ],
            "familiari": sorted(g.display_name for g in child.guardians.select_related("user")),
            "filtro_web": services.web_for_parent(child, now),
            "aiuto": services.help_for_parent(child),
            # Il ruolo di chi guarda: si sceglie una volta e vale per tutti i suoi figli.
            "mio_ruolo": child.guardians.filter(user=chi).values_list("role", flat=True).first()
            or "",
        }
    return dati


def _data(value):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValidationError(gettext("Data di nascita non valida (AAAA-MM-GG).")) from None


class Figli(ParentView):
    def get(self, request):
        now = timezone.now()
        figli = services.children_for(request.user)
        return Response(
            {
                "figli": [_figlio(c, now, chi=request.user) for c in figli],
                "rubrica": _rubrica(request.user),
            }
        )

    def post(self, request):
        child = services.create_child(
            request.user, request.data.get("nome"), _data(request.data.get("data_nascita"))
        )
        return Response(_figlio(child, timezone.now(), dettaglio=True), status=201)


class Figlio(ParentView):
    def get(self, request, pk):
        return Response(_figlio(self.child(pk), timezone.now(), dettaglio=True, chi=request.user))


class Codice(ParentView):
    def post(self, request, pk):
        codice = services.new_pairing_code(request.user, self.child(pk))
        return Response(
            {
                "codice": codice,
                "valido_minuti": int(services.CODICE_VALIDITA.total_seconds() // 60),
            },
            status=201,
        )


class RegoleFiglio(ParentView):
    def put(self, request, pk):
        r = services.set_rules(self.child(pk), request.data)
        return Response(_regole(r))


class Luoghi(ParentView):
    def post(self, request, pk):
        luogo = services.add_place(self.child(pk), request.data)
        return Response({"id": luogo.pk} | luogo.leggi(), status=201)


class Luogo(ParentView):
    def delete(self, request, pk):
        luogo = get_object_or_404(Place, pk=pk, child__in=services.children_for(request.user))
        services.remove_place(request.user, luogo)
        return Response(status=204)


def _rubrica(user):
    return [{"id": n.pk} | n.leggi() for n in services.family_numbers(user)]


class AppFiglio(ParentView):
    """Dati per il QR della prima accensione (ADR-0039): dove scaricare l'app del figlio e
    l'impronta del certificato che la firma. Vuoto se l'istanza non pubblica l'APK."""

    def get(self, request):
        conf = getattr(settings, "EDUWISP_FAMILY_CHILD_APP", None) or {}
        url, impronta = conf.get("download_url", ""), conf.get("signature_checksum", "")
        if not (url.startswith("https://") and impronta):
            return Response({"disponibile": False})
        return Response(
            {
                "disponibile": True,
                "componente": "org.eduwisp.family/.servizio.Amministratore",
                "download_url": url,
                "signature_checksum": impronta,
            }
        )


class Rubrica(ParentView):
    """Rubrica di famiglia: i numeri si scrivono una volta e valgono per tutti i figli."""

    def get(self, request):
        return Response({"rubrica": _rubrica(request.user)})

    def post(self, request):
        voce = services.add_number(request.user, request.data)
        return Response({"id": voce.pk} | voce.leggi(), status=201)


class Numeri(ParentView):
    """Vecchio percorso dentro il figlio: aggiunge alla rubrica di famiglia."""

    def post(self, request, pk):
        self.child(pk)
        voce = services.add_number(request.user, request.data)
        return Response({"id": voce.pk} | voce.leggi(), status=201)


class Numero(ParentView):
    def delete(self, request, pk):
        try:
            voce = services.number_for(request.user, pk)
        except FamilyNumber.DoesNotExist:
            raise Http404 from None
        services.remove_number(request.user, voce)
        return Response(status=204)


class NuovaApp(ParentView):
    def post(self, request, pk):
        if "minuti" not in request.data:
            raise ValidationError(gettext("Minuti: 0 per bloccare, null per lasciarla libera."))
        child = self.child(pk)
        device = None
        if request.data.get("dispositivo"):
            device = get_object_or_404(
                FamilyDevice, pk=request.data["dispositivo"], child=child, released_at__isnull=True
            )
        d = services.decide_new_app(
            child, request.data.get("pacchetto"), request.data["minuti"], device
        )
        return Response(_regole_app(d))


class Pin(ParentView):
    def put(self, request, pk):
        services.set_pin(self.child(pk), request.data.get("impronta"))
        return Response(status=204)


class Pausa(ParentView):
    def post(self, request, pk):
        r = services.pause(self.child(pk), request.data.get("minuti"))
        return Response(_regole(r))


class ConcediTempoExtra(ParentView):
    def post(self, request, pk):
        e = services.grant_extra(
            request.user,
            self.child(pk),
            request.data.get("minuti"),
            request.data.get("pacchetto", ""),
            request.data.get("nome", ""),
        )
        return Response({"richiesta": e.pk, "stato": e.status}, status=201)


class DecidiTempoExtra(ParentView):
    def post(self, request, pk):
        richiesta = get_object_or_404(
            ExtraTimeRequest, pk=pk, child__in=services.children_for(request.user)
        )
        services.decide_extra(request.user, richiesta, request.data.get("approva") is True)
        return Response({"stato": richiesta.status})


class SeguiOra(ParentView):
    def post(self, request, pk):
        device = get_object_or_404(
            FamilyDevice, pk=pk, child__in=services.children_for(request.user)
        )
        services.follow_now(request.user, device)
        return Response({"dal_vivo": services.live_seconds(device)})


class ConsentiRimozione(ParentView):
    def post(self, request, pk):
        device = get_object_or_404(
            FamilyDevice, pk=pk, child__in=services.children_for(request.user)
        )
        services.confirm_removal(request.user, device)
        return Response(_dispositivo(device, timezone.now()))


class Invito(ParentView):
    def post(self, request, pk):
        codice = services.new_invite(request.user, self.child(pk))
        return Response(
            {
                "codice": codice,
                "valido_ore": int(services.INVITO_VALIDITA.total_seconds() // 3600),
            },
            status=201,
        )


class AccettaInvito(ParentView):
    def post(self, request):
        child = services.accept_invite(request.user, request.data.get("codice"))
        return Response(_figlio(child, timezone.now(), dettaglio=True), status=201)


class Ruolo(ParentView):
    """Il familiare dice chi è (papà, mamma…): il ruolo compare accanto al suo nome."""

    def put(self, request):
        return Response({"ruolo": services.set_role(request.user, request.data.get("ruolo", ""))})


class Esci(ParentView):
    def post(self, request, pk):
        cancellato = services.leave(request.user, self.child(pk))
        return Response({"figlio_cancellato": cancellato})


class Telefono(ParentView):
    def put(self, request, pk):
        device = get_object_or_404(
            FamilyDevice, pk=pk, child__in=services.children_for(request.user)
        )
        services.set_device(request.user, device, request.data)
        return Response(_dispositivo(device, timezone.now(), dettaglio=True))

    def delete(self, request, pk):
        device = get_object_or_404(
            FamilyDevice, pk=pk, child__in=services.children_for(request.user)
        )
        services.forget_device(request.user, device)
        return Response(status=204)


class AvvisiLetti(ParentView):
    def post(self, request, pk):
        child = self.child(pk)
        n = Alert.objects.filter(child=child, read_at__isnull=True).update(read_at=timezone.now())
        return Response({"letti": n})


class FiltroWeb(ParentView):
    def get(self, request, pk):
        return Response(services.web_for_parent(self.child(pk)))

    def put(self, request, pk):
        child = self.child(pk)
        services.set_web(child, request.data)
        child.rules.refresh_from_db()
        return Response(services.web_for_parent(child))


class AiutoFiglio(ParentView):
    def get(self, request, pk):
        return Response(services.help_for_parent(self.child(pk)))


class AiutoLetto(ParentView):
    def post(self, request, pk):
        richiesta = get_object_or_404(
            HelpRequest, pk=pk, child__in=services.children_for(request.user)
        )
        services.mark_help_read(request.user, richiesta)
        return Response({"letta": richiesta.read_at.isoformat()})


class DecidiSito(ParentView):
    def post(self, request, pk):
        richiesta = get_object_or_404(
            WebUnblockRequest, pk=pk, child__in=services.children_for(request.user)
        )
        services.decide_web_request(request.user, richiesta, request.data.get("approva") is True)
        return Response({"stato": richiesta.status})
