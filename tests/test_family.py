# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Family Control (ADR-0024): solo dati fittizi."""

import json
from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from eduwisp_users import due_passaggi, totp
from eduwisp_users.models import AppToken
from rest_framework.test import APIClient

from eduwisp_family import services
from eduwisp_family.models import Alert, AlertKind, Child, FamilyDevice, LastLocation, UsageDay

P = "/api/family/v1/"
pytestmark = pytest.mark.django_db


def familiare(nome, verifica=True):
    user = get_user_model().objects.create_user(nome)
    if verifica:  # il controllo familiare richiede la verifica in due passaggi (ADR-0025)
        segreto, _ = due_passaggi.inizia(user)
        due_passaggi.conferma(user, totp.codice(segreto, totp.passo_attuale()))
    _, credenziale = AppToken.issue(user, "telefono")
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION="Bearer " + credenziale)
    return user, api


def telefono(api_genitore, figlio_id):
    codice = api_genitore.post(f"{P}figli/{figlio_id}/codice").json()["codice"]
    r = APIClient().post(
        P + "telefono/collega", {"codice": codice, "modello": "Telefono di prova"}, format="json"
    )
    assert r.status_code == 201, r.content
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION="Bearer " + r.json()["token"])
    return api, FamilyDevice.objects.get(pk=r.json()["telefono"])


@pytest.fixture
def famiglia():
    madre, api_madre = familiare("madre")
    r = api_madre.post(P + "figli", {"nome": "Luca", "data_nascita": "2013-05-10"}, format="json")
    assert r.status_code == 201
    return {"madre": madre, "api": api_madre, "figlio": r.json()["id"]}


def test_collegamento_con_codice_monouso(famiglia):
    api = famiglia["api"]
    codice = api.post(f"{P}figli/{famiglia['figlio']}/codice").json()["codice"]
    r = APIClient().post(P + "telefono/collega", {"codice": codice.lower()}, format="json")
    assert r.status_code == 201 and r.json()["figlio"] == "Luca"
    # Il codice vale una sola volta
    assert (
        APIClient().post(P + "telefono/collega", {"codice": codice}, format="json").status_code
        == 403
    )
    assert (
        APIClient()
        .post(P + "telefono/collega", {"codice": "SBAGLIATO1"}, format="json")
        .status_code
        == 403
    )


def test_codice_scaduto(famiglia):
    child = services.children_for(famiglia["madre"]).get()
    codice = services.new_pairing_code(
        famiglia["madre"], child, now=timezone.now() - timedelta(hours=1)
    )
    assert (
        APIClient().post(P + "telefono/collega", {"codice": codice}, format="json").status_code
        == 403
    )


def test_regole_posizione_e_uso(famiglia):
    api = famiglia["api"]
    tel, device = telefono(api, famiglia["figlio"])
    r = api.put(
        f"{P}figli/{famiglia['figlio']}/regole",
        {
            "limite_giornaliero": 120,
            "notte_dalle": "22:00",
            "notte_fino": "07:00",
            "app_bloccate": ["com.example.gioco"],
            "limiti_app": {"com.example.video": 30},
        },
        format="json",
    )
    assert r.status_code == 200, r.content
    regole = tel.get(P + "telefono/regole").json()
    assert regole["limite_giornaliero"] == 120 and regole["notte_dalle"] == "22:00"
    assert regole["app_bloccate"] == ["com.example.gioco"] and regole["posizione"] is True
    assert regole["rimozione_consentita"] is False and regole["familiari"] == ["madre"]

    stato = {
        "posizione": {"lat": 40.66, "lon": 16.6, "precisione": 20},
        "uso": [{"pacchetto": "com.example.video", "nome": "Video", "secondi": 1200}],
        "protezioni": {"admin": True, "accessibility": True, "location": True},
    }
    assert tel.post(P + "telefono/stato", stato, format="json").status_code == 200
    # Nuova posizione: si sovrascrive, nessuno storico
    stato["posizione"] = {"lat": 40.67, "lon": 16.61}
    stato["uso"][0]["secondi"] = 1500
    tel.post(P + "telefono/stato", stato, format="json")
    assert LastLocation.objects.count() == 1 and UsageDay.objects.get().seconds == 1500

    figlio = api.get(f"{P}figli/{famiglia['figlio']}").json()
    pos = figlio["telefoni"][0]["posizione"]
    assert (pos["lat"], pos["lon"]) == (40.67, 16.61)
    assert figlio["telefoni"][0]["protetto"] is True
    oggi = timezone.localdate().isoformat()
    assert figlio["uso"][oggi]["totale"] == 1500
    assert device.pk  # telefono collegato


def test_isolamento_tra_famiglie(famiglia):
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    _, api_altro = familiare("altro")
    f = famiglia["figlio"]
    assert api_altro.get(P + "figli").json()["figli"] == []
    assert api_altro.get(f"{P}figli/{f}").status_code == 404
    assert api_altro.post(f"{P}figli/{f}/codice").status_code == 404
    assert (
        api_altro.put(f"{P}figli/{f}/regole", {"limite_giornaliero": 1}, format="json").status_code
        == 404
    )
    assert api_altro.post(f"{P}figli/{f}/pausa", {"minuti": 10}, format="json").status_code == 404
    assert api_altro.post(f"{P}telefoni/{device.pk}/rimozione").status_code == 404
    # Senza credenziali nulla
    assert APIClient().get(P + "figli").status_code == 401
    assert APIClient().get(P + "telefono/regole").status_code in (401, 403)


def test_avviso_account_amministratore_sul_pc(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    pc, d = telefono(api, figlio)
    stato = P + "telefono/stato"
    pc.post(stato, {"protezioni": {"service": True, "agent": True}}, format="json")
    assert not Alert.objects.filter(device=d, kind=AlertKind.PROTEZIONE).exists()
    pc.post(stato, {"protezioni": {"service": True, "standard_account": False}}, format="json")
    avviso = Alert.objects.get(device=d, kind=AlertKind.PROTEZIONE)
    assert avviso.detail == "standard_account"
    # Un solo avviso finché resta amministratore.
    pc.post(stato, {"protezioni": {"service": True, "standard_account": False}}, format="json")
    assert Alert.objects.filter(device=d, kind=AlertKind.PROTEZIONE).count() == 1
    d.refresh_from_db()
    assert d.protections["standard_account"] is False


def test_avvisi_protezioni_e_silenzio(famiglia):
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    tel.post(
        P + "telefono/stato", {"protezioni": {"admin": True, "accessibility": True}}, format="json"
    )
    assert not Alert.objects.exists()
    tel.post(
        P + "telefono/stato", {"protezioni": {"admin": True, "accessibility": False}}, format="json"
    )
    tel.post(
        P + "telefono/stato", {"protezioni": {"admin": True, "accessibility": False}}, format="json"
    )
    assert list(Alert.objects.values_list("kind", "detail")) == [
        (AlertKind.PROTEZIONE, "accessibility")
    ]
    # Il telefono smette di comunicare
    assert services.check_silent(now=timezone.now() + timedelta(hours=1)) == 1
    assert services.check_silent(now=timezone.now() + timedelta(hours=2)) == 0  # un solo avviso
    figlio = famiglia["api"].get(f"{P}figli/{famiglia['figlio']}").json()
    assert figlio["avvisi_da_leggere"] == 2
    assert figlio["telefoni"][0]["non_risponde"] is False
    # Spento da ore: le protezioni dell'ultimo contatto non sono «spente».
    FamilyDevice.objects.filter(pk=device.pk).update(
        last_seen_at=timezone.now() - timedelta(hours=2)
    )
    figlio = famiglia["api"].get(f"{P}figli/{famiglia['figlio']}").json()
    assert figlio["telefoni"][0]["non_risponde"] is True
    assert famiglia["api"].post(f"{P}figli/{famiglia['figlio']}/avvisi-letti").json()["letti"] == 2


def test_rimozione_solo_con_il_familiare(famiglia):
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    r = tel.post(P + "telefono/rimozione").json()
    assert r["rimozione_consentita"] is False
    assert Alert.objects.filter(kind=AlertKind.RIMOZIONE).count() == 1
    figlio = famiglia["api"].get(f"{P}figli/{famiglia['figlio']}").json()
    assert figlio["telefoni"][0]["rimozione_chiesta"] is True
    assert famiglia["api"].post(f"{P}telefoni/{device.pk}/rimozione").status_code == 200
    assert tel.get(P + "telefono/regole").json()["rimozione_consentita"] is True


def test_togliere_un_telefono(famiglia):
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    tel.post(P + "telefono/stato", {"posizione": {"lat": 1, "lon": 2}}, format="json")
    _, api_altro = familiare("altro")
    assert api_altro.delete(f"{P}telefoni/{device.pk}").status_code == 404
    assert famiglia["api"].delete(f"{P}telefoni/{device.pk}").status_code == 204
    assert not FamilyDevice.objects.exists() and not LastLocation.objects.exists()
    # La credenziale del telefono non vale più
    assert tel.get(P + "telefono/regole").status_code in (401, 403)


def test_secondo_genitore_con_invito(famiglia):
    api = famiglia["api"]
    f = famiglia["figlio"]
    tel, _ = telefono(api, f)
    r = api.post(f"{P}figli/{f}/invito")
    assert r.status_code == 201 and r.json()["valido_ore"] == 24
    codice = r.json()["codice"]
    padre, api_padre = familiare("padre")
    # Prima dell'invito il padre non vede niente
    assert api_padre.get(f"{P}figli/{f}").status_code == 404
    r = api_padre.post(P + "inviti/accetta", {"codice": codice.lower()}, format="json")
    assert r.status_code == 201 and r.json()["nome"] == "Luca"
    # Ora vede e decide come la madre; il figlio vede il nuovo nome
    assert api_padre.get(f"{P}figli/{f}").status_code == 200
    assert api_padre.post(f"{P}figli/{f}/pausa", {"minuti": 10}, format="json").status_code == 200
    assert tel.get(P + "telefono/regole").json()["familiari"] == ["madre", "padre"]
    # La madre riceve l'avviso
    avvisi = api.get(f"{P}figli/{f}").json()["avvisi"]
    assert [(a["tipo"], a["dettaglio"]) for a in avvisi] == [("guardian", "padre")]
    # Il codice vale una sola volta
    _, api_altro = familiare("altro")
    assert (
        api_altro.post(P + "inviti/accetta", {"codice": codice}, format="json").status_code == 403
    )
    assert api_altro.get(f"{P}figli/{f}").status_code == 404


def test_invito_scaduto_o_gia_familiare(famiglia):
    child = services.children_for(famiglia["madre"]).get()
    vecchio = services.new_invite(famiglia["madre"], child, now=timezone.now() - timedelta(days=2))
    _, api_padre = familiare("padre")
    assert (
        api_padre.post(P + "inviti/accetta", {"codice": vecchio}, format="json").status_code == 403
    )
    nuovo = famiglia["api"].post(f"{P}figli/{famiglia['figlio']}/invito").json()["codice"]
    r = famiglia["api"].post(P + "inviti/accetta", {"codice": nuovo}, format="json")
    assert r.status_code == 400  # la madre segue già Luca


def test_uscire_senza_escludere_gli_altri(famiglia):
    api = famiglia["api"]
    f = famiglia["figlio"]
    codice = api.post(f"{P}figli/{f}/invito").json()["codice"]
    _, api_padre = familiare("padre")
    api_padre.post(P + "inviti/accetta", {"codice": codice}, format="json")
    # La madre esce: il padre continua, i dati restano
    assert api.post(f"{P}figli/{f}/esci").json() == {"figlio_cancellato": False}
    assert api.get(f"{P}figli/{f}").status_code == 404
    assert api_padre.get(f"{P}figli/{f}").status_code == 200
    # Esce anche l'ultimo: figlio e dati cancellati
    assert api_padre.post(f"{P}figli/{f}/esci").json() == {"figlio_cancellato": True}
    assert not Child.objects.exists()


def test_tempo_extra_e_pausa(famiglia):
    api = famiglia["api"]
    tel, _ = telefono(api, famiglia["figlio"])
    assert (
        tel.post(
            P + "telefono/tempo-extra", {"minuti": 30, "nota": "compiti"}, format="json"
        ).status_code
        == 201
    )
    assert tel.post(P + "telefono/tempo-extra", {"minuti": 10}, format="json").status_code == 400
    richiesta = api.get(f"{P}figli/{famiglia['figlio']}").json()["richieste"][0]
    assert (
        api.post(f"{P}tempo-extra/{richiesta['id']}", {"approva": True}, format="json").json()[
            "stato"
        ]
        == "approved"
    )
    assert tel.get(P + "telefono/regole").json()["tempo_extra_oggi"] == 30
    r = api.post(f"{P}figli/{famiglia['figlio']}/pausa", {"minuti": 15}, format="json").json()
    assert r["pausa_fino"] is not None
    assert tel.get(P + "telefono/regole").json()["pausa_fino"] is not None
    api.post(f"{P}figli/{famiglia['figlio']}/pausa", {"minuti": 0}, format="json")
    assert tel.get(P + "telefono/regole").json()["pausa_fino"] is None


def test_maggiorenne_posizione_solo_con_consenso(famiglia):
    api = famiglia["api"]
    figlio = api.post(
        P + "figli", {"nome": "Sara", "data_nascita": "2006-01-01"}, format="json"
    ).json()
    tel, device = telefono(api, figlio["id"])
    regole = tel.get(P + "telefono/regole").json()
    assert regole["maggiorenne"] and regole["posizione"] is False and regole["rimozione_consentita"]
    tel.post(P + "telefono/stato", {"posizione": {"lat": 1, "lon": 2}}, format="json")
    assert not LastLocation.objects.exists()
    tel.post(P + "telefono/consenso-posizione", {"consenso": True}, format="json")
    tel.post(P + "telefono/stato", {"posizione": {"lat": 1, "lon": 2}}, format="json")
    assert api.get(f"{P}figli/{figlio['id']}").json()["telefoni"][0]["posizione"]["lat"] == 1
    tel.post(P + "telefono/consenso-posizione", {"consenso": False}, format="json")
    assert not LastLocation.objects.exists()  # revocato: la posizione si cancella
    # Nessun avviso di protezione per i maggiorenni
    tel.post(P + "telefono/stato", {"protezioni": {"admin": False}}, format="json")
    assert not Alert.objects.filter(device=device, kind=AlertKind.PROTEZIONE).exists()
    # Il minorenne non può dare il «consenso» al posto del genitore
    tel_luca, _ = telefono(api, famiglia["figlio"])
    assert (
        tel_luca.post(
            P + "telefono/consenso-posizione", {"consenso": False}, format="json"
        ).status_code
        == 403
    )


def test_verifica_obbligatoria(db):
    _, api = familiare("senza-verifica", verifica=False)
    r = api.get(P + "figli")
    assert r.status_code == 403 and r.json()["codice"] == "totp_richiesto"


def test_posizione_cifrata_e_accessi_registrati(famiglia):
    from django.db import connection

    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    tel.post(P + "telefono/stato", {"posizione": {"lat": 40.6664, "lon": 16.6043}}, format="json")
    with connection.cursor() as c:
        c.execute("SELECT * FROM eduwisp_family_lastlocation")
        riga = " ".join(str(x) for x in c.fetchone())
    assert "40.6664" not in riga and "16.6043" not in riga  # nel database solo il cifrato
    figlio = famiglia["api"].get(f"{P}figli/{famiglia['figlio']}").json()
    assert figlio["telefoni"][0]["posizione"]["lat"] == 40.6664
    famiglia["api"].get(f"{P}figli/{famiglia['figlio']}")  # entro 10 minuti: una riga sola
    accessi = famiglia["api"].get(f"{P}figli/{famiglia['figlio']}").json()["accessi_posizione"]
    assert [a["chi"] for a in accessi] == ["madre"]


def test_sola_lettura_per_la_demo(famiglia):
    demo, api_demo = familiare("demo", verifica=False)
    demo.groups.add(Group.objects.create(name="sola-lettura"))
    assert api_demo.post(P + "figli", {"nome": "X"}, format="json").status_code == 403
    assert api_demo.post(P + "inviti/accetta", {"codice": "X"}, format="json").status_code == 403


def test_dati_famiglia_separati_dalla_scuola():
    """La scuola non vede i dati dei minori: stanno sul sito famiglia, non su quello scuola
    (ADR-0024). L'accesso al sito famiglia è poi governato dal ruolo di chi entra."""
    from django.contrib import admin
    from eduwisp_users.admin_sites import family_admin, school_admin

    fam = [m for m in family_admin._registry if m._meta.app_label == "eduwisp_family"]
    assert fam, "i modelli famiglia devono stare sul sito famiglia"
    assert not [m for m in school_admin._registry if m._meta.app_label == "eduwisp_family"]
    # Nemmeno sul sito di default, che non montiamo.
    assert not [m for m in admin.site._registry if m._meta.app_label == "eduwisp_family"]


def test_pulizia_uso_vecchio(famiglia):
    tel, device = telefono(famiglia["api"], famiglia["figlio"])
    UsageDay.objects.create(device=device, day=date(2020, 1, 1), package="x", seconds=10)
    assert services.purge() >= 1
    assert not UsageDay.objects.filter(day=date(2020, 1, 1)).exists()


def _usa(tel, **secondi):
    uso = [{"pacchetto": f"com.example.{k}", "nome": k, "secondi": v} for k, v in secondi.items()]
    return tel.post(P + "telefono/stato", {"uso": uso}, format="json").json()


def test_tempo_totale_tra_dispositivi(famiglia):
    uno, d1 = telefono(famiglia["api"], famiglia["figlio"])
    due, _ = telefono(famiglia["api"], famiglia["figlio"])
    _usa(uno, video=600)
    regole = _usa(due, video=300, gioco=60)
    assert regole["uso_altri"] == {"com.example.video": 600}
    altri = uno.get(P + "telefono/regole").json()["uso_altri"]
    assert altri == {"com.example.video": 300, "com.example.gioco": 60}
    url = f"{P}telefoni/{d1.pk}"
    r = famiglia["api"].put(url, {"limite_giornaliero": 45}, format="json")
    assert r.status_code == 200 and r.json()["limite_giornaliero"] == 45
    assert uno.get(P + "telefono/regole").json()["limite_dispositivo"] == 45
    assert due.get(P + "telefono/regole").json()["limite_dispositivo"] is None
    assert famiglia["api"].put(url, {"limite_giornaliero": -1}, format="json").status_code == 400
    _, estraneo = familiare("estraneo")
    assert estraneo.put(url, {"posizione": True}, format="json").status_code == 404


def test_tempo_extra_per_singola_app(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)
    _usa(tel, video=1800)
    url = f"{P}figli/{figlio}/tempo-extra"
    video = {"pacchetto": "com.example.video", "nome": "Video"}
    assert api.post(url, video | {"minuti": 15}, format="json").status_code == 201
    # Il secondo extra si aggiunge in coda al primo, senza sovrapporsi.
    assert api.post(url, video | {"minuti": 10}, format="json").status_code == 201
    regole = tel.get(P + "telefono/regole").json()
    assert regole["tempo_extra_oggi"] == 0
    assert regole["tempo_extra_app"] == {
        "com.example.video": [{"da": 1800, "minuti": 15}, {"da": 2700, "minuti": 10}]
    }
    assert api.get(f"{P}figli/{figlio}").json()["tempo_extra_app"] == {"com.example.video": 25}
    for minuti in (0, 241, "15", True, None):
        assert api.post(url, video | {"minuti": minuti}, format="json").status_code == 400
    _, estraneo = familiare("estraneo")
    assert estraneo.post(url, video | {"minuti": 15}, format="json").status_code == 404
    # Un'app bloccata si può aprire a tempo: il limite lo applica il telefono.
    api.put(f"{P}figli/{figlio}/regole", {"app_bloccate": ["com.example.video"]}, format="json")
    assert api.post(url, video | {"minuti": 15}, format="json").status_code == 201


def test_figlio_chiede_tempo_per_una_app(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)
    _usa(tel, gioco=600)
    dati = {"minuti": 30, "pacchetto": "com.example.gioco", "nome": "Gioco"}
    r = tel.post(P + "telefono/tempo-extra", dati, format="json")
    assert r.status_code == 201
    assert tel.post(P + "telefono/tempo-extra", dati, format="json").status_code == 400
    assert tel.post(P + "telefono/tempo-extra", {"minuti": 15}, format="json").status_code == 201
    scheda = api.get(f"{P}figli/{figlio}").json()
    assert {x["nome"] for x in scheda["richieste"]} == {"Gioco", ""}
    decisione = f"{P}tempo-extra/{r.json()['richiesta']}"
    assert api.post(decisione, {"approva": True}, format="json").status_code == 200
    assert api.post(decisione, {"approva": True}, format="json").status_code == 400
    extra = tel.get(P + "telefono/regole").json()["tempo_extra_app"]
    assert extra == {"com.example.gioco": [{"da": 600, "minuti": 30}]}


def test_posizione_per_dispositivo(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    codice = api.post(f"{P}figli/{figlio}/codice").json()["codice"]
    r = APIClient().post(
        P + "telefono/collega", {"codice": codice, "tipo": "tablet"}, format="json"
    )
    tablet = APIClient()
    tablet.credentials(HTTP_AUTHORIZATION="Bearer " + r.json()["token"])
    stato = {"posizione": {"lat": 40.66, "lon": 16.6}, "protezioni": {"location": False}}
    # Sul tablet parte spenta: niente posizione salvata e nessun falso avviso.
    assert tablet.post(P + "telefono/stato", stato, format="json").json()["posizione"] is False
    assert not LastLocation.objects.exists() and not Alert.objects.exists()
    url = f"{P}telefoni/{r.json()['telefono']}"
    assert api.put(url, {"posizione": True}, format="json").json()["posizione_attiva"] is True
    stato["protezioni"]["location"] = True
    assert tablet.post(P + "telefono/stato", stato, format="json").json()["posizione"] is True
    assert LastLocation.objects.count() == 1
    # Spenta di nuovo: l'ultima posizione si cancella subito.
    api.put(url, {"posizione": False}, format="json")
    assert not LastLocation.objects.exists()


def test_computer_windows(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    codice = api.post(f"{P}figli/{figlio}/codice").json()["codice"]
    r = APIClient().post(
        P + "telefono/collega",
        {"codice": codice, "tipo": "computer", "modello": "PC"},
        format="json",
    )
    pc = APIClient()
    pc.credentials(HTTP_AUTHORIZATION="Bearer " + r.json()["token"])
    stato = {
        "protezioni": {"service": True, "agent": True},
        "uso": [{"pacchetto": "win:chrome.exe", "nome": "Chrome", "secondi": 60}],
    }
    # La posizione parte spenta, come sul tablet.
    assert pc.post(P + "telefono/stato", stato, format="json").json()["posizione"] is False
    scheda = api.get(f"{P}figli/{figlio}").json()
    dispositivo = next(d for d in scheda["telefoni"] if d["id"] == r.json()["telefono"])
    assert dispositivo["tipo"] == "computer" and dispositivo["protetto"] is True
    # Servizio fermato: avviso ai familiari.
    stato["protezioni"]["service"] = False
    pc.post(P + "telefono/stato", stato, format="json")
    assert Alert.objects.filter(kind=AlertKind.PROTEZIONE, detail="service").count() == 1


def test_aggiornamento_automatico(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, d = telefono(api, figlio)
    # Il dispositivo segnala un aggiornamento gia scaricato e verificato.
    tel.post(
        P + "telefono/stato",
        {"versione": "0.1.0", "aggiornamento": {"disponibile": "0.2.0"}},
        format="json",
    )
    scheda = next(
        x for x in api.get(f"{P}figli/{figlio}").json()["telefoni"] if x["id"] == str(d.pk)
    )
    assert (
        scheda["aggiornamento_disponibile"] == "0.2.0" and scheda["aggiornamento_autorizzato"] == ""
    )
    assert Alert.objects.filter(device=d, kind=AlertKind.AGGIORNAMENTO, detail="0.2.0").count() == 1
    # Finche il genitore non autorizza, il dispositivo non riceve il via libera.
    assert tel.get(P + "telefono/regole").json().get("aggiornamento_autorizzato", "") == ""
    # Il genitore autorizza.
    api.put(f"{P}telefoni/{d.pk}", {"autorizza_aggiornamento": True}, format="json")
    assert (
        tel.post(P + "telefono/stato", {"versione": "0.1.0"}, format="json").json()[
            "aggiornamento_autorizzato"
        ]
        == "0.2.0"
    )
    # Una versione non piu recente di quella installata viene ignorata.
    d.refresh_from_db()
    d.app_version = "0.2.0"
    d.update_available = ""
    d.save()
    tel.post(
        P + "telefono/stato",
        {"versione": "0.2.0", "aggiornamento": {"disponibile": "0.1.5"}},
        format="json",
    )
    d.refresh_from_db()
    assert d.update_available == ""


def test_aggiornamento_sicurezza_automatico(famiglia):
    from eduwisp_family.models import Child

    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, d = telefono(api, figlio)
    c = Child.objects.get(pk=figlio)
    c.rules.auto_security_updates = True
    c.rules.save()
    # Un aggiornamento di sicurezza firmato si autorizza da solo, senza aspettare il genitore.
    out = tel.post(
        P + "telefono/stato",
        {"versione": "0.1.0", "aggiornamento": {"disponibile": "0.1.1", "sicurezza": True}},
        format="json",
    )
    assert out.json()["aggiornamento_autorizzato"] == "0.1.1"
    assert not Alert.objects.filter(device=d, kind=AlertKind.AGGIORNAMENTO).exists()


def test_app_installate(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    uno, d1 = telefono(api, figlio)
    due, _ = telefono(api, figlio)
    stato = P + "telefono/stato"
    uno.post(
        stato,
        {"app": [{"pacchetto": "com.b", "nome": "Video"}, {"pacchetto": "com.a", "nome": "Gioco"}]},
        format="json",
    )
    due.post(stato, {"app": [{"pacchetto": "com.b", "nome": "Video"}]}, format="json")
    app = api.get(f"{P}figli/{figlio}").json()["app_installate"]
    assert [(a["nome"], len(a["dispositivi"])) for a in app] == [("Gioco", 1), ("Video", 2)]
    # Senza il campo l'elenco resta; con il campo si sovrascrive, nessuno storico.
    uno.post(stato, {}, format="json")
    uno.post(stato, {"app": [{"pacchetto": "com.b", "nome": ""}]}, format="json")
    d1.refresh_from_db()
    assert d1.installed_apps == {"com.b": "com.b"}
    assert "com.b" not in d1.installed_encrypted
    assert d1.approved_encrypted and "com.b" not in d1.approved_encrypted
    for errata in ("x", ["x"], [{"nome": "x"}], {"a": 1}):
        assert uno.post(stato, {"app": errata}, format="json").status_code == 400


def test_regole_app_per_dispositivo(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, d_tel = telefono(api, figlio)
    pc, d_pc = telefono(api, figlio)
    stato = P + "telefono/stato"
    tel.post(stato, {"app": [{"pacchetto": "com.video", "nome": "Video"}]}, format="json")
    pc.post(stato, {"app": [{"pacchetto": "gioco.exe", "nome": "Gioco"}]}, format="json")
    # Regole cambiate su un solo dispositivo: l'altro non cambia.
    url = f"{P}telefoni/{d_pc.pk}"
    r = api.put(url, {"app_bloccate": ["gioco.exe"], "limiti_app": {"x.exe": 20}}, format="json")
    assert r.status_code == 200
    assert r.json()["regole"]["app_bloccate"] == ["gioco.exe"]
    assert [a["nome"] for a in r.json()["app_installate"]] == ["Gioco"]
    assert pc.get(P + "telefono/regole").json()["app_bloccate"] == ["gioco.exe"]
    assert tel.get(P + "telefono/regole").json()["app_bloccate"] == []
    assert tel.get(P + "telefono/regole").json()["limiti_app"] == {}
    assert api.put(url, {"solo_scelte": "si"}, format="json").status_code == 400
    scheda = api.get(f"{P}figli/{figlio}").json()
    per_id = {t["id"]: t for t in scheda["telefoni"]}
    assert [a["pacchetto"] for a in per_id[str(d_tel.pk)]["app_installate"]] == ["com.video"]
    assert per_id[str(d_pc.pk)]["regole"]["limiti_app"] == {"x.exe": 20}
    # App nuova decisa solo per il PC.
    pc.post(
        stato,
        {
            "app": [
                {"pacchetto": "gioco.exe", "nome": "Gioco"},
                {"pacchetto": "chat.exe", "nome": "Chat"},
            ]
        },
        format="json",
    )
    tel.post(
        stato,
        {
            "app": [
                {"pacchetto": "com.video", "nome": "Video"},
                {"pacchetto": "chat.exe", "nome": "Chat"},
            ]
        },
        format="json",
    )
    da = api.get(f"{P}figli/{figlio}").json()["app_da_approvare"]
    assert sorted(a["dispositivo"] for a in da) == sorted([str(d_pc.pk), str(d_tel.pk)])
    nuova = f"{P}figli/{figlio}/app-nuova"
    r = api.post(
        nuova, {"pacchetto": "chat.exe", "minuti": 0, "dispositivo": str(d_pc.pk)}, format="json"
    )
    assert r.json()["app_bloccate"] == ["chat.exe", "gioco.exe"]
    assert "chat.exe" not in tel.get(P + "telefono/regole").json()["app_bloccate"]
    da = api.get(f"{P}figli/{figlio}").json()["app_da_approvare"]
    assert [a["dispositivo"] for a in da] == [str(d_tel.pk)]
    # Il dispositivo di un altro figlio non si usa.
    _, api_altro = familiare("altro")
    altro = api_altro.post(P + "figli", {"nome": "Altro"}, format="json").json()["id"]
    _, d_altro = telefono(api_altro, altro)
    assert (
        api.post(
            nuova, {"pacchetto": "x", "minuti": 0, "dispositivo": str(d_altro.pk)}, format="json"
        ).status_code
        == 404
    )
    assert (
        api.put(f"{P}telefoni/{d_altro.pk}", {"app_bloccate": []}, format="json").status_code == 404
    )
    # Regole del figlio = «applica a tutti» e modello per i dispositivi nuovi.
    api.put(f"{P}figli/{figlio}/regole", {"sempre_consentite": ["com.mappe"]}, format="json")
    assert tel.get(P + "telefono/regole").json()["sempre_consentite"] == ["com.mappe"]
    assert pc.get(P + "telefono/regole").json()["sempre_consentite"] == ["com.mappe"]
    nuovo, _ = telefono(api, figlio)
    regole = nuovo.get(P + "telefono/regole").json()
    assert regole["sempre_consentite"] == ["com.mappe"] and regole["app_bloccate"] == []


def test_tempo_e_notte_per_dispositivo(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, d_tel = telefono(api, figlio)
    pc, d_pc = telefono(api, figlio)
    url = f"{P}telefoni/{d_pc.pk}"
    r = api.put(
        url,
        {"notte_dalle": "21:00", "notte_fino": "07:00", "limite_giornaliero": 60},
        format="json",
    )
    regole = r.json()["regole"]
    assert (regole["notte_dalle"], regole["notte_fino"], regole["limite_giornaliero"]) == (
        "21:00",
        "07:00",
        60,
    )
    assert pc.get(P + "telefono/regole").json()["notte_dalle"] == "21:00"
    assert pc.get(P + "telefono/regole").json()["limite_dispositivo"] == 60
    assert tel.get(P + "telefono/regole").json()["notte_dalle"] is None
    assert api.put(url, {"notte_dalle": None}, format="json").status_code == 400
    assert api.put(url, {"notte_dalle": "25:00"}, format="json").status_code == 400
    # «Tutti»: la notte del figlio va su ogni dispositivo e sui nuovi.
    api.put(
        f"{P}figli/{figlio}/regole", {"notte_dalle": "22:30", "notte_fino": "06:30"}, format="json"
    )
    for t in (tel, pc, telefono(api, figlio)[0]):
        assert t.get(P + "telefono/regole").json()["notte_fino"] == "06:30"
    # Il tempo totale del figlio resta comune e non tocca i limiti dei dispositivi.
    api.put(f"{P}figli/{figlio}/regole", {"limite_giornaliero": 120}, format="json")
    regole = pc.get(P + "telefono/regole").json()
    assert regole["limite_giornaliero"] == 120 and regole["limite_dispositivo"] == 60


def test_aggiornamento_installato_non_resta_autorizzato(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, d = telefono(api, figlio)
    tel.post(
        P + "telefono/stato",
        {"versione": "0.1.0", "aggiornamento": {"disponibile": "0.2.0"}},
        format="json",
    )
    api.put(f"{P}telefoni/{d.pk}", {"autorizza_aggiornamento": True}, format="json")
    # Il dispositivo si aggiorna e si fa sentire con la versione nuova.
    tel.post(P + "telefono/stato", {"versione": "0.2.0"}, format="json")
    d.refresh_from_db()
    assert (d.update_available, d.update_authorized) == ("", "")
    scheda = next(
        x for x in api.get(f"{P}figli/{figlio}").json()["telefoni"] if x["id"] == str(d.pk)
    )
    assert scheda["aggiornamento_disponibile"] == "" and scheda["aggiornamento_autorizzato"] == ""


def test_spegnimento_del_pc(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    codice = api.post(f"{P}figli/{figlio}/codice").json()["codice"]
    r = APIClient().post(
        P + "telefono/collega",
        {"codice": codice, "modello": "PC", "tipo": "computer"},
        format="json",
    )
    pc = APIClient()
    pc.credentials(HTTP_AUTHORIZATION="Bearer " + r.json()["token"])
    d = FamilyDevice.objects.get(pk=r.json()["telefono"])
    tel, d_tel = telefono(api, figlio)
    url = f"{P}telefoni/{d.pk}"
    assert pc.get(P + "telefono/regole").json()["spegni_alle"] is None
    for errato in (0, 31, "5", 2.5):
        assert api.put(url, {"spegni": errato}, format="json").status_code == 400
    # Un telefono non si spegne da qui.
    assert api.put(f"{P}telefoni/{d_tel.pk}", {"spegni": 5}, format="json").status_code == 400
    r = api.put(url, {"spegni": 5}, format="json")
    assert r.status_code == 200 and r.json()["spegni_alle"]
    alle = pc.get(P + "telefono/regole").json()["spegni_alle"]
    assert 4 * 60 < (timezone.datetime.fromisoformat(alle) - timezone.now()).total_seconds() <= 300
    # Annullabile.
    api.put(url, {"spegni": None}, format="json")
    assert pc.get(P + "telefono/regole").json()["spegni_alle"] is None
    # Fatto: quando il PC si riaccende e si fa sentire, la richiesta sparisce.
    api.put(url, {"spegni": 1}, format="json")
    d.refresh_from_db()
    services.report(d, {}, now=d.shutdown_at + timedelta(minutes=5))
    d.refresh_from_db()
    assert d.shutdown_at is None
    # Il PC resta spento: dopo 10 minuti la richiesta non si mostra più al genitore.
    api.put(url, {"spegni": 1}, format="json")
    d.refresh_from_db()
    assert services.spegnimento_in_attesa(d, now=d.shutdown_at + timedelta(minutes=5))
    assert services.spegnimento_in_attesa(d, now=d.shutdown_at + timedelta(minutes=11)) is None


def test_migrazione_regole_app_sui_dispositivi(famiglia):
    import importlib

    from django.apps import apps as registro

    from eduwisp_family.models import Rules, leggi_json, scrivi_json

    migrazione = importlib.import_module(
        "eduwisp_family.migrations.0015_regole_app_per_dispositivo"
    )
    api, figlio = famiglia["api"], famiglia["figlio"]
    _, d = telefono(api, figlio)
    Rules.objects.filter(child_id=figlio).update(blocked_apps=["com.gioco"], approve_new=False)

    class RulesVecchie:  # come prima della 0015, con l'elenco approvato nelle regole
        objects = type("M", (), {"all": staticmethod(lambda: [r])})

    r = Rules.objects.get(child_id=figlio)
    r.approved_encrypted = scrivi_json(["com.libro"], f"eduwisp_family.Rules.app:{figlio}")

    class Registro:
        def get_model(self, app, nome):
            return RulesVecchie if nome == "Rules" else registro.get_model(app, nome)

    migrazione.copia_sui_dispositivi(Registro(), None)
    d.refresh_from_db()
    assert d.blocked_apps == ["com.gioco"] and d.approve_new is False
    assert d.approved_apps == ["com.libro"]
    assert leggi_json(
        d.approved_encrypted, f"eduwisp_family.FamilyDevice.approvate:{d.pk}", []
    ) == ["com.libro"]


def test_pin_dal_familiare(famiglia):
    from eduwisp_family.models import Rules

    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)
    url = f"{P}figli/{figlio}/pin"
    impronta = "v2:600000:" + "A" * 22 + "==:" + "B" * 43 + "="
    assert api.get(f"{P}figli/{figlio}").json()["pin_impostato"] is False
    assert tel.get(P + "telefono/regole").json()["pin"] is None
    for errata in (None, 482915, "482915", impronta.replace("600000", "100000"), impronta + "\n"):
        assert api.put(url, {"impronta": errata}, format="json").status_code == 400
    assert api.put(url, {"impronta": impronta}, format="json").status_code == 204
    assert tel.get(P + "telefono/regole").json()["pin"] == impronta
    # Cifrato nel database e mai rimandato ai familiari.
    assert impronta not in Rules.objects.get(child_id=figlio).pin_encrypted
    scheda = api.get(f"{P}figli/{figlio}")
    assert scheda.json()["pin_impostato"] is True and impronta not in scheda.content.decode()
    _, estraneo = familiare("estraneo")
    assert estraneo.put(url, {"impronta": impronta}, format="json").status_code == 404


def test_posizione_in_tempo_reale(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, device = telefono(api, figlio)
    url = f"{P}telefoni/{device.pk}/segui"
    assert tel.get(P + "telefono/novita").json()["dal_vivo"] == 0
    assert 290 <= api.post(url).json()["dal_vivo"] <= 300
    assert tel.get(P + "telefono/novita").json()["dal_vivo"] > 0
    assert tel.get(P + "telefono/regole").json()["dal_vivo"] > 0
    device.refresh_from_db()
    assert services.live_seconds(device, timezone.now() + timedelta(minutes=6)) == 0
    # Spegnendo la posizione finisce subito e non si può chiedere.
    api.put(f"{P}telefoni/{device.pk}", {"posizione": False}, format="json")
    assert tel.get(P + "telefono/novita").json()["dal_vivo"] == 0
    assert api.post(url).status_code == 400
    _, estraneo = familiare("estraneo")
    assert estraneo.post(url).status_code == 404


def test_solo_le_app_scelte(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)
    url = f"{P}figli/{figlio}/regole"
    assert tel.get(P + "telefono/regole").json()["solo_scelte"] is False
    r = api.put(url, {"solo_scelte": True, "app_scelte": ["com.b", "com.a"]}, format="json")
    assert r.json()["solo_scelte"] is True
    regole = tel.get(P + "telefono/regole").json()
    assert regole["solo_scelte"] is True and regole["app_scelte"] == ["com.a", "com.b"]
    assert api.put(url, {"solo_scelte": "si"}, format="json").status_code == 400


def test_app_nuove_da_approvare(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)

    def installate(*nomi):
        app = [{"pacchetto": f"com.{n}", "nome": n} for n in nomi]
        return tel.post(P + "telefono/stato", {"app": app}, format="json").json()

    assert tel.get(P + "telefono/regole").json()["app_approvate"] is None
    # Quelle già presenti restano libere.
    assert installate("libro", "video")["app_approvate"] == ["com.libro", "com.video"]
    assert api.get(f"{P}figli/{figlio}").json()["app_da_approvare"] == []
    installate("libro", "video", "gioco")
    installate("libro", "video", "gioco")
    scheda = api.get(f"{P}figli/{figlio}").json()
    assert [a["nome"] for a in scheda["app_da_approvare"]] == ["gioco"]
    avvisi = Alert.objects.filter(kind=AlertKind.NUOVA_APP)
    assert [a.detail for a in avvisi] == ["gioco"]  # uno solo, non a ogni invio

    def pallino():
        figli = api.get(f"{P}figli").json()["figli"]
        return next(f for f in figli if f["id"] == figlio)["avvisi_da_leggere"]

    assert pallino() == 1  # l'app da decidere, non anche il suo avviso
    url = f"{P}figli/{figlio}/app-nuova"
    assert api.post(url, {"pacchetto": "com.gioco"}, format="json").status_code == 400
    r = api.post(url, {"pacchetto": "com.gioco", "minuti": 30}, format="json").json()
    assert r["limiti_app"] == {"com.gioco": 30}
    # Decisa: nel pallino non resta niente e l'avviso è chiuso.
    assert pallino() == 0 and avvisi.get().read_at is not None
    r = api.post(url, {"pacchetto": "com.gioco", "minuti": 0}, format="json").json()
    assert r["app_bloccate"] == ["com.gioco"] and r["limiti_app"] == {}
    r = api.post(url, {"pacchetto": "com.gioco", "minuti": None}, format="json").json()
    assert r["app_bloccate"] == []
    assert "com.gioco" in tel.get(P + "telefono/regole").json()["app_approvate"]
    _, estraneo = familiare("estraneo")
    assert estraneo.post(url, {"pacchetto": "x", "minuti": 0}, format="json").status_code == 404
    # Spenta non blocca; riaccesa, ciò che c'è già non si blocca tutto insieme.
    regole = f"{P}figli/{figlio}/regole"
    api.put(regole, {"approva_nuove": False}, format="json")
    assert installate("libro", "chat")["app_approvate"] is None
    api.put(regole, {"approva_nuove": True}, format="json")
    assert api.get(f"{P}figli/{figlio}").json()["app_da_approvare"] == []


def test_luoghi_salvati(famiglia):
    from eduwisp_family.models import Place

    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)
    url = f"{P}figli/{figlio}/luoghi"
    casa = {"nome": " Casa ", "lat": 40.66, "lon": 16.6, "raggio": 150}
    r = api.post(url, casa, format="json")
    assert r.status_code == 201 and r.json()["nome"] == "Casa"
    assert "Casa" not in Place.objects.get().data_encrypted
    assert api.get(f"{P}figli/{figlio}").json()["luoghi"][0]["lat"] == 40.66
    assert tel.get(P + "telefono/regole").json()["luoghi"] == ["Casa"]  # solo il nome
    for errato in ({"nome": ""}, {"lat": 91}, {"lon": "x"}, {"raggio": 10}, {"lat": "nan"}):
        assert api.post(url, casa | errato, format="json").status_code == 400
    _, estraneo = familiare("estraneo")
    assert estraneo.post(url, casa, format="json").status_code == 404
    assert estraneo.delete(f"{P}luoghi/{r.json()['id']}").status_code == 404
    assert api.delete(f"{P}luoghi/{r.json()['id']}").status_code == 204
    assert not Place.objects.exists()


def test_blocco_chiamate_e_rubrica(famiglia):
    from eduwisp_family.models import FamilyNumber

    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, device = telefono(api, figlio)
    url, regole = f"{P}rubrica", f"{P}figli/{figlio}/regole"
    # Senza nessun numero il blocco non si accende.
    assert api.put(regole, {"blocca_chiamate": True}, format="json").status_code == 400
    for errato in ({"nome": ""}, {"numero": "12"}, {"numero": "abc"}, {"numero": None}):
        dati = {"nome": "Mamma", "numero": "3330000001"} | errato
        assert api.post(url, dati, format="json").status_code == 400
    r = api.post(url, {"nome": " Mamma ", "numero": "+39 333-000 0001"}, format="json")
    assert r.status_code == 201 and r.json()["numero"] == "+393330000001"
    assert api.post(url, {"nome": "X", "numero": "+393330000001"}, format="json").status_code == 400
    cifrato = FamilyNumber.objects.get().data_encrypted
    assert "Mamma" not in cifrato and "3330000001" not in cifrato
    assert api.get(url).json()["rubrica"] == [r.json()]
    assert api.get(f"{P}figli").json()["rubrica"] == [r.json()]

    prima = tel.get(P + "telefono/novita").json()["versione"]
    assert api.put(regole, {"blocca_chiamate": True}, format="json").json()["blocca_chiamate"]
    assert tel.get(P + "telefono/novita").json()["versione"] > prima
    ricevute = tel.get(P + "telefono/regole").json()
    assert ricevute["blocca_chiamate"] is True
    assert ricevute["numeri_consentiti"] == [{"nome": "Mamma", "numero": "+393330000001"}]

    # Solo i familiari; l'ultimo numero non si toglie a blocco acceso.
    _, estraneo = familiare("estraneo")
    numero = f"{P}numeri/{r.json()['id']}"
    assert estraneo.get(url).json()["rubrica"] == []
    assert (
        estraneo.post(
            f"{P}figli/{figlio}/numeri", {"nome": "X", "numero": "333"}, format="json"
        ).status_code
        == 404
    )
    assert estraneo.delete(numero).status_code == 404
    assert api.delete(numero).status_code == 400
    api.put(regole, {"blocca_chiamate": False}, format="json")
    assert api.delete(numero).status_code == 204
    assert not FamilyNumber.objects.exists()


def test_rubrica_di_famiglia_per_tutti_i_figli(famiglia):
    """Un numero si scrive una volta e vale per tutti i figli; l'altro genitore lo vede."""
    api, figlio = famiglia["api"], famiglia["figlio"]
    secondo = api.post(f"{P}figli", {"nome": "Secondo"}, format="json").json()["id"]
    tel1, _ = telefono(api, figlio)
    tel2, _ = telefono(api, secondo)
    prima = tel2.get(P + "telefono/novita").json()["versione"]
    nonna = api.post(f"{P}rubrica", {"nome": "Nonna", "numero": "3330000009"}, format="json").json()
    assert tel2.get(P + "telefono/novita").json()["versione"] > prima
    for tel in (tel1, tel2):
        assert tel.get(P + "telefono/regole").json()["numeri_consentiti"] == [
            {"nome": "Nonna", "numero": "3330000009"}
        ]
    # L'altro genitore (invitato su un figlio) vede la rubrica e i suoi numeri valgono anche lì.
    utente2, api2 = familiare("papa")
    from eduwisp_family.models import ChildGuardian

    ChildGuardian.objects.create(child_id=secondo, user=utente2)
    assert api2.get(f"{P}rubrica").json()["rubrica"] == [nonna]
    assert (
        api2.post(f"{P}rubrica", {"nome": "X", "numero": "3330000009"}, format="json").status_code
        == 400
    )
    papa = api2.post(f"{P}rubrica", {"nome": "Papà", "numero": "3330000002"}, format="json").json()
    assert [n["nome"] for n in tel2.get(P + "telefono/regole").json()["numeri_consentiti"]] == [
        "Nonna",
        "Papà",
    ]
    # Il primo figlio non è seguito da papà: lì solo i numeri dei suoi familiari.
    assert [n["nome"] for n in tel1.get(P + "telefono/regole").json()["numeri_consentiti"]] == [
        "Nonna"
    ]
    # A blocco acceso sul secondo figlio, togliere un numero va bene finché ne resta uno.
    api.put(f"{P}figli/{secondo}/regole", {"blocca_chiamate": True}, format="json")
    assert api.delete(f"{P}numeri/{papa['id']}").status_code == 204
    assert api2.delete(f"{P}numeri/{nonna['id']}").status_code == 400


def test_migrazione_numeri_nella_rubrica_di_famiglia(famiglia):
    import importlib

    from django.apps import apps as tutte
    from eduwisp_users import cifratura

    from eduwisp_family.models import FamilyNumber

    figlio = famiglia["figlio"]
    migrazione = importlib.import_module("eduwisp_family.migrations.0018_rubrica_di_famiglia")

    class Vecchio:
        def __init__(self, pk, numero):
            self.pk, self.child_id = pk, figlio
            self.data_encrypted = cifratura.cifra(
                json.dumps({"nome": "Mamma", "numero": numero}),
                f"eduwisp_family.AllowedNumber:{figlio}",
            )

    class Gestore:
        def order_by(self, *_):
            return [Vecchio(1, "3330000001"), Vecchio(2, "3330000001"), Vecchio(3, "3330000003")]

    class FintoAllowed:
        objects = Gestore()

    class Apps:
        def get_model(self, app, nome):
            return FintoAllowed if nome == "AllowedNumber" else tutte.get_model(app, nome)

    migrazione.nella_rubrica_di_famiglia(Apps(), None)
    assert sorted(n.leggi()["numero"] for n in FamilyNumber.objects.all()) == [
        "3330000001",
        "3330000003",
    ]


def test_stato_delle_chiamate_e_maggiorenni(famiglia):
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, device = telefono(api, figlio)
    api.post(f"{P}rubrica", {"nome": "Papà", "numero": "3330000002"}, format="json")
    api.put(f"{P}figli/{figlio}/regole", {"blocca_chiamate": True}, format="json")

    def stato(valore):
        return tel.post(P + "telefono/stato", {"chiamate": valore}, format="json")

    assert stato("boh").status_code == 400
    assert stato("missing").status_code == 200
    assert not Alert.objects.filter(detail="calls").exists()  # mai attivato: solo da configurare
    stato("ready")
    assert api.get(f"{P}figli/{figlio}").json()["telefoni"][0]["chiamate"] == "ready"
    stato("missing")
    assert Alert.objects.filter(kind=AlertKind.PROTEZIONE, detail="calls").count() == 1
    tel.post(P + "telefono/stato", {}, format="json")  # app vecchia: resta l'ultimo stato
    device.refresh_from_db()
    assert device.calls_state == "missing"

    Child.objects.filter(pk=figlio).update(birth_date=date(2000, 1, 1))
    assert tel.get(P + "telefono/regole").json()["blocca_chiamate"] is False


def _indice_di_prova(percorso):
    import sqlite3

    from eduwisp_family.indirizzi import SCHEMA

    c = sqlite3.connect(percorso)
    c.executescript(SCHEMA)
    c.execute("INSERT INTO strade (id, nome) VALUES (1, 'Via Roma'), (2, 'Via Lunga')")
    c.execute("INSERT INTO comuni (id, nome) VALUES (1, 'Città di Esempio')")
    punti = [
        (1, 1, "12", 1, 40.66000, 16.60000, "pos_civici"),
        (2, 1, "14", None, 40.66030, 16.60000, "pos_civici"),
        (3, 2, None, None, 40.66300, 16.60000, "pos_strade"),
    ]
    for pid, strada, civico, comune, lat, lon, rtree in punti:
        c.execute(
            "INSERT INTO punti VALUES (?, ?, ?, ?, ?, ?)", (pid, strada, civico, comune, lat, lon)
        )
        c.execute(f"INSERT INTO {rtree} VALUES (?, ?, ?, ?, ?)", (pid, lat, lat, lon, lon))  # noqa: S608
    c.commit()
    c.close()


def test_indirizzo_dalla_posizione(tmp_path, settings):
    from eduwisp_family import indirizzi

    percorso = str(tmp_path / "indirizzi.sqlite")
    _indice_di_prova(percorso)
    settings.EDUWISP_FAMILY_INDIRIZZI = percorso
    indirizzi._indirizzo.cache_clear()
    # Davanti al civico 12 (pochi metri).
    assert indirizzi.indirizzo(40.66002, 16.60001) == "Via Roma 12, Città di Esempio"
    # Civico senza comune: il comune arriva dal civico più vicino che ce l'ha.
    assert indirizzi.indirizzo(40.66031, 16.60000) == "Via Roma 14, Città di Esempio"
    # Nessun civico vicino, ma una strada con nome.
    assert indirizzi.indirizzo(40.66290, 16.60010) == "Via Lunga, Città di Esempio"
    # Più lontano: «vicino a» la strada, poi solo il comune, poi niente.
    assert indirizzi.indirizzo(40.66300, 16.60400) == "vicino a Via Lunga, Città di Esempio"
    assert indirizzi.indirizzo(40.67000, 16.60000) == "nei pressi di Città di Esempio"
    assert indirizzi.indirizzo(41.0, 17.0) is None
    # Senza indice, nessun indirizzo e nessun errore.
    settings.EDUWISP_FAMILY_INDIRIZZI = ""
    assert indirizzi.indirizzo(40.66, 16.6) is None
    settings.EDUWISP_FAMILY_INDIRIZZI = str(tmp_path / "manca.sqlite")
    assert indirizzi.indirizzo(40.66, 16.6) is None


def test_indirizzo_nella_scheda_del_figlio(famiglia, tmp_path, settings):
    from eduwisp_family import indirizzi

    percorso = str(tmp_path / "indirizzi.sqlite")
    _indice_di_prova(percorso)
    settings.EDUWISP_FAMILY_INDIRIZZI = percorso
    indirizzi._indirizzo.cache_clear()
    api, figlio = famiglia["api"], famiglia["figlio"]
    tel, _ = telefono(api, figlio)
    tel.post(P + "telefono/stato", {"posizione": {"lat": 40.66001, "lon": 16.6}}, format="json")
    posizione = api.get(f"{P}figli/{figlio}").json()["telefoni"][0]["posizione"]
    assert posizione["indirizzo"] == "Via Roma 12, Città di Esempio"


def test_ruolo_accanto_al_nome(famiglia):
    api = famiglia["api"]
    f = famiglia["figlio"]
    assert api.get(f"{P}figli/{f}").json()["mio_ruolo"] == ""
    assert api.put(f"{P}ruolo", {"ruolo": "astronauta"}, format="json").status_code == 400
    from eduwisp_family.models import Rules

    versione = Rules.objects.get(child_id=f).version
    assert api.put(f"{P}ruolo", {"ruolo": "papa"}, format="json").json() == {"ruolo": "papa"}
    dati = api.get(f"{P}figli/{f}").json()
    assert dati["mio_ruolo"] == "papa"
    assert all(n.endswith("(papà)") for n in dati["familiari"])
    # Il dispositivo del figlio riceve i nomi nuovi.
    assert Rules.objects.get(child_id=f).version == versione + 1
