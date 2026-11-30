# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Nessun dato del controllo familiare nell'amministrazione di Django (ADR-0024).

Figli, familiari, telefoni, posizioni, uso e avvisi li vedono e li gestiscono **solo i
familiari**, dall'app EduWISP Famiglia. La scuola non deve poterli vedere: nemmeno chi
amministra la piattaforma quando, come nella demo, il modulo sta sulla stessa installazione.
"""
