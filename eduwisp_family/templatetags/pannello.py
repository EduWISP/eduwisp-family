# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Filtri del pannello web del genitore."""

from datetime import datetime

from django import template
from django.utils import timezone
from django.utils.formats import date_format

register = template.Library()


@register.filter
def quando(valore):
    """Data e ora ISO (come le dà l'API dell'app Genitore) nel formato locale, ora inclusa."""
    if not valore:
        return ""
    try:
        d = datetime.fromisoformat(str(valore))
    except ValueError:
        return valore
    if timezone.is_aware(d):
        d = timezone.localtime(d)
    return date_format(d, "j M H:i")
