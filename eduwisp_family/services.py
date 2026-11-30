# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Regole del Family Control (ADR-0024), indipendenti dalle viste."""

import secrets
from datetime import time, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from eduwisp_devices.secrets import check_secret, hash_secret, new_secret

from .models import (
    ACCESSI_GIORNI,
    USO_GIORNI,
    Alert,
    AlertKind,
    Child,
    ChildGuardian,
    ExtraTimeRequest,
    FamilyDevice,
    GuardianInvite,
    LastLocation,
    LocationView,
    PairingCode,
    RequestStatus,
    Rules,
    UsageDay,
)

CODICE_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # senza 0/O, 1/I
CODICE_LUNGHEZZA = 10
CODICE_VALIDITA = timedelta(minutes=15)
INVITO_VALIDITA = timedelta(hours=24)
SILENZIO = timedelta(minutes=30)
"""Dopo quanto un telefono che non comunica fa scattare l'avviso."""
PAUSA_MASSIMA = timedelta(hours=24)
EXTRA_MASSIMO = 240
PROTEZIONI = ("admin", "accessibility", "location", "usage_access", "notification")
"""Protezioni che l'app del figlio segnala: se una si spegne, avviso ai familiari."""


# --- Familiari --------------------------------------------------------------


def children_for(user):
    """Solo i figli di cui l'utente è familiare nel Family Control."""
    return Child.objects.filter(guardians__user=user).distinct()


def child_for(user, pk):
    """Il figlio, se l'utente ne è familiare; altrimenti come se non esistesse."""
    child = children_for(user).filter(pk=pk).first()
    if child is None:
        raise Child.DoesNotExist
    return child


@transaction.atomic
def create_child(user, name, birth_date=None):
    name = (name or "").strip()
    if not name:
        raise ValidationError("Il nome è obbligatorio.")
    child = Child.objects.create(name=name[:60], birth_date=birth_date)
    ChildGuardian.objects.create(child=child, user=user)
    Rules.objects.create(child=child)
    return child


def new_pairing_code(user, child, now=None):
    """Codice da digitare sul telefono del figlio, valido 15 minuti."""
    now = now or timezone.now()
    codice = "".join(secrets.choice(CODICE_ALFABETO) for _ in range(CODICE_LUNGHEZZA))
    PairingCode.objects.create(
        child=child,
        code_hash=hash_secret(codice),
        expires_at=now + CODICE_VALIDITA,
        created_by=user,
    )
    return codice


def _nuovo_codice():
    return "".join(secrets.choice(CODICE_ALFABETO) for _ in range(CODICE_LUNGHEZZA))


def _pulisci(codice):
    return (codice or "").strip().upper().replace(" ", "").replace("-", "")


def _nome(user):
    return user.get_full_name() or user.get_username()


def new_invite(user, child, now=None):
    """Codice per l'altro genitore, valido 24 ore e una sola volta."""
    now = now or timezone.now()
    codice = _nuovo_codice()
    GuardianInvite.objects.create(
        child=child,
        code_hash=hash_secret(codice),
        expires_at=now + INVITO_VALIDITA,
        created_by=user,
    )
    return codice


@transaction.atomic
def accept_invite(user, codice, now=None):
    """L'altro genitore inserisce il codice: da qui vede e decide come il primo.

    Gli altri familiari ricevono un avviso, così un codice finito nelle mani sbagliate non passa
    inosservato; il figlio vede il nuovo nome nella notifica sempre visibile.
    """
    now = now or timezone.now()
    invito = (
        GuardianInvite.objects.select_for_update()
        .filter(code_hash=hash_secret(_pulisci(codice)), used_at__isnull=True, expires_at__gt=now)
        .select_related("child")
        .first()
    )
    if invito is None:
        raise PermissionDenied("Codice non valido o scaduto.")
    child = invito.child
    if ChildGuardian.objects.filter(child=child, user=user).exists():
        raise ValidationError(f"Segui già {child.name}.")
    invito.used_at, invito.used_by = now, user
    invito.save(update_fields=["used_at", "used_by"])
    ChildGuardian.objects.create(child=child, user=user)
    Alert.objects.create(child=child, kind=AlertKind.FAMILIARE, detail=_nome(user)[:200])
    _cambiate(child)
    return child


@transaction.atomic
def leave(user, child):
    """Il familiare smette di seguire il figlio. Nessuno può escludere un altro familiare.

    Se era l'ultimo, il figlio e tutti i suoi dati si cancellano (minimizzazione).
    """
    ChildGuardian.objects.filter(child=child, user=user).delete()
    if not child.guardians.exists():
        child.delete()
        return True
    _cambiate(child)
    return False


def _cambiate(child):
    """L'elenco dei familiari fa parte delle regole che il telefono mostra al figlio."""
    Rules.objects.filter(child=child).update(version=F("version") + 1)


def _app_list(value, campo):
    if not isinstance(value, list) or not all(
        isinstance(v, str) and 0 < len(v) <= 255 for v in value
    ):
        raise ValidationError(f"{campo}: serve un elenco di identificativi di app.")
    return sorted(set(value))[:500]


def _ora(value, campo):
    if value in (None, ""):
        return None
    try:
        return time.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{campo}: ora non valida (HH:MM).") from None


@transaction.atomic
def set_rules(child, data):
    """Aggiorna solo i campi presenti in [data]."""
    r = Rules.objects.select_for_update().get(child=child)
    if "limite_giornaliero" in data:
        v = data["limite_giornaliero"]
        if v is not None and (not isinstance(v, int) or not 0 <= v <= 24 * 60):
            raise ValidationError("Limite giornaliero: minuti tra 0 e 1440, oppure nessuno.")
        r.daily_limit_minutes = v
    if "notte_dalle" in data:
        r.bedtime_start = _ora(data["notte_dalle"], "Blocco notturno")
    if "notte_fino" in data:
        r.bedtime_end = _ora(data["notte_fino"], "Blocco notturno")
    if (r.bedtime_start is None) != (r.bedtime_end is None):
        raise ValidationError("Blocco notturno: servono sia l'inizio sia la fine.")
    if "app_bloccate" in data:
        r.blocked_apps = _app_list(data["app_bloccate"], "App bloccate")
    if "sempre_consentite" in data:
        r.always_allowed = _app_list(data["sempre_consentite"], "App sempre consentite")
    if "limiti_app" in data:
        limiti = data["limiti_app"]
        if not isinstance(limiti, dict) or not all(
            isinstance(k, str) and isinstance(v, int) and 0 <= v <= 24 * 60
            for k, v in limiti.items()
        ):
            raise ValidationError("Limiti per app: identificativo → minuti tra 0 e 1440.")
        r.app_limits = dict(sorted(limiti.items())[:200])
    r.version += 1
    r.save()
    return r


def pause(child, minutes, now=None):
    """Blocco temporaneo immediato; 0 lo toglie."""
    now = now or timezone.now()
    if not isinstance(minutes, int) or minutes < 0:
        raise ValidationError("Minuti non validi.")
    durata = min(timedelta(minutes=minutes), PAUSA_MASSIMA)
    r = child.rules
    r.pause_until = now + durata if minutes else None
    r.version += 1
    r.save(update_fields=["pause_until", "version", "updated_at"])
    return r


def decide_extra(user, richiesta, approve, now=None):
    if richiesta.status != RequestStatus.IN_ATTESA:
        raise ValidationError("La richiesta è già stata decisa.")
    child_for(user, richiesta.child_id)
    richiesta.status = RequestStatus.APPROVATA if approve else RequestStatus.RESPINTA
    richiesta.decided_by = user
    richiesta.decided_at = now or timezone.now()
    richiesta.save(update_fields=["status", "decided_by", "decided_at"])
    # Il telefono rilegge le regole: il tempo extra approvato vale subito.
    Rules.objects.filter(child_id=richiesta.child_id).update(version=F("version") + 1)
    return richiesta


def confirm_removal(user, device, now=None):
    """Il familiare consente di disinstallare l'app dal telefono del figlio (ADR-0024)."""
    child_for(user, device.child_id)
    device.released_at = now or timezone.now()
    device.save(update_fields=["released_at"])
    return device


def forget_device(user, device):
    """Il familiare toglie un telefono dall'elenco: credenziale, posizione e uso spariscono."""
    child_for(user, device.child_id)
    device.delete()


# --- Telefono del figlio ----------------------------------------------------


@transaction.atomic
def pair(codice, model="", app_version="", now=None):
    """Codice monouso → telefono collegato e credenziale (mostrata una sola volta)."""
    now = now or timezone.now()
    codice = (codice or "").strip().upper().replace(" ", "").replace("-", "")
    pc = (
        PairingCode.objects.select_for_update()
        .filter(code_hash=hash_secret(codice), used_at__isnull=True, expires_at__gt=now)
        .first()
    )
    if pc is None:
        raise PermissionDenied("Codice non valido o scaduto.")
    pc.used_at = now
    pc.save(update_fields=["used_at"])
    segreto = new_secret()
    device = FamilyDevice.objects.create(
        child=pc.child,
        model=(model or "")[:64],
        app_version=(app_version or "")[:32],
        secret_hash=hash_secret(segreto),
        last_seen_at=now,
    )
    return device, f"{device.pk}.{segreto}"


def device_from_token(credenziale):
    ident, _, segreto = (credenziale or "").partition(".")
    try:
        device = FamilyDevice.objects.select_related("child").get(pk=ident)
    except (FamilyDevice.DoesNotExist, ValueError, ValidationError):
        return None
    return device if check_secret(segreto, device.secret_hash) else None


def extra_minutes_today(child, now=None):
    now = timezone.localtime(now or timezone.now())
    inizio = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return sum(
        ExtraTimeRequest.objects.filter(
            child=child, status=RequestStatus.APPROVATA, decided_at__gte=inizio
        ).values_list("minutes", flat=True)
    )


def rules_for_device(device, now=None):
    """Quello che il telefono deve applicare, e che il figlio vede."""
    now = now or timezone.now()
    child = device.child
    r = child.rules
    adulto = child.is_adult(timezone.localdate(now))
    return {
        "versione": r.version,
        "figlio": child.name,
        "familiari": sorted(
            g.user.get_full_name() or g.user.get_username()
            for g in child.guardians.select_related("user")
        ),
        "limite_giornaliero": r.daily_limit_minutes,
        "tempo_extra_oggi": extra_minutes_today(child, now),
        "notte_dalle": r.bedtime_start.strftime("%H:%M") if r.bedtime_start else None,
        "notte_fino": r.bedtime_end.strftime("%H:%M") if r.bedtime_end else None,
        "app_bloccate": r.blocked_apps,
        "limiti_app": r.app_limits,
        "sempre_consentite": r.always_allowed,
        "pausa_fino": r.pause_until.isoformat() if r.pause_until and r.pause_until > now else None,
        "posizione": device.location_allowed(timezone.localdate(now)),
        "maggiorenne": adulto,
        "consenso_posizione": device.location_consent,
        # Dai 18 anni il ragazzo può togliere l'app; prima solo con il familiare.
        "rimozione_consentita": adulto or device.released_at is not None,
    }


def _alert(device, kind, detail=""):
    return Alert.objects.create(child=device.child, device=device, kind=kind, detail=detail[:200])


@transaction.atomic
def report(device, data, now=None):
    """Stato periodico del telefono: posizione, uso di oggi, protezioni."""
    now = now or timezone.now()
    oggi = timezone.localdate(now)
    precedenti = device.protections or {}
    protezioni = data.get("protezioni") or {}
    if not isinstance(protezioni, dict):
        raise ValidationError("protezioni: oggetto non valido.")
    attuali = {k: bool(protezioni.get(k)) for k in PROTEZIONI if k in protezioni}
    spente = [k for k, v in attuali.items() if not v and precedenti.get(k, True)]
    if spente and device.released_at is None and not device.child.is_adult(oggi):
        _alert(device, AlertKind.PROTEZIONE, ", ".join(spente))
    device.protections = attuali
    device.last_seen_at = now
    device.silent_alerted_at = None
    device.app_version = str(data.get("versione", device.app_version))[:32]
    device.save(update_fields=["protections", "last_seen_at", "silent_alerted_at", "app_version"])

    posizione = data.get("posizione")
    if posizione and device.location_allowed(oggi):
        try:
            lat, lon = float(posizione["lat"]), float(posizione["lon"])
            precisione = posizione.get("precisione")
            precisione = int(precisione) if precisione is not None else None
        except (KeyError, TypeError, ValueError):
            raise ValidationError("posizione: lat e lon numerici.") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValidationError("posizione fuori scala.")
        LastLocation.scrivi(device, lat, lon, precisione, now)
    elif not device.location_allowed(oggi):
        LastLocation.objects.filter(device=device).delete()

    uso = data.get("uso") or []
    if not isinstance(uso, list):
        raise ValidationError("uso: elenco non valido.")
    for voce in uso[:300]:
        try:
            pacchetto = str(voce["pacchetto"])[:255]
            secondi = max(0, min(int(voce["secondi"]), 24 * 3600))
        except (KeyError, TypeError, ValueError):
            raise ValidationError("uso: pacchetto e secondi.") from None
        UsageDay.objects.update_or_create(
            device=device,
            day=oggi,
            package=pacchetto,
            defaults={"seconds": secondi, "name": str(voce.get("nome", ""))[:100]},
        )
    return device


def request_extra(device, minutes, note="", now=None):
    if not isinstance(minutes, int) or not 0 < minutes <= EXTRA_MASSIMO:
        raise ValidationError(f"Minuti tra 1 e {EXTRA_MASSIMO}.")
    if ExtraTimeRequest.objects.filter(child=device.child, status=RequestStatus.IN_ATTESA).exists():
        raise ValidationError("C'è già una richiesta in attesa.")
    r = ExtraTimeRequest.objects.create(
        child=device.child, device=device, minutes=minutes, note=(note or "")[:200]
    )
    _alert(device, AlertKind.TEMPO_EXTRA, f"{minutes} minuti")
    return r


def request_removal(device, now=None):
    """Il figlio chiede di disinstallare: decide un familiare (ADR-0024)."""
    if device.removal_requested_at is None:
        device.removal_requested_at = now or timezone.now()
        device.save(update_fields=["removal_requested_at"])
        _alert(device, AlertKind.RIMOZIONE)
    return device


def set_location_consent(device, consent, now=None):
    """Solo il ragazzo maggiorenne sceglie, dal suo telefono."""
    if not device.child.is_adult(timezone.localdate(now or timezone.now())):
        raise PermissionDenied("La scelta è solo dai 18 anni.")
    device.location_consent = bool(consent)
    device.save(update_fields=["location_consent"])
    if not consent:
        LastLocation.objects.filter(device=device).delete()
    return device


# --- Attività periodiche ----------------------------------------------------


def check_silent(now=None):
    """Avvisa i familiari se un telefono non comunica da più di [SILENZIO]."""
    now = now or timezone.now()
    n = 0
    for device in FamilyDevice.objects.filter(
        released_at__isnull=True, silent_alerted_at__isnull=True, last_seen_at__lt=now - SILENZIO
    ).select_related("child"):
        if device.child.is_adult(timezone.localdate(now)):
            continue
        _alert(
            device, AlertKind.SILENZIO, timezone.localtime(device.last_seen_at).strftime("%H:%M")
        )
        device.silent_alerted_at = now
        device.save(update_fields=["silent_alerted_at"])
        n += 1
    return n


def purge(now=None):
    """Cancella i riepiloghi d'uso più vecchi di [USO_GIORNI] giorni e i codici scaduti."""
    now = now or timezone.now()
    limite = timezone.localdate(now) - timedelta(days=USO_GIORNI)
    a = UsageDay.objects.filter(day__lt=limite).delete()[0]
    b = PairingCode.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()[0]
    c = GuardianInvite.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()[0]
    d = LocationView.objects.filter(viewed_at__lt=now - timedelta(days=ACCESSI_GIORNI)).delete()[0]
    return a + b + c + d


ACCESSO_INTERVALLO = timedelta(minutes=10)


def record_location_view(user, child, now=None):
    """Registra che ``user`` ha visto la posizione di ``child`` (al più una riga ogni
    [ACCESSO_INTERVALLO], perché l'app si aggiorna da sola ogni minuto)."""
    now = now or timezone.now()
    if LocationView.objects.filter(
        child=child, user=user, viewed_at__gt=now - ACCESSO_INTERVALLO
    ).exists():
        return
    LocationView.objects.create(
        child=child, user=user, viewer_name=_nome(user)[:150], viewed_at=now
    )
