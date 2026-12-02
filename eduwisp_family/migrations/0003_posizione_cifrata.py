# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Posizione cifrata (ADR-0025) e registro di chi ha visto la posizione.

Le posizioni già salvate vengono cifrate prima di togliere le colonne in chiaro.
"""

import json

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def cifra_posizioni(apps, schema_editor):
    from eduwisp_users import cifratura

    LastLocation = apps.get_model("eduwisp_family", "LastLocation")
    for loc in LastLocation.objects.all():
        dati = json.dumps({"lat": loc.latitude, "lon": loc.longitude, "precisione": loc.accuracy_m})
        loc.data_encrypted = cifratura.cifra(dati, f"eduwisp_family.LastLocation:{loc.device_id}")
        loc.save(update_fields=["data_encrypted"])


class Migration(migrations.Migration):
    dependencies = [
        ("eduwisp_family", "0002_inviti_familiari"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="lastlocation",
            name="data_encrypted",
            field=models.TextField(default="", editable=False),
            preserve_default=False,
        ),
        migrations.RunPython(cifra_posizioni, migrations.RunPython.noop),
        migrations.RemoveField(model_name="lastlocation", name="latitude"),
        migrations.RemoveField(model_name="lastlocation", name="longitude"),
        migrations.RemoveField(model_name="lastlocation", name="accuracy_m"),
        migrations.CreateModel(
            name="LocationView",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("viewer_name", models.CharField(max_length=150)),
                ("viewed_at", models.DateTimeField(db_index=True)),
                (
                    "child",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="location_views",
                        to="eduwisp_family.child",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "accesso alla posizione",
                "verbose_name_plural": "accessi alla posizione",
                "ordering": ["-viewed_at"],
            },
        ),
    ]
