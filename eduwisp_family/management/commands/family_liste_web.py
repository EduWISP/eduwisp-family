# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Scarica le liste UT1 e prepara i filtri per i dispositivi dei figli (ADR-0042)."""

import shutil
import tempfile
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from eduwisp_family import filtro_web

FONTE = "https://dsi.ut-capitole.fr/blacklists/download/blacklists.tar.gz"


class Command(BaseCommand):
    help = "Scarica le liste per categoria (UT1, CC BY-SA 4.0) e prepara i filtri web."

    def add_arguments(self, parser):
        parser.add_argument(
            "--archivio", help="blacklists.tar.gz già scaricato, invece di scaricarlo"
        )

    def handle(self, *args, **options):
        if options["archivio"]:
            indice = filtro_web.prepara_liste(Path(options["archivio"]))
        else:
            fonte = getattr(settings, "EDUWISP_FAMILY_WEB_LISTS_URL", FONTE)
            if not fonte.startswith("https://"):
                raise CommandError("La fonte delle liste deve essere https://")
            with tempfile.NamedTemporaryFile(suffix=".tar.gz") as f:
                with urllib.request.urlopen(fonte, timeout=300) as risposta:  # noqa: S310
                    shutil.copyfileobj(risposta, f)
                f.flush()
                indice = filtro_web.prepara_liste(Path(f.name))
        if not indice:
            raise CommandError("Nessuna categoria trovata nell'archivio.")
        for categoria, dati in indice.items():
            self.stdout.write(f"{categoria}: {dati['nomi']} nomi, {dati['byte'] // 1024} KiB")
