# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Elenco delle app cifrato: gli elenchi già salvati si cifrano prima di togliere il chiaro."""

import json

from django.db import migrations, models


def cifra(apps, schema_editor):
    from eduwisp_users import cifratura

    for d in apps.get_model("eduwisp_family", "FamilyDevice").objects.all():
        testo = json.dumps(d.installed_apps)
        d.installed_encrypted = cifratura.cifra(testo, f"eduwisp_family.FamilyDevice.app:{d.pk}")
        d.save(update_fields=["installed_encrypted"])
    for r in apps.get_model("eduwisp_family", "Rules").objects.all():
        testo = json.dumps(r.approved_apps)
        r.approved_encrypted = cifratura.cifra(testo, f"eduwisp_family.Rules.app:{r.child_id}")
        r.save(update_fields=["approved_encrypted"])


class Migration(migrations.Migration):
    dependencies = [("eduwisp_family", "0010_luoghi")]

    operations = [
        migrations.AddField(
            "familydevice", "installed_encrypted", models.TextField(blank=True, editable=False)
        ),
        migrations.AddField(
            "rules", "approved_encrypted", models.TextField(blank=True, editable=False)
        ),
        migrations.RunPython(cifra, migrations.RunPython.noop),
        migrations.RemoveField("familydevice", "installed_apps"),
        migrations.RemoveField("rules", "approved_apps"),
    ]
