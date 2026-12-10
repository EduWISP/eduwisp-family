# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Accesso dell'app Genitore per l'istanza solo-famiglia (ADR-0022, ADR-0031).

Quando famiglia gira senza eduwisp_api, serve lei stessa l'accesso dell'app:
le viste comuni (Accedi, AccediCodice, Sicurezza) vengono dal modulo base,
mentre «io» ed «esci» sono qui perché il contesto della famiglia è diverso da
quello della scuola (niente classi né menu scolastico).
"""

from eduwisp_users import due_passaggi
from eduwisp_users.apiauth import BaseApp
from eduwisp_users.auth import is_read_only_account
from eduwisp_users.contesto import appartenenze, contesto_base, nome_ruolo
from eduwisp_users.models import Role
from rest_framework.response import Response


def _menu(ctx):
    """Il menu lo completa l'app lato suo; qui solo la voce famiglia se c'è il ruolo."""
    if ctx.role == Role.GUARDIAN:
        return [{"id": "figli", "titolo": "I miei figli"}]
    return []


class Io(BaseApp):
    """Chi è collegato e con quali ruoli (stessa forma dell'api, ma senza scuola)."""

    def get(self, request):
        ctx = contesto_base(request)
        return Response(
            {
                "utente": {
                    "nome": ctx.viewer.get_full_name() or ctx.viewer.get_username(),
                    "amministratore": ctx.viewer.is_superuser,
                    "sola_lettura": is_read_only_account(ctx.viewer) or ctx.vedi_come,
                    "totp_attivo": due_passaggi.attiva(ctx.viewer),
                },
                "vedi_come": {
                    "persona": ctx.user.get_full_name() or ctx.user.get_username(),
                    "ruolo": nome_ruolo(ctx.membership),
                    "istituto": str(ctx.organization),
                }
                if ctx.vedi_come
                else None,
                "ruoli": [
                    {
                        "id": m.pk,
                        "ruolo": m.role,
                        "nome": nome_ruolo(m),
                        "istituto": str(m.organization),
                    }
                    for m in ([] if ctx.vedi_come else appartenenze(ctx.viewer))
                ],
                "ruolo_attuale": ctx.membership.pk if ctx.membership else None,
                "coordinatore_di": [],
                "menu": _menu(ctx),
            }
        )


class Esci(BaseApp):
    """Chiude la sessione dell'app: revoca il token di questo telefono."""

    sempre_permessa = True  # il logout deve funzionare anche in sola lettura / «vedi come»

    def post(self, request):
        token = request.auth
        token.revoked = True
        campi = ["revoked"]
        if token.view_as_id:
            token.view_as = None
            token.view_as_started_at = None
            campi += ["view_as", "view_as_started_at"]
        token.save(update_fields=campi)
        return Response(status=204)
