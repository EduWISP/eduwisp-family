# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Filtri web per età (ADR-0042): solo dati fittizi."""

import io
import tarfile
from datetime import date, timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from eduwisp_family import filtro_web, services
from eduwisp_family.models import Alert, AlertKind, Child, WebAttempt

from .test_family import P, familiare, telefono

pytestmark = pytest.mark.django_db


def nato(anni, oggi=None):
    oggi = oggi or timezone.localdate()
    return date(oggi.year - anni, 1, 1) if oggi >= date(oggi.year, 1, 1) else None


def figlio(api, anni):
    nascita = nato(anni).isoformat() if anni is not None else None
    r = api.post(P + "figli", {"nome": "Sara", "data_nascita": nascita}, format="json")
    assert r.status_code == 201, r.content
    return r.json()["id"]


def archivio(percorso, categorie):
    with tarfile.open(percorso, "w:gz") as tar:
        for cartella, nomi in categorie.items():
            dati = "\n".join(nomi).encode()
            info = tarfile.TarInfo(f"blacklists/{cartella}/domains")
            info.size = len(dati)
            tar.addfile(info, io.BytesIO(dati))


@pytest.fixture
def liste(tmp_path, settings):
    settings.EDUWISP_FAMILY_WEB_LISTS_DIR = str(tmp_path / "liste-web")
    tar = tmp_path / "blacklists.tar.gz"
    archivio(
        tar,
        {
            "adult": ["adulti.example", "altro-adulti.example"],
            "gambling": ["azzardo.example"],
            "social_networks": ["social.example"],
            "doh": ["doh.example"],
            "games": ["giochi.example"],  # categoria che non usiamo
        },
    )
    call_command("family_liste_web", archivio=str(tar), stdout=io.StringIO())
    return tmp_path


def test_fasce_per_eta():
    oggi = date(2026, 12, 22)
    assert filtro_web.fascia(None, oggi) == "fino_13"
    assert filtro_web.fascia(date(2013, 12, 23), oggi) == "fino_13"  # 13 anni
    assert filtro_web.fascia(date(2012, 12, 22), oggi) == "14_15"  # compie 14 oggi
    assert filtro_web.fascia(date(2010, 6, 1), oggi) == "16_17"
    assert filtro_web.fascia(date(2008, 12, 22), oggi) == "adulto"


def test_nome_sito_normalizzato():
    assert filtro_web.nome_sito("HTTPS://Www.Esempio.IT./pagina?x=1") == "www.esempio.it"
    assert filtro_web.nome_sito("città.example") == "xn--citt-3na.example"
    for errato in ("", "esempio", "-a.example", 3, "a..example"):
        with pytest.raises(ValueError):
            filtro_web.nome_sito(errato)


def test_bloom_senza_falsi_negativi_e_formato_fisso():
    nomi = [f"sito{i}.example" for i in range(2000)]
    bit, m, k = filtro_web.crea_bloom(nomi)
    assert m % 8 == 0 and len(bit) == m // 8 and k == 10
    assert all(filtro_web.nel_bloom(bit, m, k, n) for n in nomi)
    falsi = sum(filtro_web.nel_bloom(bit, m, k, f"altro{i}.test") for i in range(20000))
    assert falsi < 60  # circa uno su mille
    # Vettore di prova per l'app del figlio: se cambia, cambia anche il formato.
    bit, m, k = filtro_web.crea_bloom(["esempio.it", "scuola.example", "famiglia.example"], p=0.01)
    assert (m, k) == (32, 7)
    assert bit.hex() == "6ffce046"


def test_domini_di():
    assert filtro_web.domini_di("a.b.esempio.it") == [
        "a.b.esempio.it",
        "b.esempio.it",
        "esempio.it",
    ]


def test_liste_preparate_dall_archivio(liste):
    indice = filtro_web.indice()
    assert set(indice) == {"adulti", "azzardo", "social", "doh"}
    assert indice["adulti"]["nomi"] == 2
    bit = filtro_web.file_lista("adulti").read_bytes()
    assert filtro_web.nel_bloom(
        bit, indice["adulti"]["bit"], indice["adulti"]["funzioni"], "adulti.example"
    )
    # Rifarle sostituisce la cartella senza lasciare resti.
    archivio(liste / "b.tar.gz", {"adult": ["nuovo.example"]})
    call_command("family_liste_web", archivio=str(liste / "b.tar.gz"), stdout=io.StringIO())
    assert set(filtro_web.indice()) == {"adulti"}
    assert sorted(p.name for p in liste.iterdir() if p.name.startswith("liste-web")) == [
        "liste-web"
    ]


def test_regole_del_telefono_per_eta(liste):
    _, api = familiare("padre")
    for anni, attese in (
        # Un telefono che non dichiara la funzione «pubblicita» (app vecchia) non la riceve.
        (12, [c for c in filtro_web.CATEGORIE if c != "pubblicita"]),
        (14, ["adulti", "azzardo", "incontri", "armi", "droghe", "violenza"]),
        (16, ["adulti", "azzardo"]),
        (19, []),
    ):
        tel, _ = telefono(api, figlio(api, anni))
        web = tel.get(P + "telefono/regole").json()["filtro_web"]
        assert web["categorie"] == attese, anni
        assert web["attivo"] is (anni < 18)
        assert bool(web["ricerca_sicura"]) is (anni < 18)
        if anni < 18:
            assert "doh" in web["liste"] and web["doh_spento"] == ["use-application-dns.net"]
        else:
            assert web["liste"] == {}


def test_il_genitore_cambia_categorie_e_siti(liste):
    _, api = familiare("padre")
    pk = figlio(api, 15)
    tel, _ = telefono(api, pk)
    versione = tel.get(P + "telefono/regole").json()["versione"]
    r = api.put(
        f"{P}figli/{pk}/filtro-web",
        {
            "categorie": {"social": True, "violenza": False},
            "consentiti": ["https://www.wikipedia.org/wiki/Roma"],
            "bloccati": ["Gioco.Example"],
        },
        format="json",
    )
    assert r.status_code == 200, r.content
    dati = r.json()
    social = next(c for c in dati["categorie"] if c["chiave"] == "social")
    assert social["bloccata"] and not social["di_base"]
    web = tel.get(P + "telefono/regole").json()
    assert web["versione"] > versione
    web = web["filtro_web"]
    assert "social" in web["categorie"] and "violenza" not in web["categorie"]
    assert web["consentiti"] == [*filtro_web.SITI_DI_AIUTO, "www.wikipedia.org"]
    assert web["bloccati"] == ["gioco.example"]
    # Lo stesso sito non può essere sia consentito sia bloccato.
    r = api.put(f"{P}figli/{pk}/filtro-web", {"bloccati": ["www.wikipedia.org"]}, format="json")
    assert r.status_code == 400
    assert (
        api.put(f"{P}figli/{pk}/filtro-web", {"categorie": {"x": True}}, format="json").status_code
        == 400
    )
    # I siti sono cifrati nel database.
    assert "wikipedia" not in Child.objects.get(pk=pk).rules.web_encrypted


def test_da_maggiorenne_decide_il_ragazzo(liste):
    _, api = familiare("padre")
    pk = figlio(api, 19)
    tel, _ = telefono(api, pk)
    assert (
        api.put(
            f"{P}figli/{pk}/filtro-web", {"categorie": {"adulti": True}}, format="json"
        ).status_code
        == 400
    )
    web = tel.post(P + "telefono/filtro-web/da-adulto", {"resta": True}, format="json").json()
    assert web["filtro_web"]["attivo"] and web["filtro_web"]["categorie"] == ["adulti", "azzardo"]
    # Un minorenne non può spegnerlo da solo.
    tel_minore, _ = telefono(api, figlio(api, 12))
    r = tel_minore.post(P + "telefono/filtro-web/da-adulto", {"resta": False}, format="json")
    assert r.status_code == 403


def test_tentativo_bloccato_cifrato_e_avviso_una_volta_all_ora(liste):
    _, api = familiare("padre")
    pk = figlio(api, 13)
    tel, device = telefono(api, pk)
    url = P + "telefono/filtro-web/bloccato"
    r = tel.post(url, {"sito": "www.azzardo.example", "categoria": "azzardo"}, format="json")
    assert r.status_code == 201 and r.json()["avviso"] is True
    r = tel.post(url, {"sito": "www.azzardo.example", "categoria": "azzardo"}, format="json")
    assert r.json()["avviso"] is False
    assert tel.post(url, {"sito": "x", "categoria": "azzardo"}, format="json").status_code == 400
    assert (
        tel.post(url, {"sito": "a.example", "categoria": "boh"}, format="json").status_code == 400
    )
    avvisi = Alert.objects.filter(child_id=pk, kind=AlertKind.SITO_BLOCCATO)
    assert avvisi.count() == 1 and "azzardo" not in avvisi[0].detail.replace("d'azzardo", "")
    assert all("azzardo.example" not in a.data_encrypted for a in WebAttempt.objects.all())
    # Dopo un'ora si avvisa di nuovo.
    WebAttempt.objects.update(at=timezone.now() - timedelta(hours=2))
    assert services.record_web_attempt(device, "www.azzardo.example", "azzardo") is True
    scheda = api.get(f"{P}figli/{pk}").json()["filtro_web"]
    assert scheda["tentativi"][0]["sito"] == "www.azzardo.example"


def test_richiesta_di_aprire_un_sito(liste):
    _, api = familiare("padre")
    pk = figlio(api, 12)
    tel, _ = telefono(api, pk)
    url = P + "telefono/filtro-web/richiesta"
    r = tel.post(url, {"sito": "social.example", "nota": "per la ricerca"}, format="json")
    assert r.status_code == 201
    assert tel.post(url, {"sito": "social.example"}, format="json").status_code == 400
    richiesta = api.get(f"{P}figli/{pk}/filtro-web").json()["richieste"][0]
    assert richiesta["sito"] == "social.example" and richiesta["stato"] == "pending"
    # Un altro genitore non la vede né la decide.
    _, estraneo = familiare("estraneo")
    assert (
        estraneo.post(
            f"{P}filtro-web/richieste/{richiesta['id']}", {"approva": True}, format="json"
        ).status_code
        == 404
    )
    r = api.post(f"{P}filtro-web/richieste/{richiesta['id']}", {"approva": True}, format="json")
    assert r.json()["stato"] == "approved"
    assert tel.get(P + "telefono/regole").json()["filtro_web"]["consentiti"][-1] == "social.example"
    assert (
        api.post(
            f"{P}filtro-web/richieste/{richiesta['id']}", {"approva": False}, format="json"
        ).status_code
        == 400
    )


def test_lista_scaricata_dal_telefono(liste):
    _, api = familiare("padre")
    tel, _ = telefono(api, figlio(api, 12))
    r = tel.get(P + "telefono/filtro-web/liste/adulti")
    assert r.status_code == 200 and r["Content-Type"] == "application/octet-stream"
    contenuto = b"".join(r.streaming_content)
    assert contenuto == filtro_web.file_lista("adulti").read_bytes()
    r = tel.get(P + "telefono/filtro-web/liste/adulti", HTTP_IF_NONE_MATCH=r["ETag"])
    assert r.status_code == 304
    assert tel.get(P + "telefono/filtro-web/liste/giochi").status_code == 404
    # Senza credenziale del telefono, niente.
    from rest_framework.test import APIClient

    assert APIClient().get(P + "telefono/filtro-web/liste/adulti").status_code in (401, 403)


def test_controlli_giornalieri_fascia_riepilogo_e_pulizia(liste):
    _, api = familiare("padre")
    pk = figlio(api, 13)
    _, device = telefono(api, pk)
    adesso = timezone.now()
    assert services.check_web(adesso) == 0  # la prima volta registra la fascia
    figlio_ = Child.objects.get(pk=pk)
    figlio_.birth_date = nato(14)
    figlio_.save()
    for sito in ("a.example", "b.example"):
        services.record_web_attempt(device, sito, "social", now=adesso - timedelta(days=1))
    assert services.check_web(adesso) == 2
    assert Alert.objects.get(child_id=pk, kind=AlertKind.FASCIA_WEB).detail == "14 e 15 anni"
    riepilogo = Alert.objects.get(child_id=pk, kind=AlertKind.RIEPILOGO_WEB).detail
    assert riepilogo == "ieri 2: social network 2"
    assert services.check_web(adesso) == 0  # una volta al giorno
    WebAttempt.objects.update(at=adesso - timedelta(days=31))
    services.purge(adesso)
    assert not WebAttempt.objects.exists()


def test_filtro_spento_avvisa_il_genitore(liste):
    _, api = familiare("padre")
    pk = figlio(api, 12)
    tel, _ = telefono(api, pk)
    tel.post(P + "telefono/stato", {"protezioni": {"web_filter": True}}, format="json")
    tel.post(P + "telefono/stato", {"protezioni": {"web_filter": False}}, format="json")
    assert Alert.objects.get(child_id=pk, kind=AlertKind.PROTEZIONE).detail == "web_filter"


def test_siti_di_aiuto_mai_bloccati():
    _, api = familiare("mamma-aiuto")
    c = Child.objects.get(pk=figlio(api, 12))
    # Anche se il genitore prova a bloccarli, al telefono arrivano tra i consentiti.
    services.set_web(c, {"bloccati": ["azzurro.it"]})
    w = services.web_for_device(Child.objects.get(pk=c.pk))
    assert "azzurro.it" in w["consentiti"]
    assert "114.it" in w["consentiti"]
    assert set(filtro_web.SITI_DI_AIUTO) <= set(w["consentiti"])


def test_pubblicita_silenziosa_e_solo_ai_dispositivi_che_la_supportano(tmp_path, settings):
    settings.EDUWISP_FAMILY_WEB_LISTS_DIR = str(tmp_path / "liste-web")
    tar = tmp_path / "blacklists.tar.gz"
    archivio(tar, {"adult": ["adulti.example"]})
    testo = tmp_path / "pubblicita.txt"
    testo.write_text(
        "# lista di prova\nannunci.example\ntracciatore.example # commento\nazzurro.it\n"
    )
    call_command(
        "family_liste_web",
        archivio=str(tar),
        testo=[f"pubblicita={testo}"],
        stdout=io.StringIO(),
    )
    indice = filtro_web.indice()
    # I siti di aiuto non finiscono mai in una lista.
    assert indice["pubblicita"]["nomi"] == 2
    bit = filtro_web.file_lista("pubblicita").read_bytes()
    m, k = indice["pubblicita"]["bit"], indice["pubblicita"]["funzioni"]
    assert filtro_web.nel_bloom(bit, m, k, "annunci.example")
    assert not filtro_web.nel_bloom(bit, m, k, "azzurro.it")
    assert k >= 19  # falsi positivi circa uno su un milione (con 0,001 sarebbero 10)

    _, api = familiare("padre")
    pk = figlio(api, 12)
    vecchio, _ = telefono(api, pk)
    nuovo, device = telefono(api, pk)
    r = nuovo.post(P + "telefono/stato", {"funzioni": ["pubblicita", "boh"]}, format="json")
    assert r.status_code == 200, r.content
    device.refresh_from_db()
    assert device.features == ["pubblicita"]
    web = r.json()["filtro_web"]
    assert "pubblicita" in web["categorie"] and web["silenziose"] == ["pubblicita"]
    assert "pubblicita" in web["liste"]
    vecchio_web = vecchio.get(P + "telefono/regole").json()["filtro_web"]
    assert "pubblicita" not in vecchio_web["categorie"] and vecchio_web["silenziose"] == []

    # Nessun tentativo salvato e nessun avviso per la pubblicità.
    url = P + "telefono/filtro-web/bloccato"
    r = nuovo.post(url, {"sito": "annunci.example", "categoria": "pubblicita"}, format="json")
    assert r.status_code == 201 and r.json()["avviso"] is False
    assert WebAttempt.objects.count() == 0
    assert not Alert.objects.filter(child_id=pk, kind=AlertKind.SITO_BLOCCATO).exists()

    # Il genitore vede quali dispositivi non la applicano.
    scheda = api.get(f"{P}figli/{pk}").json()["filtro_web"]
    pub = next(c for c in scheda["categorie"] if c["chiave"] == "pubblicita")
    assert pub["bloccata"] and pub["di_base"] and pub["silenziosa"] and pub["supportata"]
    assert pub["non_supportata_da"] == ["Telefono di prova"]
    adulti = next(c for c in scheda["categorie"] if c["chiave"] == "adulti")
    assert adulti["non_supportata_da"] == [] and not adulti["silenziosa"]

    # Il genitore la può spegnere.
    r = api.put(f"{P}figli/{pk}/filtro-web", {"categorie": {"pubblicita": False}}, format="json")
    assert r.status_code == 200, r.content
    web = nuovo.get(P + "telefono/regole").json()["filtro_web"]
    assert "pubblicita" not in web["categorie"]


def test_pubblicita_per_eta():
    assert "pubblicita" in filtro_web.FASCE["fino_13"]
    assert "pubblicita" in filtro_web.FASCE["14_15"]
    assert "pubblicita" in filtro_web.FASCE["16_17"]
    assert filtro_web.FASCE["adulto"] == ()
    assert "pubblicita" not in filtro_web.RESTA_DA_ADULTO


def test_richiesta_di_aiuto_solo_ai_genitori():
    _, api = familiare("madre")
    pk = figlio(api, 12)
    tel, _ = telefono(api, pk)
    url = P + "telefono/aiuto"
    r = tel.post(
        url,
        {
            "tipo": "bullying",
            "testo": "mi prendono in giro",
            "luogo": "online",
            "da_quando": "ottobre",
        },
        format="json",
    )
    assert r.status_code == 201
    pos = {"lat": 41.9, "lon": 12.5, "accuracy": 8}
    assert tel.post(url, {"tipo": "danger", "posizione": pos}, format="json").status_code == 201
    # Posizione solo con «sono in pericolo»; tipo e luogo controllati.
    assert tel.post(url, {"tipo": "bullying", "posizione": pos}, format="json").status_code == 400
    assert tel.post(url, {"tipo": "altro"}, format="json").status_code == 400
    assert tel.post(url, {"tipo": "bullying", "luogo": "casa"}, format="json").status_code == 400
    elenco = api.get(f"{P}figli/{pk}/aiuto").json()
    assert [e["tipo"] for e in elenco] == ["danger", "bullying"]
    assert elenco[1]["testo"] == "mi prendono in giro" and elenco[1]["posizione"] is None
    assert elenco[0]["posizione"]["lat"] == 41.9
    assert api.get(f"{P}figli/{pk}").json()["aiuto"][0]["tipo"] == "danger"
    from eduwisp_family.models import Alert, HelpRequest

    assert Alert.objects.filter(kind="help").count() == 2
    assert "prendono" not in HelpRequest.objects.first().data_encrypted
    # Un altro genitore non vede nulla.
    _, estraneo = familiare("estraneo")
    assert estraneo.get(f"{P}figli/{pk}/aiuto").status_code == 404
    assert estraneo.post(f"{P}aiuto/{elenco[0]['id']}/letto").status_code == 404
    assert api.post(f"{P}aiuto/{elenco[0]['id']}/letto").status_code == 200
    assert not Alert.objects.filter(kind="help", read_at__isnull=True).exists()


def test_richieste_di_aiuto_cancellate_dopo_un_anno():
    from datetime import timedelta

    from django.utils import timezone

    from eduwisp_family import services
    from eduwisp_family.models import HelpRequest

    _, api = familiare("padre")
    pk = figlio(api, 12)
    tel, _ = telefono(api, pk)
    assert tel.post(P + "telefono/aiuto", {"tipo": "bullying"}, format="json").status_code == 201
    services.purge(timezone.now() + timedelta(days=364))
    assert HelpRequest.objects.count() == 1
    services.purge(timezone.now() + timedelta(days=366))
    assert HelpRequest.objects.count() == 0
