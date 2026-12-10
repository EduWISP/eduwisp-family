# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Amministrazione del controllo familiare (ADR-0024, ADR-0031).

Su un'installazione **mista** (come la demo, dove scuola e famiglia stanno insieme) non si
registra nulla: i dati dei figli, le posizioni, l'uso e gli avvisi non devono comparire
nell'amministrazione, perché lì l'amministratore è la scuola e non deve poterli vedere.

Su un'istanza **solo-famiglia** (senza eduwisp_school) l'amministratore è invece il familiare
che gestisce la propria VM: lì ha senso una console. È comunque pensata per la lettura — i dati
di posizione dei minori restano in sola lettura anche per il superuser — mentre figli, regole
e familiari si possono correggere. La gestione quotidiana resta l'app.
"""

from django.apps import apps as django_apps
from django.contrib import admin

from . import models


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


if not django_apps.is_installed("eduwisp_school"):

    class FamiliareInline(admin.TabularInline):
        model = models.ChildGuardian
        fields = ["user", "role"]
        autocomplete_fields = ["user"]
        extra = 0

    @admin.register(models.Child)
    class ChildAdmin(admin.ModelAdmin):
        list_display = ["name", "birth_date", "created_at"]
        search_fields = ["name"]
        readonly_fields = ["created_at"]
        inlines = [FamiliareInline]

    @admin.register(models.Rules)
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
        admin.site.register(_modello, SolaLettura)
