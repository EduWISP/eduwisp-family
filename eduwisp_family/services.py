# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Regole del Family Control (ADR-0024), indipendenti dalle viste."""

import re
import secrets
from datetime import time, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext
from eduwisp_users.secrets import check_secret, hash_secret, new_secret

from . import filtro_web
from .models import (
    ACCESSI_GIORNI,
    USO_GIORNI,
    WEB_GIORNI,
    Alert,
    AlertKind,
    CallsState,
    Child,
    ChildGuardian,
    DeviceKind,
    ExtraTimeRequest,
    FamilyDevice,
    FamilyNumber,
    GuardianInvite,
    GuardianRole,
    HelpKind,
    HelpRequest,
    LastLocation,
    LocationView,
    PairingCode,
    Place,
    RequestStatus,
    Rules,
    UsageDay,
    WebAttempt,
    WebUnblockRequest,
)

CODICE_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # senza 0/O, 1/I
CODICE_LUNGHEZZA = 10
CODICE_VALIDITA = timedelta(minutes=15)
INVITO_VALIDITA = timedelta(hours=24)
SILENZIO = timedelta(minutes=30)
"""Dopo quanto un telefono che non comunica fa scattare l'avviso."""
PAUSA_MASSIMA = timedelta(hours=24)
EXTRA_MASSIMO = 240
DAL_VIVO = timedelta(minutes=5)
"""Durata della posizione in tempo reale: poi si torna da soli al ritmo normale."""
# Android: amministratore, accessibilità, posizione, accesso all'uso, notifiche.
# Windows: servizio di sistema protetto e agente nella sessione del figlio.
PROTEZIONI = (
    "admin",
    "accessibility",
    "location",
    "usage_access",
    "notification",
    "service",
    "agent",
    # Windows: chi usa il PC non è amministratore (un amministratore può aggirare il controllo).
    "standard_account",
    # Filtro web (ADR-0042): la VPN locale che filtra i nomi dei siti.
    "web_filter",
)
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
        raise ValidationError(gettext("Il nome è obbligatorio."))
    child = Child.objects.create(name=name[:60], birth_date=birth_date)
    ChildGuardian.objects.create(child=child, user=user, role=_ruolo_di(user))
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


def _ruolo_di(user):
    """Il ruolo che il familiare ha già scelto (vale per tutti i suoi figli)."""
    return (
        ChildGuardian.objects.filter(user=user)
        .exclude(role="")
        .values_list("role", flat=True)
        .first()
        or ""
    )


def _nome_familiare(user, child):
    g = ChildGuardian.objects.filter(child=child, user=user).select_related("user").first()
    return g.display_name if g else _nome(user)


@transaction.atomic
def set_role(user, ruolo):
    """«Sono il papà / la mamma…»: vale per tutti i figli che il familiare segue."""
    if ruolo not in ("", *GuardianRole.values):
        raise ValidationError(gettext("ruolo: valore non valido."))
    legami = ChildGuardian.objects.filter(user=user)
    legami.update(role=ruolo)
    # Il nome con il ruolo compare anche sul dispositivo del figlio.
    Rules.objects.filter(child__guardians__user=user).update(version=F("version") + 1)
    return ruolo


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
        raise PermissionDenied(gettext("Codice non valido o scaduto."))
    child = invito.child
    if ChildGuardian.objects.filter(child=child, user=user).exists():
        raise ValidationError(gettext("Segui già %(nome)s.") % {"nome": child.name})
    invito.used_at, invito.used_by = now, user
    invito.save(update_fields=["used_at", "used_by"])
    g = ChildGuardian.objects.create(child=child, user=user, role=_ruolo_di(user))
    Alert.objects.create(child=child, kind=AlertKind.FAMILIARE, detail=g.display_name[:200])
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
        raise ValidationError(
            gettext("%(campo)s: serve un elenco di identificativi di app.") % {"campo": campo}
        )
    return sorted(set(value))[:500]


def _ora(value, campo):
    if value in (None, ""):
        return None
    try:
        return time.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValidationError(
            gettext("%(campo)s: ora non valida (HH:MM).") % {"campo": campo}
        ) from None


# Regole delle app: per dispositivo (FamilyDevice), con un modello nelle regole del figlio.
APP_CHIAVI = (
    "app_bloccate",
    "solo_scelte",
    "approva_nuove",
    "app_scelte",
    "sempre_consentite",
    "limiti_app",
)
CAMPI_MODELLO = [
    "blocked_apps",
    "only_chosen",
    "chosen_apps",
    "approve_new",
    "app_limits",
    "always_allowed",
]
CAMPI_APP = [*CAMPI_MODELLO, "approved_encrypted"]
# Anche la notte è per dispositivo, con il modello nelle regole del figlio.
CAMPI_NOTTE = ["bedtime_start", "bedtime_end"]


def _imposta_app(obj, data):
    """Regole delle app su un dispositivo o sul modello del figlio; solo i campi presenti."""
    if "app_bloccate" in data:
        obj.blocked_apps = _app_list(data["app_bloccate"], gettext("App bloccate"))
    if "solo_scelte" in data:
        if not isinstance(data["solo_scelte"], bool):
            raise ValidationError(gettext("Solo le app scelte: vero o falso."))
        obj.only_chosen = data["solo_scelte"]
    if "approva_nuove" in data:
        if not isinstance(data["approva_nuove"], bool):
            raise ValidationError(gettext("Approva le app nuove: vero o falso."))
        if isinstance(obj, FamilyDevice) and data["approva_nuove"] and not obj.approve_new:
            # Riaccendendola, le app arrivate nel frattempo non si bloccano tutte insieme.
            obj.approved_apps = sorted(set(obj.approved_apps) | set(obj.installed_apps))[:2000]
        obj.approve_new = data["approva_nuove"]
    if "app_scelte" in data:
        obj.chosen_apps = _app_list(data["app_scelte"], gettext("App scelte"))
    if "sempre_consentite" in data:
        obj.always_allowed = _app_list(data["sempre_consentite"], gettext("App sempre consentite"))
    if "limiti_app" in data:
        limiti = data["limiti_app"]
        if not isinstance(limiti, dict) or not all(
            isinstance(k, str) and isinstance(v, int) and 0 <= v <= 24 * 60
            for k, v in limiti.items()
        ):
            raise ValidationError(gettext("Limiti per app: identificativo → minuti tra 0 e 1440."))
        obj.app_limits = dict(sorted(limiti.items())[:200])


@transaction.atomic
def set_rules(child, data):
    """Aggiorna solo i campi presenti in [data]."""
    r = Rules.objects.select_for_update().get(child=child)
    if "limite_giornaliero" in data:
        v = data["limite_giornaliero"]
        if v is not None and (not isinstance(v, int) or not 0 <= v <= 24 * 60):
            raise ValidationError(
                gettext("Limite giornaliero: minuti tra 0 e 1440, oppure nessuno.")
            )
        r.daily_limit_minutes = v
    if "notte_dalle" in data:
        r.bedtime_start = _ora(data["notte_dalle"], gettext("Blocco notturno"))
    if "notte_fino" in data:
        r.bedtime_end = _ora(data["notte_fino"], gettext("Blocco notturno"))
    if (r.bedtime_start is None) != (r.bedtime_end is None):
        raise ValidationError(gettext("Blocco notturno: servono sia l'inizio sia la fine."))
    notte = "notte_dalle" in data or "notte_fino" in data
    if "blocca_chiamate" in data:
        if not isinstance(data["blocca_chiamate"], bool):
            raise ValidationError(gettext("Blocca le chiamate: vero o falso."))
        if data["blocca_chiamate"] and not numbers_for_child(child):
            raise ValidationError(
                gettext("Prima aggiungi almeno un numero che può sempre chiamare.")
            )
        r.block_calls = data["blocca_chiamate"]
    app = {k: data[k] for k in APP_CHIAVI if k in data}
    if app:
        _imposta_app(r, app)
    if app or notte:
        # Modello per i dispositivi nuovi e «applica a tutti»: ogni dispositivo seguito le riceve.
        for d in FamilyDevice.objects.select_for_update().filter(
            child=child, released_at__isnull=True
        ):
            _imposta_app(d, app)
            if notte:
                d.bedtime_start, d.bedtime_end = r.bedtime_start, r.bedtime_end
            d.save(update_fields=[*CAMPI_APP, *CAMPI_NOTTE])
    r.version += 1
    r.save()
    return r


PIN_IMPRONTA = re.compile(r"v2:(\d{6,7}):[A-Za-z0-9+/]{22}==:[A-Za-z0-9+/]{43}=")
PIN_GIRI = (600_000, 2_000_000)


def set_pin(child, impronta):
    """PIN scelto dal familiare nella sua app: qui arriva solo l'impronta, mai il PIN."""
    m = PIN_IMPRONTA.fullmatch(impronta) if isinstance(impronta, str) else None
    if m is None or not PIN_GIRI[0] <= int(m[1]) <= PIN_GIRI[1]:
        raise ValidationError(gettext("PIN non valido."))
    with transaction.atomic():
        r = Rules.objects.select_for_update().get(child=child)
        r.scrivi_pin(impronta)
        r.version += 1
        r.save(update_fields=["pin_encrypted", "version", "updated_at"])
    return r


def pause(child, minutes, now=None):
    """Blocco temporaneo immediato; 0 lo toglie."""
    now = now or timezone.now()
    if not isinstance(minutes, int) or minutes < 0:
        raise ValidationError(gettext("Minuti non validi."))
    durata = min(timedelta(minutes=minutes), PAUSA_MASSIMA)
    r = child.rules
    r.pause_until = now + durata if minutes else None
    r.version += 1
    r.save(update_fields=["pause_until", "version", "updated_at"])
    return r


def _uso_oggi(child, now, escluso=None):
    """Secondi di oggi per app, sommati sui dispositivi del figlio (tranne [escluso])."""
    righe = UsageDay.objects.filter(device__child=child, day=timezone.localdate(now))
    if escluso is not None:
        righe = righe.exclude(device=escluso)
    return dict(
        righe.order_by("package")
        .values("package")
        .annotate(s=Sum("seconds"))
        .values_list("package", "s")
    )


def _inizio_extra(child, package, now):
    """Da quanti secondi di uso parte l'extra: adesso, o la fine dell'extra precedente."""
    fine = [e["da"] + e["minuti"] * 60 for e in extra_apps_today(child, now).get(package, [])]
    return max([_uso_oggi(child, now).get(package, 0), *fine])


def _minuti_extra(minutes):
    if type(minutes) is not int or not 0 < minutes <= EXTRA_MASSIMO:
        raise ValidationError(gettext("Minuti tra 1 e %(n)s.") % {"n": EXTRA_MASSIMO})
    return minutes


def _app(package, name):
    if not isinstance(package or "", str) or len(package or "") > 255:
        raise ValidationError(gettext("App non valida."))
    return {"package": package or "", "app_name": str(name or "")[:100] if package else ""}


@transaction.atomic
def grant_extra(user, child, minutes, package="", name="", now=None):
    """Il familiare concede tempo extra per oggi, per tutto o per una sola app."""
    now = now or timezone.now()
    child_for(user, child.pk)
    _minuti_extra(minutes)
    app = _app(package, name)
    Rules.objects.select_for_update().get(child=child)
    extra = ExtraTimeRequest.objects.create(
        child=child,
        minutes=minutes,
        status=RequestStatus.APPROVATA,
        decided_by=user,
        decided_at=now,
        start_seconds=_inizio_extra(child, app["package"], now) if app["package"] else None,
        **app,
    )
    _cambiate(child)
    return extra


def live_seconds(device, now=None):
    """Secondi che restano alla posizione in tempo reale chiesta da un familiare."""
    now = now or timezone.now()
    if device.live_until is None or not device.location_allowed(timezone.localdate(now)):
        return 0
    return max(0, int((device.live_until - now).total_seconds()))


def follow_now(user, device, now=None):
    """Posizione in tempo reale per pochi minuti: il figlio lo vede nella notifica."""
    now = now or timezone.now()
    child_for(user, device.child_id)
    if not device.location_allowed(timezone.localdate(now)):
        raise ValidationError(gettext("La posizione di questo dispositivo è spenta."))
    device.live_until = now + DAL_VIVO
    device.save(update_fields=["live_until"])
    record_location_view(user, device.child, now)
    return device


def device_news(device, now=None):
    """Risposta minima e frequente: dice solo se c'è qualcosa di nuovo da leggere."""
    return {"versione": device.child.rules.version, "dal_vivo": live_seconds(device, now)}


LUOGHI_MASSIMO = 20


@transaction.atomic
def add_place(child, data):
    """Luogo salvato: nome, coordinate e raggio in metri (da 50 a 1000)."""
    nome = data.get("nome")
    if not isinstance(nome, str) or not nome.strip():
        raise ValidationError(gettext("Il nome del luogo è obbligatorio."))
    try:
        lat, lon = float(data["lat"]), float(data["lon"])
        raggio = int(data.get("raggio", 150))
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValidationError(gettext("Luogo: lat, lon e raggio numerici.")) from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 50 <= raggio <= 1000):
        raise ValidationError(gettext("Luogo fuori scala."))
    Child.objects.select_for_update().get(pk=child.pk)
    if child.places.count() >= LUOGHI_MASSIMO:
        raise ValidationError(gettext("Al massimo %(n)s luoghi.") % {"n": LUOGHI_MASSIMO})
    luogo = Place(child=child)
    luogo.scrivi({"nome": nome.strip()[:40], "lat": lat, "lon": lon, "raggio": raggio})
    luogo.save()
    _cambiate(child)
    return luogo


def remove_place(user, place):
    child_for(user, place.child_id)
    place.delete()
    _cambiate(place.child)


NUMERI_MASSIMO = 50


def _numero(valore):
    """Solo cifre, con un «+» iniziale facoltativo: spazi e trattini si tolgono."""
    pulito = re.sub(r"[\s().\-/]", "", valore) if isinstance(valore, str) else ""
    if not re.fullmatch(r"\+?[0-9]{3,15}", pulito):
        raise ValidationError(gettext("Numero di telefono non valido."))
    return pulito


def family_users(user):
    """L'utente e gli altri familiari dei suoi figli: chi condivide la rubrica di famiglia."""
    altri = ChildGuardian.objects.filter(child__in=children_for(user)).values_list(
        "user_id", flat=True
    )
    return {user.pk, *altri}


def family_numbers(user):
    """La rubrica di famiglia vista da un familiare: anche i numeri aggiunti dall'altro genitore."""
    return FamilyNumber.objects.filter(owner_id__in=family_users(user)).order_by("pk")


def numbers_for_child(child):
    """Chi il figlio può sempre chiamare: la rubrica di tutti i suoi familiari, senza doppioni."""
    familiari = child.guardians.values_list("user_id", flat=True)
    visti, numeri = set(), []
    for voce in FamilyNumber.objects.filter(owner_id__in=familiari).order_by("pk"):
        dati = voce.leggi()
        if dati["numero"] not in visti:
            visti.add(dati["numero"])
            numeri.append({"id": voce.pk} | dati)
    return numeri


def _figli_del_numero(voce):
    return Child.objects.filter(guardians__user_id=voce.owner_id).distinct()


@transaction.atomic
def add_number(user, data):
    """Aggiunge un numero alla rubrica di famiglia: vale per tutti i figli che l'utente segue."""
    nome = data.get("nome")
    if not isinstance(nome, str) or not nome.strip():
        raise ValidationError(gettext("Il nome è obbligatorio."))
    numero = _numero(data.get("numero"))
    figli = list(children_for(user))
    for child in figli:  # uno alla volta, come le altre modifiche delle regole
        Rules.objects.select_for_update().filter(child=child).first()
    presenti = [n.leggi()["numero"] for n in family_numbers(user)]
    if numero in presenti:
        raise ValidationError(gettext("Questo numero c'è già."))
    if len(presenti) >= NUMERI_MASSIMO:
        raise ValidationError(gettext("Al massimo %(n)s numeri.") % {"n": NUMERI_MASSIMO})
    voce = FamilyNumber(owner=user)
    voce.scrivi({"nome": nome.strip()[:40], "numero": numero})
    voce.save()
    for child in figli:
        _cambiate(child)
    return voce


def number_for(user, pk):
    """Il numero, se è nella rubrica di famiglia dell'utente; altrimenti come se non esistesse."""
    voce = family_numbers(user).filter(pk=pk).first()
    if voce is None:
        raise FamilyNumber.DoesNotExist
    return voce


@transaction.atomic
def remove_number(user, voce):
    """Un figlio con il blocco acceso non resta senza nessun numero da chiamare."""
    figli = list(_figli_del_numero(voce))
    for child in figli:
        r = Rules.objects.select_for_update().filter(child=child).first()
        if r and r.block_calls and not [n for n in numbers_for_child(child) if n["id"] != voce.pk]:
            raise ValidationError(
                gettext("È l'ultimo numero di %(nome)s: prima togli il blocco delle chiamate.")
                % {"nome": child.name}
            )
    voce.delete()
    for child in figli:
        _cambiate(child)


# Preavviso per lo spegnimento del PC: il figlio ha il tempo di salvare quello che ha aperto.
SPEGNI_MINUTI = (1, 30)


def set_device(user, device, data):
    """Posizione, tempo, notte e regole delle app di un solo dispositivo; solo i campi dati."""
    child_for(user, device.child_id)
    if "posizione" in data:
        if not isinstance(data["posizione"], bool):
            raise ValidationError(gettext("Posizione: vero o falso."))
        device.location_enabled = data["posizione"]
    if "limite_giornaliero" in data:
        v = data["limite_giornaliero"]
        if v is not None and (type(v) is not int or not 0 <= v <= 24 * 60):
            raise ValidationError(
                gettext("Limite giornaliero: minuti tra 0 e 1440, oppure nessuno.")
            )
        device.daily_limit_minutes = v
    campi = ["location_enabled", "daily_limit_minutes"]
    if "spegni" in data:
        minuti = data["spegni"]
        if minuti is None:
            device.shutdown_at = None  # annullato
        elif device.kind != DeviceKind.COMPUTER:
            raise ValidationError(gettext("Si può spegnere solo un computer."))
        elif type(minuti) is not int or not SPEGNI_MINUTI[0] <= minuti <= SPEGNI_MINUTI[1]:
            raise ValidationError(gettext("Spegnimento: tra 1 e 30 minuti."))
        else:
            device.shutdown_at = timezone.now() + timedelta(minutes=minuti)
        campi.append("shutdown_at")
    if "notte_dalle" in data or "notte_fino" in data:
        if "notte_dalle" in data:
            device.bedtime_start = _ora(data["notte_dalle"], gettext("Blocco notturno"))
        if "notte_fino" in data:
            device.bedtime_end = _ora(data["notte_fino"], gettext("Blocco notturno"))
        if (device.bedtime_start is None) != (device.bedtime_end is None):
            raise ValidationError(gettext("Blocco notturno: servono sia l'inizio sia la fine."))
        campi += CAMPI_NOTTE
    app = {k: data[k] for k in APP_CHIAVI if k in data}
    if app:
        _imposta_app(device, app)
        campi += CAMPI_APP
    if data.get("autorizza_aggiornamento") and device.update_available:
        device.update_authorized = device.update_available
        campi.append("update_authorized")
    with transaction.atomic():
        device.save(update_fields=campi)
        if not device.location_enabled:
            LastLocation.objects.filter(device=device).delete()
        _cambiate(device.child)
    return device


@transaction.atomic
def decide_extra(user, richiesta, approve, now=None):
    now = now or timezone.now()
    # Due familiari possono decidere insieme: vale la prima decisione.
    Rules.objects.select_for_update().get(child_id=richiesta.child_id)
    richiesta.refresh_from_db()
    if richiesta.status != RequestStatus.IN_ATTESA:
        raise ValidationError(gettext("La richiesta è già stata decisa."))
    child_for(user, richiesta.child_id)
    richiesta.status = RequestStatus.APPROVATA if approve else RequestStatus.RESPINTA
    richiesta.decided_by = user
    if approve and richiesta.package:
        richiesta.start_seconds = _inizio_extra(richiesta.child, richiesta.package, now)
    richiesta.decided_at = now
    richiesta.save(update_fields=["status", "decided_by", "decided_at", "start_seconds"])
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
def pair(codice, model="", app_version="", kind="", now=None):
    """Codice monouso → telefono collegato e credenziale (mostrata una sola volta)."""
    now = now or timezone.now()
    codice = (codice or "").strip().upper().replace(" ", "").replace("-", "")
    pc = (
        PairingCode.objects.select_for_update()
        .filter(code_hash=hash_secret(codice), used_at__isnull=True, expires_at__gt=now)
        .first()
    )
    if pc is None:
        raise PermissionDenied(gettext("Codice non valido o scaduto."))
    pc.used_at = now
    pc.save(update_fields=["used_at"])
    segreto = new_secret()
    tipo = kind if kind in (DeviceKind.TABLET, DeviceKind.COMPUTER) else DeviceKind.TELEFONO
    modello = pc.child.rules
    device = FamilyDevice.objects.create(
        child=pc.child,
        # Le regole delle app partono dal modello del figlio, poi si cambiano per dispositivo.
        **{c: getattr(modello, c) for c in [*CAMPI_MODELLO, *CAMPI_NOTTE]},
        kind=tipo,
        # Su tablet e computer la posizione parte spenta: la accende il familiare, se vuole.
        location_enabled=tipo == DeviceKind.TELEFONO,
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


def _extra_oggi(child, now):
    now = timezone.localtime(now or timezone.now())
    inizio = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return ExtraTimeRequest.objects.filter(
        child=child, status=RequestStatus.APPROVATA, decided_at__gte=inizio
    )


def extra_minutes_today(child, now=None):
    """Minuti extra di oggi validi per tutte le app."""
    return sum(_extra_oggi(child, now).filter(package="").values_list("minutes", flat=True))


def extra_apps_today(child, now=None):
    """Extra di oggi per singola app: {app: [{"da": secondi di uso, "minuti": n}]}."""
    per_app = {}
    for e in _extra_oggi(child, now).exclude(package="").order_by("start_seconds", "pk"):
        per_app.setdefault(e.package, []).append({"da": e.start_seconds or 0, "minuti": e.minutes})
    return per_app


def _hhmm(t):
    return t.strftime("%H:%M") if t else None


def rules_for_device(device, now=None):
    """Quello che il telefono deve applicare, e che il figlio vede."""
    now = now or timezone.now()
    child = device.child
    r = child.rules
    adulto = child.is_adult(timezone.localdate(now))
    return {
        "versione": r.version,
        "figlio": child.name,
        "familiari": sorted(g.display_name for g in child.guardians.select_related("user")),
        "limite_giornaliero": r.daily_limit_minutes,
        "tempo_extra_oggi": extra_minutes_today(child, now),
        # Vale solo per questo giorno: un telefono senza rete non riusa l'extra di ieri.
        "giorno": timezone.localdate(now).isoformat(),
        "tempo_extra_app": extra_apps_today(child, now),
        "limite_dispositivo": device.daily_limit_minutes,
        # Il limite è unico per tutti i dispositivi personali del figlio.
        "uso_altri": _uso_oggi(child, now, escluso=device),
        # Notte di questo dispositivo.
        "notte_dalle": _hhmm(device.bedtime_start),
        "notte_fino": _hhmm(device.bedtime_end),
        # Regole delle app di questo dispositivo.
        "app_bloccate": device.blocked_apps,
        "solo_scelte": device.only_chosen,
        "app_scelte": device.chosen_apps,
        # null: nessuna approvazione richiesta, o elenco di partenza non ancora ricevuto.
        "app_approvate": device.approved_apps
        if device.approve_new and device.apps_baseline
        else None,
        "limiti_app": device.app_limits,
        "sempre_consentite": device.always_allowed,
        "pausa_fino": r.pause_until.isoformat() if r.pause_until and r.pause_until > now else None,
        "posizione": device.location_allowed(timezone.localdate(now)),
        "maggiorenne": adulto,
        "dal_vivo": live_seconds(device, now),
        # Solo i nomi: il figlio sa quali luoghi i familiari hanno salvato.
        "luoghi": [p.leggi()["nome"] for p in child.places.all()],
        "pin": None if adulto else r.leggi_pin(),
        # Solo ai minorenni ancora seguiti. Le emergenze le lascia passare sempre l'app.
        "blocca_chiamate": r.block_calls and not adulto and device.released_at is None,
        "numeri_consentiti": [
            {"nome": n["nome"], "numero": n["numero"]} for n in numbers_for_child(child)
        ],
        "consenso_posizione": device.location_consent,
        # Dai 18 anni il ragazzo può togliere l'app; prima solo con il familiare.
        "rimozione_consentita": adulto or device.released_at is not None,
        # Versione che il genitore ha autorizzato a installare (ADR-0034);
        # vuoto = niente da installare.
        "aggiornamento_autorizzato": device.update_authorized,
        # Solo computer: ora in cui spegnersi (avvisando prima chi lo usa); null = niente.
        "spegni_alle": device.shutdown_at.isoformat() if device.shutdown_at else None,
        "filtro_web": web_for_device(child, now, device),
    }


def _app_installate(value):
    if not isinstance(value, list):
        raise ValidationError(gettext("app: elenco non valido."))
    app = {}
    for voce in value[:500]:
        try:
            pacchetto = str(voce["pacchetto"])
            app[pacchetto[:255]] = str(voce.get("nome") or pacchetto)[:100]
        except (KeyError, TypeError, AttributeError):
            raise ValidationError(gettext("app: pacchetto e nome.")) from None
    return app


def _aggiorna_app(device, app):
    """Elenco nuovo del dispositivo: il primo fa da base, dopo le app mai viste si segnalano."""
    viste = set(device.approved_apps)
    if not device.apps_baseline:
        device.approved_apps = sorted(viste | set(app))[:2000]
        _cambiate(device.child)
    elif device.approve_new:
        for pacchetto, nome in app.items():
            if pacchetto not in viste and pacchetto not in device.installed_apps:
                _alert(device, AlertKind.NUOVA_APP, nome)
    device.installed_apps = app
    device.apps_baseline = True
    device.save(update_fields=["installed_encrypted", "apps_baseline", "approved_encrypted"])


def device_apps_to_approve(device):
    """App installate su questo dispositivo dopo il collegamento e non ancora decise."""
    if not device.approve_new or not device.apps_baseline:
        return []
    viste = set(device.approved_apps)
    return [
        {"pacchetto": p, "nome": n, "dispositivo": str(device.pk), "modello": device.model}
        for p, n in sorted(device.installed_apps.items(), key=lambda a: (a[1].lower(), a[0]))
        if p not in viste
    ]


def apps_to_approve(child):
    """Le app da decidere di tutti i dispositivi seguiti: ciascuna con il suo dispositivo."""
    return [
        a
        for d in child.devices.filter(released_at__isnull=True).order_by("paired_at")
        for a in device_apps_to_approve(d)
    ]


@transaction.atomic
def decide_new_app(child, package, minutes, device=None):
    """Nuova app: libera (``None``), bloccata (0) o con un tempo al giorno.

    Vale per [device], oppure, senza, per ogni dispositivo seguito su cui l'app è installata.
    Restituisce il (primo) dispositivo cambiato.
    """
    if not isinstance(package, str) or not 0 < len(package) <= 255:
        raise ValidationError(gettext("App non valida."))
    if minutes is not None and (type(minutes) is not int or not 0 <= minutes <= 24 * 60):
        raise ValidationError(gettext("Minuti tra 0 e 1440, oppure nessuno."))
    seguiti = FamilyDevice.objects.select_for_update().filter(child=child, released_at__isnull=True)
    if device is not None:
        dispositivi = [seguiti.get(pk=device.pk)]
    else:
        dispositivi = [d for d in seguiti.order_by("paired_at") if package in d.installed_apps]
        if not dispositivi:
            raise ValidationError(gettext("App non presente sui dispositivi del figlio."))
    for d in dispositivi:
        d.approved_apps = sorted(set(d.approved_apps) | {package})
        d.blocked_apps = sorted(
            set(d.blocked_apps) - {package} | ({package} if minutes == 0 else set())
        )
        d.chosen_apps = sorted(
            set(d.chosen_apps) - {package} | ({package} if minutes is None else set())
        )
        d.app_limits = {k: v for k, v in d.app_limits.items() if k != package}
        if minutes:
            d.app_limits[package] = minutes
        d.save(update_fields=CAMPI_APP)
        if not device_apps_to_approve(d):
            # Niente più da decidere su questo dispositivo: i suoi avvisi «nuova app» sono chiusi.
            Alert.objects.filter(device=d, kind=AlertKind.NUOVA_APP, read_at__isnull=True).update(
                read_at=timezone.now()
            )
    _cambiate(child)
    return dispositivi[0]


def installed_apps(child):
    """App installate sui dispositivi del figlio, per nome: [{pacchetto, nome, dispositivi}]."""
    tutte = {}
    for d in child.devices.filter(released_at__isnull=True).order_by("paired_at"):
        for pacchetto, nome in d.installed_apps.items():
            voce = tutte.setdefault(
                pacchetto, {"pacchetto": pacchetto, "nome": nome, "dispositivi": []}
            )
            voce["dispositivi"].append(str(d.pk))
    return sorted(tutte.values(), key=lambda a: (a["nome"].lower(), a["pacchetto"]))


def _alert(device, kind, detail=""):
    return Alert.objects.create(child=device.child, device=device, kind=kind, detail=detail[:200])


VERSIONE = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}(-[0-9A-Za-z.]{1,20})?")


def _versione_valida(v):
    # Lunghezza e ripetizioni limitate: nessuna espressione lenta su testi costruiti apposta.
    v = v or ""
    return len(v) <= 32 and bool(VERSIONE.fullmatch(v))


def _piu_recente(nuova, vecchia):
    """Confronto grezzo per versioni tipo 0.1.0-alpha.2: True se nuova > vecchia."""

    def chiave(v):
        base, _, pre = (v or "").partition("-")
        nums = [int(x) for x in base.split(".") if x.isdigit()]
        # Nessun suffisso (release piena) viene dopo un -alpha con lo stesso numero.
        return (nums, 1 if not pre else 0, pre)

    return chiave(nuova) > chiave(vecchia)


# Uno spegnimento non avvenuto entro questo tempo non si mostra più: il PC era spento o non in rete.
SPEGNIMENTO_SCADUTO = timedelta(minutes=10)


def spegnimento_in_attesa(device, now=None):
    """Ora dello spegnimento chiesto, se è ancora attuale (ADR-0035, punto 7)."""
    now = now or timezone.now()
    if device.shutdown_at and now < device.shutdown_at + SPEGNIMENTO_SCADUTO:
        return device.shutdown_at
    return None


def _aggiornamento(device, data, oggi):
    """Il dispositivo segnala un aggiornamento che ha scaricato e verificato (ADR-0034)."""
    agg = data.get("aggiornamento")
    disponibile = (agg.get("disponibile") if isinstance(agg, dict) else agg) or ""
    if not _versione_valida(disponibile) or not _piu_recente(disponibile, device.app_version):
        return
    if disponibile == device.update_available:
        return
    device.update_available = disponibile[:32]
    sicurezza = bool(agg.get("sicurezza")) if isinstance(agg, dict) else False
    if sicurezza and device.child.rules.auto_security_updates and device.released_at is None:
        device.update_authorized = device.update_available  # di sicurezza: si installa da solo
    else:
        _alert(device, AlertKind.AGGIORNAMENTO, disponibile)


@transaction.atomic
def report(device, data, now=None):
    """Stato periodico del telefono: posizione, uso di oggi, protezioni."""
    now = now or timezone.now()
    oggi = timezone.localdate(now)
    precedenti = device.protections or {}
    protezioni = data.get("protezioni") or {}
    if not isinstance(protezioni, dict):
        raise ValidationError(gettext("protezioni: oggetto non valido."))
    attuali = {
        k: bool(protezioni.get(k))
        for k in PROTEZIONI
        # Se la posizione non serve, il permesso mancante non è una protezione spenta.
        if k in protezioni and (k != "location" or device.location_allowed(oggi))
    }
    spente = [k for k, v in attuali.items() if not v and precedenti.get(k, True)]
    if spente and device.released_at is None and not device.child.is_adult(oggi):
        _alert(device, AlertKind.PROTEZIONE, ", ".join(spente))
    chiamate = data.get("chiamate", device.calls_state)
    if chiamate not in ("", *CallsState.values):
        raise ValidationError(gettext("chiamate: stato non valido."))
    if (
        device.calls_state == CallsState.PRONTO
        and chiamate == CallsState.DA_ATTIVARE
        and device.child.rules.block_calls
        and device.released_at is None
        and not device.child.is_adult(oggi)
    ):
        _alert(device, AlertKind.PROTEZIONE, "calls")
    device.calls_state = chiamate
    device.protections = attuali
    device.last_seen_at = now
    device.silent_alerted_at = None
    device.app_version = str(data.get("versione", device.app_version))[:32]
    if "funzioni" in data:
        funzioni = data["funzioni"]
        if not isinstance(funzioni, list):
            raise ValidationError(gettext("funzioni: elenco non valido."))
        note = set(filtro_web.FUNZIONI.values())
        device.features = sorted({str(f) for f in funzioni[:20]} & note)
    # Il PC si è spento ed è stato riacceso: lo spegnimento chiesto è fatto.
    if device.shutdown_at and now >= device.shutdown_at + timedelta(minutes=1):
        device.shutdown_at = None
    # Aggiornamento già installato: non resta «disponibile» né «autorizzato» (ADR-0035, punto 7).
    if device.update_available and not _piu_recente(device.update_available, device.app_version):
        device.update_available = ""
        device.update_authorized = ""
    _aggiornamento(device, data, oggi)
    device.save(
        update_fields=[
            "protections",
            "calls_state",
            "last_seen_at",
            "silent_alerted_at",
            "app_version",
            "features",
            "update_available",
            "update_authorized",
            "shutdown_at",
        ]
    )

    posizione = data.get("posizione")
    if posizione and device.location_allowed(oggi):
        try:
            lat, lon = float(posizione["lat"]), float(posizione["lon"])
            precisione = posizione.get("precisione")
            precisione = int(precisione) if precisione is not None else None
        except (KeyError, TypeError, ValueError):
            raise ValidationError(gettext("posizione: lat e lon numerici.")) from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValidationError(gettext("posizione fuori scala."))
        LastLocation.scrivi(device, lat, lon, precisione, now)
    elif not device.location_allowed(oggi):
        LastLocation.objects.filter(device=device).delete()

    if "app" in data:
        _aggiorna_app(device, _app_installate(data["app"]))

    uso = data.get("uso") or []
    if not isinstance(uso, list):
        raise ValidationError(gettext("uso: elenco non valido."))
    for voce in uso[:300]:
        try:
            pacchetto = str(voce["pacchetto"])[:255]
            secondi = max(0, min(int(voce["secondi"]), 24 * 3600))
        except (KeyError, TypeError, ValueError):
            raise ValidationError(gettext("uso: pacchetto e secondi.")) from None
        UsageDay.objects.update_or_create(
            device=device,
            day=oggi,
            package=pacchetto,
            defaults={"seconds": secondi, "name": str(voce.get("nome", ""))[:100]},
        )
    return device


def request_extra(device, minutes, note="", package="", name="", now=None):
    _minuti_extra(minutes)
    app = _app(package, name)
    in_attesa = ExtraTimeRequest.objects.filter(child=device.child, status=RequestStatus.IN_ATTESA)
    if in_attesa.filter(package=app["package"]).exists() or in_attesa.count() >= 10:
        raise ValidationError(gettext("C'è già una richiesta in attesa."))
    r = ExtraTimeRequest.objects.create(
        child=device.child, device=device, minutes=minutes, note=(note or "")[:200], **app
    )
    per = app["app_name"] or app["package"]
    _alert(device, AlertKind.TEMPO_EXTRA, f"{minutes} minuti" + (f" · {per}" if per else ""))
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
        raise PermissionDenied(gettext("La scelta è solo dai 18 anni."))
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
    scadenza = now - timedelta(days=WEB_GIORNI)
    e = WebAttempt.objects.filter(at__lt=scadenza).delete()[0]
    f = WebUnblockRequest.objects.filter(created_at__lt=scadenza).delete()[0]
    g = HelpRequest.objects.filter(created_at__lt=now - timedelta(days=AIUTO_GIORNI)).delete()[0]
    return a + b + c + d + e + f + g


# --- Richieste di aiuto (ADR-0043) -----------------------------------------------

AIUTO_GIORNI = 365
AIUTO_AL_GIORNO = 20
AIUTO_LUOGHI = {"", "scuola", "online", "fuori"}


def _posizione(valore):
    if not valore:
        return None
    try:
        lat, lon = float(valore["lat"]), float(valore["lon"])
        acc = valore.get("accuracy")
        acc = None if acc is None else max(0.0, float(acc))
    except (KeyError, TypeError, ValueError):
        raise ValidationError(gettext("posizione: valori non validi.")) from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValidationError(gettext("posizione: fuori dai limiti."))
    return {"lat": lat, "lon": lon, "accuracy": acc}


def request_help(device, tipo, testo="", luogo="", da_quando="", posizione=None, now=None):
    """Il figlio chiede aiuto: arriva solo ai suoi familiari, con un avviso prioritario.

    Funziona anche in pausa, di notte e a tempo finito. La posizione si allega solo per
    «sono in pericolo» e solo se il figlio l'ha scelta sul telefono.
    """
    now = now or timezone.now()
    if tipo not in HelpKind.values:
        raise ValidationError(gettext("tipo: non valido."))
    luogo = str(luogo or "")
    if luogo not in AIUTO_LUOGHI:
        raise ValidationError(gettext("luogo: non valido."))
    if tipo != HelpKind.PERICOLO and posizione:
        raise ValidationError(gettext("posizione: solo per «sono in pericolo»."))
    child = device.child
    if (
        HelpRequest.objects.filter(child=child, created_at__gt=now - timedelta(days=1)).count()
        >= AIUTO_AL_GIORNO
    ):
        raise ValidationError(gettext("Troppe richieste oggi: chiama il 112 o il 19696."))
    r = HelpRequest(child=child, device=device, kind=tipo)
    r.scrivi(
        {
            "testo": str(testo or "")[:2000],
            "luogo": luogo,
            "da_quando": str(da_quando or "")[:100],
            "posizione": _posizione(posizione),
        }
    )
    r.save()
    _alert(device, AlertKind.AIUTO, r.get_kind_display())
    return r


def help_for_parent(child):
    out = []
    for r in child.help_requests.all()[:100]:
        d = r.leggi()
        out.append(
            {
                "id": r.pk,
                "tipo": r.kind,
                "testo": d["testo"],
                "luogo": d["luogo"],
                "da_quando": d["da_quando"],
                "posizione": d["posizione"],
                "creata": r.created_at.isoformat(),
                "letta": r.read_at.isoformat() if r.read_at else None,
            }
        )
    return out


def mark_help_read(user, richiesta, now=None):
    if richiesta.read_at is None:
        richiesta.read_at = now or timezone.now()
        richiesta.read_by = user
        richiesta.save(update_fields=["read_at", "read_by"])
        Alert.objects.filter(
            child=richiesta.child, kind=AlertKind.AIUTO, read_at__isnull=True
        ).update(read_at=richiesta.read_at)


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
        child=child, user=user, viewer_name=_nome_familiare(user, child)[:150], viewed_at=now
    )


# --- Filtri web per età (ADR-0042) ----------------------------------------------------

WEB_AVVISO_OGNI = timedelta(hours=1)
WEB_TENTATIVI_GIORNO = 300
WEB_RICHIESTE_MASSIMO = 10


def web_blocked_categories(child, today):
    """(fascia, categorie bloccate) per il figlio oggi."""
    r = child.rules
    web = r.web
    fascia = filtro_web.fascia(child.birth_date, today)
    if fascia == "adulto":
        # Da maggiorenne decide il ragazzo: il genitore non cambia più le categorie.
        return fascia, list(filtro_web.RESTA_DA_ADULTO) if web["resta_da_adulto"] else []
    base = set(filtro_web.FASCE[fascia])
    for categoria, bloccata in web["categorie"].items():
        if categoria in filtro_web.CATEGORIE:
            (base.add if bloccata else base.discard)(categoria)
    return fascia, [c for c in filtro_web.CATEGORIE if c in base]


def _supporta(device, categoria):
    funzione = filtro_web.FUNZIONI.get(categoria)
    return funzione is None or funzione in (device.features or [])


def web_for_device(child, now=None, device=None):
    """Quello che il dispositivo applica: niente navigazione torna indietro al server."""
    now = now or timezone.now()
    oggi = timezone.localdate(now)
    fascia, bloccate = web_blocked_categories(child, oggi)
    if device is not None:
        # Le app vecchie, o quelle per i negozi, non ricevono le categorie che non sanno
        # applicare: una lista silenziosa trattata come normale farebbe centinaia di notifiche.
        bloccate = [c for c in bloccate if _supporta(device, c)]
    web = child.rules.web
    minorenne = fascia != "adulto"
    attivo = minorenne or bool(bloccate)
    liste = filtro_web.indice()
    categorie_liste = [*bloccate, filtro_web.DOH] if attivo else []
    return {
        "attivo": attivo,
        "fascia": fascia,
        "categorie": bloccate,
        "nomi_categorie": {c: filtro_web.CATEGORIE[c][0] for c in bloccate},
        # Niente notifica al figlio e niente tentativi al server per queste.
        "silenziose": [c for c in bloccate if c in filtro_web.SILENZIOSE],
        # Le eccezioni del genitore valgono solo per i minorenni.
        # I siti di aiuto vengono prima di tutto: «consentiti» vince su «bloccati» e sulle liste.
        "consentiti": [*filtro_web.SITI_DI_AIUTO, *web["consentiti"]] if attivo else [],
        "bloccati": web["bloccati"] if minorenne else [],
        "liste": {c: liste[c] for c in categorie_liste if c in liste},
        "ricerca_sicura": filtro_web.RICERCA_SICURA if minorenne else [],
        "doh_spento": filtro_web.DOH_SPENTO if attivo else [],
    }


def _siti(valore, campo):
    if not isinstance(valore, list) or len(valore) > filtro_web.SITI_MASSIMO:
        raise ValidationError(f"{campo}: elenco di al più {filtro_web.SITI_MASSIMO} siti.")
    siti = []
    for v in valore:
        try:
            nome = filtro_web.nome_sito(v)
        except ValueError:
            raise ValidationError(f"{campo}: «{str(v)[:60]}» non è un nome di sito.") from None
        if nome not in siti:
            siti.append(nome)
    return siti


def set_web(child, data):
    """Il genitore cambia categorie e siti. Solo i campi presenti in [data]."""
    r = Rules.objects.select_for_update().get(child=child)
    if filtro_web.fascia(child.birth_date, timezone.localdate()) == "adulto":
        raise ValidationError(gettext("Da maggiorenne il filtro web lo decide il ragazzo."))
    web = r.web
    if "categorie" in data:
        categorie = data["categorie"]
        if not isinstance(categorie, dict) or any(
            c not in filtro_web.CATEGORIE or not isinstance(v, bool) for c, v in categorie.items()
        ):
            raise ValidationError(
                gettext("Categorie: {categoria: vero per bloccarla, falso per aprirla}.")
            )
        web["categorie"] = categorie
    if "consentiti" in data:
        web["consentiti"] = _siti(data["consentiti"], "Siti consentiti")
    if "bloccati" in data:
        web["bloccati"] = _siti(data["bloccati"], "Siti bloccati")
    doppi = set(web["consentiti"]) & set(web["bloccati"])
    if doppi:
        raise ValidationError(
            gettext("Un sito non può essere sia consentito sia bloccato: %(sito)s.")
            % {"sito": min(doppi)}
        )
    r.web = web
    r.version += 1
    r.save(update_fields=["web_encrypted", "version", "updated_at"])
    return r


def set_web_adult(device, resta, now=None):
    """Da maggiorenne il ragazzo sceglie se tenere il filtro (solo adulti e azzardo)."""
    now = now or timezone.now()
    child = device.child
    if filtro_web.fascia(child.birth_date, timezone.localdate(now)) != "adulto":
        raise PermissionDenied(gettext("Fino a 18 anni il filtro web lo decidono i familiari."))
    r = Rules.objects.select_for_update().get(child=child)
    web = r.web
    web["resta_da_adulto"] = bool(resta)
    r.web = web
    r.version += 1
    r.save(update_fields=["web_encrypted", "version", "updated_at"])
    return device


def record_web_attempt(device, sito, categoria, now=None):
    """Il dispositivo segnala un sito bloccato: si salva (cifrato) e si avvisa al massimo una
    volta all'ora per lo stesso sito. Restituisce True se è partito un avviso."""
    now = now or timezone.now()
    try:
        sito = filtro_web.nome_sito(sito)
    except ValueError:
        raise ValidationError(gettext("sito: nome non valido.")) from None
    if categoria not in (*filtro_web.CATEGORIE, filtro_web.DOH, "genitore"):
        raise ValidationError(gettext("categoria: non valida."))
    child = device.child
    if categoria in filtro_web.SILENZIOSE:
        return False  # pubblicità e simili: nessun dato raccolto, nessun avviso
    if child.is_adult(timezone.localdate(now)):
        return False  # da maggiorenne il filtro è suo: niente al genitore
    oggi = WebAttempt.objects.filter(child=child, at__gte=now - timedelta(days=1))
    if oggi.count() >= WEB_TENTATIVI_GIORNO:
        return False
    recenti = [a.leggi()["sito"] for a in oggi.filter(at__gte=now - WEB_AVVISO_OGNI)]
    tentativo = WebAttempt(child=child, device=device, at=now)
    tentativo.scrivi({"sito": sito, "categoria": categoria})
    tentativo.save()
    if sito in recenti:
        return False
    nome = filtro_web.CATEGORIE.get(categoria, ("",))[0] or (
        "DNS cifrato" if categoria == filtro_web.DOH else "bloccato da un familiare"
    )
    # Nell'avviso solo la categoria: il sito sta, cifrato, nell'elenco dei tentativi.
    _alert(device, AlertKind.SITO_BLOCCATO, nome)
    return True


def request_web_unblock(device, sito, nota=""):
    try:
        sito = filtro_web.nome_sito(sito)
    except ValueError:
        raise ValidationError(gettext("sito: nome non valido.")) from None
    child = device.child
    in_attesa = WebUnblockRequest.objects.filter(child=child, status=RequestStatus.IN_ATTESA)
    if in_attesa.count() >= WEB_RICHIESTE_MASSIMO or any(
        r.leggi()["sito"] == sito for r in in_attesa
    ):
        raise ValidationError(gettext("C'è già una richiesta in attesa."))
    r = WebUnblockRequest(child=child, device=device)
    r.scrivi({"sito": sito, "nota": str(nota or "")[:200]})
    r.save()
    _alert(device, AlertKind.SITO_RICHIESTA)
    return r


def decide_web_request(user, richiesta, approve, now=None):
    """Vale la prima decisione. Se approvata, il sito diventa consentito."""
    now = now or timezone.now()
    r = Rules.objects.select_for_update().get(child_id=richiesta.child_id)
    richiesta.refresh_from_db()
    if richiesta.status != RequestStatus.IN_ATTESA:
        raise ValidationError(gettext("La richiesta è già stata decisa."))
    child_for(user, richiesta.child_id)
    richiesta.status = RequestStatus.APPROVATA if approve else RequestStatus.RESPINTA
    richiesta.decided_by = user
    richiesta.decided_at = now
    richiesta.save(update_fields=["status", "decided_by", "decided_at"])
    if approve:
        web = r.web
        sito = richiesta.leggi()["sito"]
        web["bloccati"] = [s for s in web["bloccati"] if s != sito]
        if sito not in web["consentiti"]:
            if len(web["consentiti"]) >= filtro_web.SITI_MASSIMO:
                raise ValidationError(gettext("Troppi siti consentiti: togline qualcuno."))
            web["consentiti"].append(sito)
        r.web = web
        r.version += 1
        r.save(update_fields=["web_encrypted", "version", "updated_at"])
    return richiesta


def web_for_parent(child, now=None):
    """Scheda del filtro web per i familiari."""
    now = now or timezone.now()
    oggi = timezone.localdate(now)
    fascia, bloccate = web_blocked_categories(child, oggi)
    web = child.rules.web
    base = set(filtro_web.FASCE[fascia])
    dispositivi = [d for d in child.devices.all() if d.released_at is None]
    tentativi = [
        {"sito": d["sito"], "categoria": d["categoria"], "il": a.at.isoformat()}
        for a in child.web_attempts.all()[:50]
        for d in [a.leggi()]
    ]
    return {
        "attivo": fascia != "adulto" or bool(bloccate),
        "fascia": fascia,
        "nome_fascia": filtro_web.NOMI_FASCE[fascia],
        "data_nascita_mancante": child.birth_date is None,
        "modificabile": fascia != "adulto",
        "categorie": [
            {
                "chiave": c,
                "nome": nome,
                "bloccata": c in bloccate,
                "di_base": c in base,
                "silenziosa": c in filtro_web.SILENZIOSE,
                # Dispositivi che non la applicano (app vecchia o versione per i negozi).
                "non_supportata_da": [
                    d.model or str(d.get_kind_display()) for d in dispositivi if not _supporta(d, c)
                ],
                "supportata": not dispositivi or any(_supporta(d, c) for d in dispositivi),
            }
            for c, (nome, _) in filtro_web.CATEGORIE.items()
        ],
        "consentiti": web["consentiti"],
        "bloccati": web["bloccati"],
        "liste_pronte": bool(filtro_web.indice()),
        "tentativi": tentativi,
        "tentativi_oggi": child.web_attempts.filter(at__date=oggi).count(),
        "richieste": [
            {"id": r.pk, "stato": r.status, "il": r.created_at.isoformat()} | r.leggi()
            for r in child.web_requests.all()[:20]
        ],
    }


def check_web(now=None):
    """Controlli giornalieri: cambio di fascia d'età e riepilogo dei siti bloccati di ieri."""
    now = now or timezone.now()
    oggi = timezone.localdate(now)
    ieri = oggi - timedelta(days=1)
    avvisi = 0
    for child in Child.objects.select_related("rules"):
        r = child.rules
        fascia = filtro_web.fascia(child.birth_date, oggi)
        if r.web_band != fascia:
            if r.web_band:  # la prima volta si registra e basta
                Alert.objects.create(
                    child=child, kind=AlertKind.FASCIA_WEB, detail=filtro_web.NOMI_FASCE[fascia]
                )
                avvisi += 1
            r.web_band = fascia
            r.version += 1
            r.save(update_fields=["web_band", "version"])
        if Alert.objects.filter(
            child=child, kind=AlertKind.RIEPILOGO_WEB, created_at__date=oggi
        ).exists():
            continue
        per_categoria = {}
        for a in child.web_attempts.filter(at__date=ieri):
            c = a.leggi()["categoria"]
            per_categoria[c] = per_categoria.get(c, 0) + 1
        if per_categoria:
            totale = sum(per_categoria.values())
            dettaglio = ", ".join(
                f"{filtro_web.CATEGORIE.get(c, (c,))[0]} {n}"
                for c, n in sorted(per_categoria.items(), key=lambda x: -x[1])
            )
            Alert.objects.create(
                child=child, kind=AlertKind.RIEPILOGO_WEB, detail=f"ieri {totale}: {dettaglio}"
            )
            avvisi += 1
    return avvisi
