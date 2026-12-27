# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Scarica le liste (UT1 e quelle di FONTI_TESTO) e prepara i filtri dei figli (ADR-0042)."""

import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from eduwisp_family import filtro_web

FONTE = "https://dsi.ut-capitole.fr/blacklists/download/blacklists.tar.gz"


class Command(BaseCommand):
    help = "Scarica le liste per categoria (UT1 e altre liste aperte) e prepara i filtri web."

    def add_arguments(self, parser):
        parser.add_argument(
            "--archivio", help="blacklists.tar.gz già scaricato, invece di scaricarlo"
        )
        parser.add_argument(
            "--testo",
            action="append",
            default=[],
            metavar="CATEGORIA=FILE",
            help="lista di testo già scaricata per una categoria di FONTI_TESTO",
        )

    def _scarica(self, fonte, destinazione):
        if not fonte.startswith("https://"):
            raise CommandError("La fonte delle liste deve essere https://")
        with urllib.request.urlopen(fonte, timeout=300) as risposta:  # noqa: S310
            shutil.copyfileobj(risposta, destinazione)
        destinazione.flush()

    def handle(self, *args, **options):
        testi = {}
        for voce in options["testo"]:
            categoria, _, percorso = voce.partition("=")
            if categoria not in filtro_web.FONTI_TESTO or not percorso:
                raise CommandError(f"--testo: {voce}")
            testi[categoria] = Path(percorso)
        with tempfile.TemporaryDirectory() as cartella:
            if not options["archivio"]:
                for categoria, (url, _) in filtro_web.FONTI_TESTO.items():
                    if categoria in testi:
                        continue
                    percorso = Path(cartella) / f"{categoria}.txt"
                    try:
                        with open(percorso, "wb") as f:
                            self._scarica(url, f)
                        testi[categoria] = percorso
                    except OSError as e:
                        # Una lista in meno non ferma le altre.
                        print(f"{categoria}: lista non scaricata ({e})", file=sys.stderr)
            if options["archivio"]:
                indice = filtro_web.prepara_liste(Path(options["archivio"]), testi=testi)
            else:
                fonte = getattr(settings, "EDUWISP_FAMILY_WEB_LISTS_URL", FONTE)
                with tempfile.NamedTemporaryFile(suffix=".tar.gz") as f:
                    self._scarica(fonte, f)
                    indice = filtro_web.prepara_liste(Path(f.name), testi=testi)
        if not indice:
            raise CommandError("Nessuna categoria trovata nell'archivio.")
        for categoria, dati in indice.items():
            self.stdout.write(f"{categoria}: {dati['nomi']} nomi, {dati['byte'] // 1024} KiB")
