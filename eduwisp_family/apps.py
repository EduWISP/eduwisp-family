# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
from django.apps import AppConfig


class EduwispFamilyConfig(AppConfig):
    name = "eduwisp_family"
    verbose_name = "controllo familiare"
    default_auto_field = "django.db.models.BigAutoField"
