# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Controlli periodici: telefoni che non comunicano e pulizia dei dati vecchi (ADR-0024)."""

from django.core.management.base import BaseCommand

from eduwisp_family import services


class Command(BaseCommand):
    help = "Avvisi per i telefoni che non comunicano e cancellazione dei dati scaduti."

    def handle(self, *args, **options):
        silenzi = services.check_silent()
        cancellati = services.purge()
        self.stdout.write(f"Avvisi di silenzio: {silenzi}; dati cancellati: {cancellati}")
