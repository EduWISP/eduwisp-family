# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
from django.urls import include, path

urlpatterns = [
    path("", include("eduwisp_api.urls")),
    path("", include("eduwisp_family.urls")),
]
