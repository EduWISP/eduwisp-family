# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Amministrazione del controllo familiare (ADR-0024, ADR-0031).

I modelli si registrano sul sito **famiglia** (``family_admin``, montato su ``/family/``),
distinto dall'amministrazione scuola. L'accesso è governato dal login: un amministratore
di scuola non può entrare qui (così la scuola non vede i dati dei minori, ADR-0024);
entra il superuser che gestisce la propria VM, e — solo dove abilitato — il familiare.

Anche su un'installazione mista (all-in-one, come la demo) i dati famiglia stanno qui e
non nell'amministrazione scuola: restano separati e non visibili a chi amministra la scuola.

È pensata per la lettura: i dati di posizione dei minori restano in sola lettura anche per
il superuser; figli, regole e familiari si possono correggere. La gestione quotidiana resta
l'app, e una gestione web amichevole per i genitori sarà un portale dedicato, non questa
console tecnica.
"""

from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from eduwisp_users import cifratura
from eduwisp_users.admin_sites import family_admin

from . import models, registrazione


class SolaLettura(admin.ModelAdmin):
    """Vista di sola lettura: nessun inserimento, modifica o cancellazione, neppure da superuser."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]


class FamiliareInline(admin.TabularInline):
    model = models.ChildGuardian
    fields = ["user", "role"]
    autocomplete_fields = ["user"]
    extra = 0


@admin.register(models.Child, site=family_admin)
class ChildAdmin(admin.ModelAdmin):
    list_display = ["name", "birth_date", "created_at"]
    search_fields = ["name"]
    readonly_fields = ["created_at"]
    inlines = [FamiliareInline]


@admin.register(models.Rules, site=family_admin)
class RulesAdmin(admin.ModelAdmin):
    list_display = ["child", "daily_limit_minutes", "block_calls", "updated_at"]
    readonly_fields = ["version", "updated_at"]
    autocomplete_fields = ["child"]


# Stato e storico: solo lettura (dati di minori e posizioni, ADR-0024).
for _modello in (
    models.FamilyDevice,
    models.FamilyNumber,
    models.PairingCode,
    models.GuardianInvite,
    models.LastLocation,
    models.Place,
    models.LocationView,
    models.UsageDay,
    models.ExtraTimeRequest,
    models.Alert,
):
    family_admin.register(_modello, SolaLettura)


# Il modello utente, ri-registrato sul sito famiglia: serve all'autocomplete dei familiari
# e alla gestione degli account dei genitori (reset password) da parte del superuser.
family_admin.register(get_user_model(), UserAdmin)


@admin.register(models.GuardianSignup, site=family_admin)
class GuardianSignupAdmin(admin.ModelAdmin):
    """Registrazioni dei genitori dal sito (ADR-0038): si approvano o si rifiutano da qui."""

    list_display = [
        "email",
        "nome_utente",
        "nome",
        "stato",
        "created_at",
        "email_verified_at",
        "approved_at",
    ]
    list_filter = [
        ("email_verified_at", admin.EmptyFieldListFilter),
        ("approved_at", admin.EmptyFieldListFilter),
    ]
    search_fields = ["user__email", "user__first_name", "user__last_name", "user__username"]
    actions = ["approva", "rifiuta"]
    fields = [
        "email",
        "nome_utente",
        "nome",
        "birth_date",
        "birth_place",
        "codice_fiscale",
        "stato",
        "created_at",
        "adult_declared_at",
        "email_verified_at",
        "approved_at",
        "approved_by",
    ]
    readonly_fields = fields

    @admin.display(description="email")
    def email(self, obj):
        return obj.user.email

    @admin.display(description="nome e cognome")
    def nome(self, obj):
        return obj.user.get_full_name() or obj.user.first_name

    @admin.display(description="nome utente")
    def nome_utente(self, obj):
        return obj.user.username

    @admin.display(description="codice fiscale")
    def codice_fiscale(self, obj):
        # Solo nella scheda della singola richiesta, mai nell'elenco.
        try:
            return obj.codice_fiscale or "—"
        except cifratura.DatoIllegibile:
            return "illeggibile"

    @admin.display(description="stato")
    def stato(self, obj):
        return obj.stato

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Si usa «Rifiuta», che cancella anche l'utente mai attivato.
        return False

    @admin.action(description="Approva le registrazioni selezionate (accende gli account)")
    def approva(self, request, queryset):
        fatte = sum(registrazione.approva(r, request.user) for r in queryset.select_related("user"))
        saltate = queryset.count() - fatte
        self.message_user(request, f"Approvate: {fatte}.", messages.SUCCESS)
        if saltate:
            self.message_user(
                request,
                f"Saltate: {saltate} (email non ancora confermata o già approvate).",
                messages.WARNING,
            )

    @admin.action(description="Rifiuta le registrazioni selezionate (le cancella)")
    def rifiuta(self, request, queryset):
        fatte = sum(registrazione.rifiuta(r) for r in list(queryset.select_related("user")))
        self.message_user(request, f"Rifiutate e cancellate: {fatte}.", messages.SUCCESS)
