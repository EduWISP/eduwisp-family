# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Da includere nel progetto: path("", include("eduwisp_family.urls"))."""

from django.urls import path

from . import pannello, registrazione_web, views

app_name = "eduwisp_family"
P = "api/family/v1/"

urlpatterns = [
    # Registrazione dei genitori dal sito (ADR-0038): spenta se l'istanza non la abilita.
    path("registrati/", registrazione_web.registrati, name="registrati"),
    path(
        "registrati/conferma/<str:token>/",
        registrazione_web.conferma,
        name="registrati_conferma",
    ),
    # Pannello web del genitore con l'interfaccia ad albero (ADR-0044)
    path("genitore/", pannello.pannello, name="pannello"),
    path("genitore/accedi/", pannello.Accedi.as_view(), name="accedi"),
    path("genitore/esci/", pannello.Esci.as_view(), name="esci"),
    path("genitore/figli/<int:pk>/", pannello.figlio, name="pannello_figlio"),
    path("genitore/figli/<int:pk>/pausa/", pannello.pausa, name="pannello_pausa"),
    path("genitore/figli/<int:pk>/regole/salva/", pannello.regole, name="pannello_regole"),
    path("genitore/figli/<int:pk>/siti/salva/", pannello.siti, name="pannello_siti"),
    path("genitore/dispositivi/<uuid:pk>/app/salva/", pannello.app, name="pannello_app"),
    path("genitore/figli/<int:pk>/codice/", pannello.codice, name="pannello_codice"),
    path("genitore/figli/<int:pk>/numeri/", pannello.numero_aggiungi, name="pannello_numero"),
    path(
        "genitore/figli/<int:pk>/numeri/<int:numero>/togli/",
        pannello.numero_togli,
        name="pannello_numero_togli",
    ),
    path("genitore/siti/<int:pk>/", pannello.decidi_sito, name="pannello_decidi_sito"),
    path("genitore/figli/<int:pk>/<slug:scheda>/", pannello.figlio, name="pannello_scheda"),
    path("genitore/richieste/<int:pk>/", pannello.decidi, name="pannello_decidi"),
    # Telefono del figlio
    path(P + "telefono/collega", views.Collega.as_view(), name="collega"),
    path(P + "telefono/regole", views.Regole.as_view(), name="regole"),
    path(P + "telefono/novita", views.Novita.as_view(), name="novita"),
    path(P + "telefono/stato", views.Stato.as_view(), name="stato"),
    path(P + "telefono/tempo-extra", views.TempoExtra.as_view(), name="tempo_extra"),
    path(P + "telefono/rimozione", views.ChiediRimozione.as_view(), name="rimozione"),
    path(P + "telefono/consenso-posizione", views.ConsensoPosizione.as_view(), name="consenso"),
    path(
        P + "telefono/filtro-web/liste/<slug:categoria>",
        views.ListaWeb.as_view(),
        name="lista_web",
    ),
    path(P + "telefono/filtro-web/bloccato", views.SitoBloccato.as_view(), name="sito_bloccato"),
    path(P + "telefono/filtro-web/richiesta", views.ChiediSito.as_view(), name="chiedi_sito"),
    path(P + "telefono/aiuto", views.ChiediAiuto.as_view(), name="chiedi_aiuto"),
    path(P + "figli/<int:pk>/aiuto", views.AiutoFiglio.as_view(), name="aiuto_figlio"),
    path(P + "aiuto/<int:pk>/letto", views.AiutoLetto.as_view(), name="aiuto_letto"),
    path(P + "telefono/filtro-web/da-adulto", views.FiltroDaAdulto.as_view(), name="web_adulto"),
    # Familiari
    path(P + "figli", views.Figli.as_view(), name="figli"),
    path(P + "figli/<int:pk>", views.Figlio.as_view(), name="figlio"),
    path(P + "figli/<int:pk>/codice", views.Codice.as_view(), name="codice"),
    path(P + "figli/<int:pk>/regole", views.RegoleFiglio.as_view(), name="regole_figlio"),
    path(P + "figli/<int:pk>/luoghi", views.Luoghi.as_view(), name="luoghi"),
    path(P + "luoghi/<int:pk>", views.Luogo.as_view(), name="luogo"),
    path(P + "rubrica", views.Rubrica.as_view(), name="rubrica"),
    path(P + "app-figlio", views.AppFiglio.as_view(), name="app_figlio"),
    path(P + "figli/<int:pk>/numeri", views.Numeri.as_view(), name="numeri"),
    path(P + "numeri/<int:pk>", views.Numero.as_view(), name="numero"),
    path(P + "figli/<int:pk>/app-nuova", views.NuovaApp.as_view(), name="app_nuova"),
    path(P + "figli/<int:pk>/pin", views.Pin.as_view(), name="pin"),
    path(P + "figli/<int:pk>/pausa", views.Pausa.as_view(), name="pausa"),
    path(P + "figli/<int:pk>/filtro-web", views.FiltroWeb.as_view(), name="filtro_web"),
    path(P + "filtro-web/richieste/<int:pk>", views.DecidiSito.as_view(), name="decidi_sito"),
    path(
        P + "figli/<int:pk>/tempo-extra",
        views.ConcediTempoExtra.as_view(),
        name="concedi_tempo_extra",
    ),
    path(P + "figli/<int:pk>/invito", views.Invito.as_view(), name="invito"),
    path(P + "figli/<int:pk>/esci", views.Esci.as_view(), name="esci"),
    path(P + "inviti/accetta", views.AccettaInvito.as_view(), name="accetta_invito"),
    path(P + "ruolo", views.Ruolo.as_view(), name="ruolo"),
    path(P + "figli/<int:pk>/avvisi-letti", views.AvvisiLetti.as_view(), name="avvisi_letti"),
    path(P + "tempo-extra/<int:pk>", views.DecidiTempoExtra.as_view(), name="decidi_tempo_extra"),
    path(P + "telefoni/<uuid:pk>/segui", views.SeguiOra.as_view(), name="segui"),
    path(P + "telefoni/<uuid:pk>", views.Telefono.as_view(), name="telefono"),
    path(
        P + "telefoni/<uuid:pk>/rimozione",
        views.ConsentiRimozione.as_view(),
        name="consenti_rimozione",
    ),
]
