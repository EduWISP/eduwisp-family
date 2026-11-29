# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Admin minimo: la posizione non si mostra qui (la vedono solo i familiari, ADR-0024)."""

from django.contrib import admin

from .models import Child, ChildGuardian, FamilyDevice


class GuardianInline(admin.TabularInline):
    model = ChildGuardian
    extra = 0
    autocomplete_fields = ["user"]


@admin.register(Child)
class ChildAdmin(admin.ModelAdmin):
    list_display = ["name", "birth_date", "created_at"]
    search_fields = ["name"]
    inlines = [GuardianInline]


@admin.register(FamilyDevice)
class FamilyDeviceAdmin(admin.ModelAdmin):
    list_display = ["child", "model", "app_version", "last_seen_at", "released_at"]
    readonly_fields = ["child", "model", "app_version", "paired_at", "last_seen_at", "protections"]
    exclude = ["secret_hash", "silent_alerted_at"]
