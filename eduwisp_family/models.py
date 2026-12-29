# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Dati del Family Control (ADR-0014, ADR-0024).

Dominio separato dalla scuola: nessun collegamento agli studenti, alle classi o ai tablet
dell'istituto. La posizione è solo l'ultima (nessuno storico); il tempo d'uso si conserva
per [USO_GIORNI] giorni.
"""

import json
import uuid
from datetime import date

from django.conf import settings
from django.db import models
from django.utils import timezone
from eduwisp_users import cifratura

MAGGIORE_ETA = 18
USO_GIORNI = 30
"""Riepiloghi d'uso conservati, poi cancellati (minimizzazione)."""
ACCESSI_GIORNI = 90
"""Registro di chi ha visto la posizione, poi cancellato."""
WEB_GIORNI = 30
"""Tentativi di aprire siti bloccati, poi cancellati (ADR-0042)."""


def scrivi_json(valore, contesto):
    return cifratura.cifra(json.dumps(valore), contesto)


def leggi_json(cifrato, contesto, vuoto):
    return json.loads(cifratura.decifra(cifrato, contesto)) if cifrato else vuoto


class Child(models.Model):
    """Figlio nel Family Control: lo crea il genitore, nessun legame con la scuola."""

    name = models.CharField("nome", max_length=60)
    birth_date = models.DateField("data di nascita", null=True, blank=True)
    created_at = models.DateTimeField("creato il", auto_now_add=True)

    class Meta:
        verbose_name = "figlio"
        verbose_name_plural = "figli"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def is_adult(self, today=None):
        if self.birth_date is None:
            return False
        today = today or timezone.localdate()
        anni = today.year - self.birth_date.year
        if (today.month, today.day) < (self.birth_date.month, self.birth_date.day):
            anni -= 1
        return anni >= MAGGIORE_ETA


class GuardianRole(models.TextChoices):
    """Chi è per il figlio: distingue anche due familiari con lo stesso nome."""

    PAPA = "papa", "papà"
    MAMMA = "mamma", "mamma"
    NONNO = "nonno", "nonno"
    NONNA = "nonna", "nonna"
    TUTORE = "tutore", "tutore"


class ChildGuardian(models.Model):
    """Familiare che gestisce il Family Control del figlio."""

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="guardians")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="family_children"
    )
    role = models.CharField("ruolo", max_length=10, choices=GuardianRole.choices, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "familiare"
        verbose_name_plural = "familiari"
        constraints = [
            models.UniqueConstraint(fields=["child", "user"], name="familiare_una_volta")
        ]

    def __str__(self):
        return f"{self.user} → {self.child}"

    @property
    def display_name(self):
        """«Mario Rossi (papà)»: il ruolo accanto al nome, in ogni elenco e avviso."""
        nome = self.user.get_full_name() or self.user.get_username()
        return f"{nome} ({self.get_role_display()})" if self.role else nome


class Rules(models.Model):
    """Regole del figlio: limite totale e pausa per tutti i dispositivi; notte e app sono il
    modello dei dispositivi (ognuno ha le sue) e, cambiate qui, valgono per tutti."""

    child = models.OneToOneField(Child, on_delete=models.CASCADE, related_name="rules")
    daily_limit_minutes = models.PositiveIntegerField(
        "limite giornaliero (minuti)", null=True, blank=True
    )
    bedtime_start = models.TimeField("blocco notturno dalle", null=True, blank=True)
    bedtime_end = models.TimeField("blocco notturno fino alle", null=True, blank=True)
    # Regole delle app: modello per i dispositivi collegati d'ora in poi e per «applica a tutti».
    # Ogni dispositivo ha le sue (FamilyDevice): le app di un telefono non sono quelle del PC.
    blocked_apps = models.JSONField("app bloccate", default=list, blank=True)
    # Con «solo le scelte» tutto è bloccato, anche le app nuove, tranne queste e quelle a tempo.
    only_chosen = models.BooleanField("solo le app scelte", default=False)
    chosen_apps = models.JSONField("app scelte", default=list, blank=True)
    # In partenza tutto è libero, ma un'app installata dopo il collegamento va approvata.
    approve_new = models.BooleanField("approva le app nuove", default=True)
    app_limits = models.JSONField("limiti per app (minuti)", default=dict, blank=True)
    # Chiamate in uscita: passano solo le emergenze e la rubrica dei familiari (ADR-0029).
    block_calls = models.BooleanField("blocca le chiamate", default=False)
    # Aggiornamenti di sicurezza installati senza aspettare il genitore (ADR-0034),
    # sempre solo se firmati.
    auto_security_updates = models.BooleanField(
        "installa da solo gli aggiornamenti di sicurezza", default=False
    )
    always_allowed = models.JSONField("app sempre consentite", default=list, blank=True)
    pause_until = models.DateTimeField("blocco temporaneo fino a", null=True, blank=True)
    # Impronta PBKDF2 del PIN del familiare, cifrata: un PIN di 6 cifre si indovinerebbe.
    pin_encrypted = models.TextField(blank=True, editable=False)
    # Filtro web (ADR-0042): categorie cambiate dal genitore e siti consentiti o bloccati.
    # Cifrato: i siti dicono molto della famiglia.
    web_encrypted = models.TextField(blank=True, editable=False)
    # Ultima fascia d'età vista: quando cambia, avviso ai familiari.
    web_band = models.CharField(max_length=10, blank=True, editable=False)
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "regole"
        verbose_name_plural = "regole"

    def __str__(self):
        return f"Regole di {self.child}"

    def _contesto_pin(self):
        return f"eduwisp_family.Rules.pin:{self.child_id}"

    def scrivi_pin(self, impronta):
        self.pin_encrypted = cifratura.cifra(impronta, self._contesto_pin())

    def leggi_pin(self):
        """Impronta del PIN da dare ai dispositivi del figlio, o None."""
        if not self.pin_encrypted:
            return None
        return cifratura.decifra(self.pin_encrypted, self._contesto_pin())

    WEB_VUOTO = {"categorie": {}, "consentiti": [], "bloccati": [], "resta_da_adulto": False}

    @property
    def web(self):
        """{"categorie": {categoria: bloccata}, "consentiti", "bloccati", "resta_da_adulto"}."""
        dati = leggi_json(self.web_encrypted, f"eduwisp_family.Rules.web:{self.child_id}", {})
        return self.WEB_VUOTO | dati

    @web.setter
    def web(self, valore):
        self.web_encrypted = scrivi_json(valore, f"eduwisp_family.Rules.web:{self.child_id}")


class DeviceKind(models.TextChoices):
    TELEFONO = "phone", "telefono"
    TABLET = "tablet", "tablet"
    COMPUTER = "computer", "computer"


class FamilyDevice(models.Model):
    """Telefono, tablet o computer personale del figlio, collegato con un codice (ADR-0024)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="devices")
    kind = models.CharField(
        "tipo", max_length=10, choices=DeviceKind.choices, default=DeviceKind.TELEFONO
    )
    model = models.CharField("modello", max_length=64, blank=True)
    app_version = models.CharField("versione dell'app", max_length=32, blank=True)
    secret_hash = models.CharField(max_length=64, editable=False)
    paired_at = models.DateTimeField("collegato il", auto_now_add=True)
    last_seen_at = models.DateTimeField("ultimo contatto", null=True, blank=True)
    protections = models.JSONField("protezioni attive", default=dict, blank=True)
    # Funzioni che questa versione dell'app sa applicare (per esempio «pubblicita»): la
    # versione per i negozi di app può non averle (ADR-0042).
    features = models.JSONField("funzioni dell'app", default=list, blank=True)
    # Solo l'elenco attuale, {pacchetto: nome}, cifrato: può rivelare salute, fede o abitudini.
    installed_encrypted = models.TextField(blank=True, editable=False)
    # Primo elenco ricevuto: quelle app c'erano già e sono approvate.
    apps_baseline = models.BooleanField(default=False, editable=False)
    # Regole delle app di questo dispositivo (stesso significato dei campi di Rules).
    blocked_apps = models.JSONField("app bloccate", default=list, blank=True)
    only_chosen = models.BooleanField("solo le app scelte", default=False)
    chosen_apps = models.JSONField("app scelte", default=list, blank=True)
    approve_new = models.BooleanField("approva le app nuove", default=True)
    # Anche questo elenco dice quali app usa il figlio: cifrato come quello installato.
    approved_encrypted = models.TextField(blank=True, editable=False)
    app_limits = models.JSONField("limiti per app (minuti)", default=dict, blank=True)
    always_allowed = models.JSONField("app sempre consentite", default=list, blank=True)
    location_enabled = models.BooleanField("posizione scelta dal familiare", default=True)
    live_until = models.DateTimeField(null=True, blank=True, editable=False)
    daily_limit_minutes = models.PositiveIntegerField(
        "limite giornaliero di questo dispositivo (minuti)", null=True, blank=True
    )
    # Notte di questo dispositivo: parte da quella del figlio e si cambia da sola.
    bedtime_start = models.TimeField("blocco notturno dalle", null=True, blank=True)
    bedtime_end = models.TimeField("blocco notturno fino alle", null=True, blank=True)
    location_consent = models.BooleanField(
        "consenso alla posizione (dai 18 anni)", null=True, blank=True
    )
    calls_state = models.CharField("blocco delle chiamate", max_length=12, blank=True)
    # Aggiornamenti automatici firmati (ADR-0034): versione verificata dal dispositivo
    # e versione autorizzata dal genitore.
    update_available = models.CharField("aggiornamento disponibile", max_length=32, blank=True)
    update_authorized = models.CharField("aggiornamento autorizzato", max_length=32, blank=True)
    # Solo computer: il genitore lo fa spegnere, con qualche minuto per salvare il lavoro.
    shutdown_at = models.DateTimeField("spegnimento alle", null=True, blank=True)
    removal_requested_at = models.DateTimeField("rimozione chiesta il", null=True, blank=True)
    released_at = models.DateTimeField("rimozione confermata il", null=True, blank=True)
    silent_alerted_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "telefono del figlio"
        verbose_name_plural = "telefoni dei figli"

    def __str__(self):
        return f"{self.model or 'Telefono'} di {self.child}"

    @property
    def installed_apps(self):
        """{pacchetto: nome} in chiaro solo in memoria."""
        return leggi_json(
            self.installed_encrypted, f"eduwisp_family.FamilyDevice.app:{self.pk}", {}
        )

    @installed_apps.setter
    def installed_apps(self, valore):
        contesto = f"eduwisp_family.FamilyDevice.app:{self.pk}"
        self.installed_encrypted = scrivi_json(valore, contesto)

    @property
    def approved_apps(self):
        """App già viste o approvate su questo dispositivo, in chiaro solo in memoria."""
        return leggi_json(
            self.approved_encrypted, f"eduwisp_family.FamilyDevice.approvate:{self.pk}", []
        )

    @approved_apps.setter
    def approved_apps(self, valore):
        contesto = f"eduwisp_family.FamilyDevice.approvate:{self.pk}"
        self.approved_encrypted = scrivi_json(valore, contesto)

    def location_allowed(self, today=None):
        """Solo se il familiare la tiene accesa su questo dispositivo (sempre visibile al
        figlio); dai 18 anni serve anche il consenso del ragazzo."""
        return self.location_enabled and (
            not self.child.is_adult(today) or self.location_consent is True
        )


class CallsState(models.TextChoices):
    """Cosa può fare il dispositivo con le chiamate, come lo dichiara la sua app."""

    NON_SUPPORTATO = "unsupported", "non può bloccare le chiamate"
    DA_ATTIVARE = "missing", "permesso da attivare"
    PRONTO = "ready", "pronto"


class PairingCode(models.Model):
    """Codice monouso per collegare il telefono del figlio, valido pochi minuti."""

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="pairing_codes")
    code_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        verbose_name = "codice di collegamento"
        verbose_name_plural = "codici di collegamento"

    def __str__(self):
        return f"Codice per {self.child}"


class GuardianInvite(models.Model):
    """Codice monouso con cui un familiare invita l'altro genitore a seguire il figlio."""

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="invites")
    code_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = "invito di un familiare"
        verbose_name_plural = "inviti dei familiari"

    def __str__(self):
        return f"Invito per {self.child}"


class LastLocation(models.Model):
    """Solo l'ultima posizione: si sovrascrive, nessuno storico (ADR-0024).

    Coordinate e precisione sono **cifrate** (ADR-0025): una copia del database senza la
    chiave non dice dove si trova il figlio. Il valore cifrato è legato al telefono.
    """

    device = models.OneToOneField(
        FamilyDevice, on_delete=models.CASCADE, primary_key=True, related_name="location"
    )
    data_encrypted = models.TextField(editable=False)
    taken_at = models.DateTimeField()

    class Meta:
        verbose_name = "ultima posizione"
        verbose_name_plural = "ultime posizioni"

    def __str__(self):
        return f"Ultima posizione di {self.device}"

    @staticmethod
    def _contesto(device_id):
        return f"eduwisp_family.LastLocation:{device_id}"

    @classmethod
    def scrivi(cls, device, lat, lon, accuracy_m, taken_at):
        dati = json.dumps({"lat": lat, "lon": lon, "precisione": accuracy_m})
        return cls.objects.update_or_create(
            device=device,
            defaults={
                "data_encrypted": cifratura.cifra(dati, cls._contesto(device.pk)),
                "taken_at": taken_at,
            },
        )[0]

    def leggi(self):
        """{"lat", "lon", "precisione"} in chiaro, solo in memoria."""
        return json.loads(cifratura.decifra(self.data_encrypted, self._contesto(self.device_id)))


class Place(models.Model):
    """Luogo salvato da un familiare («casa», «nonni», «scuola»): nome e coordinate **cifrati**.

    Non si registra mai quando il figlio ci va: il confronto con l'ultima posizione lo fa l'app
    del genitore, sul momento.
    """

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="places")
    data_encrypted = models.TextField(editable=False)

    class Meta:
        verbose_name = "luogo salvato"
        verbose_name_plural = "luoghi salvati"
        ordering = ["pk"]

    def __str__(self):
        return f"Luogo di {self.child}"

    def _contesto(self):
        return f"eduwisp_family.Place:{self.child_id}"

    def scrivi(self, dati):
        self.data_encrypted = cifratura.cifra(json.dumps(dati), self._contesto())

    def leggi(self):
        """{"nome", "lat", "lon", "raggio"} in chiaro, solo in memoria."""
        return json.loads(cifratura.decifra(self.data_encrypted, self._contesto()))


class FamilyNumber(models.Model):
    """Rubrica della famiglia: numero che i figli possono sempre chiamare (genitori, nonni, zii).
    Lo aggiunge un familiare una volta sola e vale per tutti i figli che segue; i numeri di un
    figlio sono quelli di tutti i suoi familiari. Nome e numero di un'altra persona, quindi
    **cifrati**. Nessun registro delle chiamate (ADR-0029)."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="family_numbers"
    )
    data_encrypted = models.TextField(editable=False)

    class Meta:
        verbose_name = "numero della rubrica di famiglia"
        verbose_name_plural = "rubrica di famiglia"
        ordering = ["pk"]

    def __str__(self):
        return f"Numero della famiglia di {self.owner}"

    def _contesto(self):
        return f"eduwisp_family.FamilyNumber:{self.owner_id}"

    def scrivi(self, dati):
        self.data_encrypted = cifratura.cifra(json.dumps(dati), self._contesto())

    def leggi(self):
        """{"nome", "numero"} in chiaro, solo in memoria."""
        return json.loads(cifratura.decifra(self.data_encrypted, self._contesto()))


class LocationView(models.Model):
    """Chi ha visto la posizione del figlio e quando (senza coordinate), per la trasparenza tra
    familiari e per dimostrare il rispetto del GDPR. Conservato [ACCESSI_GIORNI] giorni."""

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="location_views")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    viewer_name = models.CharField(max_length=150)
    viewed_at = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "accesso alla posizione"
        verbose_name_plural = "accessi alla posizione"
        ordering = ["-viewed_at"]

    def __str__(self):
        return f"{self.viewer_name} ha visto la posizione di {self.child}"


class UsageDay(models.Model):
    """Tempo d'uso di un'app in un giorno, conservato [USO_GIORNI] giorni."""

    device = models.ForeignKey(FamilyDevice, on_delete=models.CASCADE, related_name="usage")
    day = models.DateField(default=date.today)
    package = models.CharField(max_length=255)
    name = models.CharField(max_length=100, blank=True)
    seconds = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "uso giornaliero"
        verbose_name_plural = "uso giornaliero"
        constraints = [
            models.UniqueConstraint(fields=["device", "day", "package"], name="uso_unico")
        ]

    def __str__(self):
        return f"{self.package} {self.day}: {self.seconds} s"


class RequestStatus(models.TextChoices):
    IN_ATTESA = "pending", "in attesa"
    APPROVATA = "approved", "approvata"
    RESPINTA = "rejected", "respinta"


class ExtraTimeRequest(models.Model):
    """Tempo extra: chiesto dal figlio e deciso da un familiare, o concesso direttamente.

    Con [package] vale solo per quell'app, a partire da [start_seconds] di uso di oggi.
    """

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="extra_requests")
    device = models.ForeignKey(FamilyDevice, on_delete=models.SET_NULL, null=True)
    minutes = models.PositiveIntegerField()
    package = models.CharField("solo per l'app", max_length=255, blank=True)
    app_name = models.CharField("nome dell'app", max_length=100, blank=True)
    start_seconds = models.PositiveIntegerField(null=True, blank=True, editable=False)
    note = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=10, choices=RequestStatus.choices, default=RequestStatus.IN_ATTESA
    )
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        verbose_name = "richiesta di tempo extra"
        verbose_name_plural = "richieste di tempo extra"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.minutes} minuti per {self.child} ({self.get_status_display()})"


class AlertKind(models.TextChoices):
    PROTEZIONE = "protection", "protezione disattivata"
    SILENZIO = "silent", "il telefono non comunica"
    RIMOZIONE = "removal", "il figlio chiede di disinstallare"
    TEMPO_EXTRA = "extra_time", "richiesta di tempo extra"
    NUOVA_APP = "new_app", "nuova app da approvare"
    FAMILIARE = "guardian", "un familiare si è aggiunto"
    AGGIORNAMENTO = "update", "aggiornamento da autorizzare"
    SITO_BLOCCATO = "web_blocked", "sito bloccato"
    SITO_RICHIESTA = "web_request", "il figlio chiede di aprire un sito"
    FASCIA_WEB = "web_age", "filtro web: nuova fascia d'età"
    RIEPILOGO_WEB = "web_summary", "riepilogo dei siti bloccati"
    AIUTO = "help", "richiesta di aiuto"


class Alert(models.Model):
    """Avviso per i familiari del figlio."""

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="alerts")
    device = models.ForeignKey(FamilyDevice, on_delete=models.CASCADE, null=True)
    kind = models.CharField(max_length=20, choices=AlertKind.choices)
    detail = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "avviso"
        verbose_name_plural = "avvisi"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.child}"


class HelpKind(models.TextChoices):
    PERICOLO = "danger", "sono in pericolo"
    BULLISMO = "bullying", "qualcuno mi fa del male o mi prende in giro"


class HelpRequest(models.Model):
    """Richiesta di aiuto del figlio (ADR-0043): solo per i genitori, mai per la scuola.

    Testo, luogo, da quando ed eventuale posizione sono **cifrati**; si cancella un anno dopo.
    """

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="help_requests")
    device = models.ForeignKey(FamilyDevice, on_delete=models.SET_NULL, null=True)
    kind = models.CharField(max_length=10, choices=HelpKind.choices)
    data_encrypted = models.TextField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    read_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        verbose_name = "richiesta di aiuto"
        verbose_name_plural = "richieste di aiuto"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.child}"

    def _contesto(self):
        return f"eduwisp_family.HelpRequest:{self.child_id}"

    def scrivi(self, dati):
        self.data_encrypted = cifratura.cifra(json.dumps(dati), self._contesto())

    def leggi(self):
        """{"testo", "luogo", "da_quando", "posizione"} in chiaro, solo in memoria."""
        return json.loads(cifratura.decifra(self.data_encrypted, self._contesto()))


def impronta_codice_fiscale(codice):
    """Impronta non reversibile senza la chiave del progetto, per trovare i doppioni."""
    from django.utils.crypto import salted_hmac

    return salted_hmac("eduwisp_family.codice_fiscale", codice, algorithm="sha256").hexdigest()


class GuardianSignup(models.Model):
    """Registrazione di un genitore dal sito (ADR-0038): l'account nasce **spento**.

    Si accende solo dopo due passi: il genitore conferma l'indirizzo email con il link
    ricevuto (token monouso, salvato solo come hash) e un amministratore dell'istanza
    approva la richiesta. Nessun legame con la scuola: il genitore poi crea i propri figli
    dall'app.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="family_signup"
    )
    token_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    created_at = models.DateTimeField("richiesta il", auto_now_add=True)
    expires_at = models.DateTimeField("il link scade il")
    adult_declared_at = models.DateTimeField(
        "dichiarazione di maggiore età e responsabilità genitoriale il"
    )
    email_verified_at = models.DateTimeField("email confermata il", null=True, blank=True)
    approved_at = models.DateTimeField("approvata il", null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="approvata da",
    )
    # Dati per riconoscere il genitore (chiesti da Michele il 30 dicembre 2026), che
    # l'amministratore confronta prima di approvare. Il codice fiscale è cifrato; l'impronta
    # (HMAC con la chiave del progetto) blocca i doppioni senza tenerlo in chiaro.
    birth_date = models.DateField("data di nascita", null=True, blank=True)
    birth_place = models.CharField("luogo di nascita", max_length=80, blank=True)
    tax_code_encrypted = models.TextField(blank=True)
    tax_code_digest = models.CharField(max_length=64, unique=True, null=True, blank=True)

    CONTESTO_CF = "eduwisp_family.GuardianSignup.tax_code"

    class Meta:
        verbose_name = "registrazione di un genitore"
        verbose_name_plural = "registrazioni dei genitori"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Registrazione di {self.user.email}"

    def imposta_codice_fiscale(self, codice):
        self.tax_code_encrypted = cifratura.cifra(codice, self.CONTESTO_CF)
        self.tax_code_digest = impronta_codice_fiscale(codice)

    @property
    def codice_fiscale(self):
        if not self.tax_code_encrypted:
            return ""
        return cifratura.decifra(self.tax_code_encrypted, self.CONTESTO_CF)

    @property
    def stato(self):
        if self.approved_at:
            return "approvata"
        if self.email_verified_at:
            return "da approvare"
        return "email da confermare"


class WebAttempt(models.Model):
    """Tentativo di aprire un sito bloccato (ADR-0042): nome del sito e categoria, **cifrati**.

    Mai l'indirizzo completo della pagina, né il resto della navigazione. Conservato
    [WEB_GIORNI] giorni.
    """

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="web_attempts")
    device = models.ForeignKey(FamilyDevice, on_delete=models.SET_NULL, null=True)
    data_encrypted = models.TextField(editable=False)
    at = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "sito bloccato"
        verbose_name_plural = "siti bloccati"
        ordering = ["-at"]

    def __str__(self):
        return f"Sito bloccato per {self.child}"

    def _contesto(self):
        return f"eduwisp_family.WebAttempt:{self.child_id}"

    def scrivi(self, dati):
        self.data_encrypted = cifratura.cifra(json.dumps(dati), self._contesto())

    def leggi(self):
        """{"sito", "categoria"} in chiaro, solo in memoria."""
        return json.loads(cifratura.decifra(self.data_encrypted, self._contesto()))


class WebUnblockRequest(models.Model):
    """Il figlio chiede di aprire un sito bloccato; un familiare decide. Sito **cifrato**."""

    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name="web_requests")
    device = models.ForeignKey(FamilyDevice, on_delete=models.SET_NULL, null=True)
    data_encrypted = models.TextField(editable=False)
    status = models.CharField(
        max_length=10, choices=RequestStatus.choices, default=RequestStatus.IN_ATTESA
    )
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        verbose_name = "richiesta di aprire un sito"
        verbose_name_plural = "richieste di aprire un sito"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Richiesta di {self.child} ({self.get_status_display()})"

    def _contesto(self):
        return f"eduwisp_family.WebUnblockRequest:{self.child_id}"

    def scrivi(self, dati):
        self.data_encrypted = cifratura.cifra(json.dumps(dati), self._contesto())

    def leggi(self):
        """{"sito", "nota"} in chiaro, solo in memoria."""
        return json.loads(cifratura.decifra(self.data_encrypted, self._contesto()))
