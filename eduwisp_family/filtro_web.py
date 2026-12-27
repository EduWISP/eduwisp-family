# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Filtri web per età (ADR-0042): categorie, fasce d'età, ricerca sicura e liste compatte.

Il server non vede la navigazione: prepara le liste e le regole, il dispositivo del figlio
risolve i nomi da solo e manda solo i tentativi bloccati.

Le liste vanno ai dispositivi come **filtri di Bloom**, uno per categoria: la lista degli adulti
ha milioni di nomi e non entrerebbe in un telefono. Formato (uguale nell'app del figlio):

- il nome si scrive in minuscolo, in ASCII (IDNA), senza punto finale;
- ``h = sha256(nome)``, ``h1`` = primi 8 byte e ``h2`` = byte 8-15, interi big-endian senza segno;
- l'i-esimo bit (``i`` da 0 a ``k-1``) è ``(h1 + i * h2) mod m``;
- il bit ``j`` sta nel byte ``j // 8``, posizione ``j % 8`` (bit meno significativo = 0).

Il dispositivo controlla il nome e i domini da cui dipende (``a.b.esempio.it`` → ``b.esempio.it``
→ ``esempio.it``). Un falso positivo capita circa una volta su mille: il genitore consente il
sito, o il figlio chiede di aprirlo.
"""

import hashlib
import io
import json
import math
import os
import re
import tarfile
from datetime import date
from pathlib import Path

from django.conf import settings

# Categorie che il genitore vede, con le cartelle delle liste UT1 (Università di Tolosa,
# licenza CC BY-SA 4.0).
CATEGORIE = {
    "adulti": ("contenuti per adulti", ("adult", "mixed_adult")),
    "azzardo": ("gioco d'azzardo", ("gambling", "arjel")),
    "incontri": ("siti di incontri", ("dating",)),
    "chat": ("chat anonime", ("chat",)),
    "social": ("social network", ("social_networks",)),
    "armi": ("armi e materiale pericoloso", ("dangerous_material",)),
    "droghe": ("droghe", ("drogue",)),
    "violenza": ("violenza", ("agressif",)),
    # Non viene da UT1: lista a parte (FONTI_TESTO).
    "pubblicita": ("pubblicità e tracciamento", ()),
}
# Liste in formato testo, un nome per riga (vale anche per i sottodomini).
FONTI_TESTO = {
    "pubblicita": (
        "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/light-onlydomains.txt",
        "HaGeZi Multi LIGHT, GPL-3.0",
    ),
}
SILENZIOSE = ("pubblicita",)
"""Categorie senza notifica al figlio e senza tentativi al server: sarebbero centinaia al
giorno (ADR-0042, modifica del 23 dicembre 2026)."""
FUNZIONI = {"pubblicita": "pubblicita"}
"""Categorie che il dispositivo applica solo se dichiara la funzione: la versione delle app per
i negozi può non averla (Google Play vieta di bloccare la pubblicità di altre app)."""
DOH = "doh"
"""Servizi di DNS cifrato: bloccati sempre finché il filtro è acceso, o il browser lo aggira."""
CARTELLE_DOH = ("doh",)

FASCE = {
    # Fino a 13 anni: tutte.
    "fino_13": tuple(CATEGORIE),
    "14_15": ("adulti", "azzardo", "incontri", "armi", "droghe", "violenza", "pubblicita"),
    "16_17": ("adulti", "azzardo", "pubblicita"),
    "adulto": (),
}
NOMI_FASCE = {
    "fino_13": "fino a 13 anni",
    "14_15": "14 e 15 anni",
    "16_17": "16 e 17 anni",
    "adulto": "maggiorenne",
}
RESTA_DA_ADULTO = ("adulti", "azzardo")
"""Categorie che un maggiorenne tiene se chiede lui di lasciare il filtro acceso."""

# Ricerca sicura per via DNS: il dispositivo risponde con l'indirizzo del nome «verso».
RICERCA_SICURA = [
    {
        "nomi": ["www.google.com", "google.com", "www.google.it", "google.it"],
        "verso": "forcesafesearch.google.com",
    },
    {
        "nomi": [
            "www.youtube.com",
            "m.youtube.com",
            "youtubei.googleapis.com",
            "youtube.googleapis.com",
            "www.youtube-nocookie.com",
        ],
        "verso": "restrict.youtube.com",
    },
    {"nomi": ["www.bing.com", "bing.com"], "verso": "strict.bing.com"},
    {"nomi": ["duckduckgo.com", "www.duckduckgo.com"], "verso": "safe.duckduckgo.com"},
]
DOH_SPENTO = ["use-application-dns.net"]
"""Nome «canarino»: se non si risolve, Firefox spegne il suo DNS cifrato automatico."""

# Siti di aiuto **mai bloccati**, nemmeno dal genitore: come i numeri di emergenza per le chiamate.
# Un figlio deve poter chiedere aiuto anche contro chi lo controlla (DPIA, ADR-0042).
SITI_DI_AIUTO = [
    "azzurro.it",  # Telefono Azzurro
    "114.it",  # Emergenza infanzia 114
    "1522.eu",  # Numero antiviolenza e stalking
    "generazioniconnesse.it",  # Safer Internet Centre italiano
    "commissariatodips.it",  # Polizia postale
    "telefonoamico.it",
    "samaritansonlus.org",
    "salute.gov.it",
]

FALSI_POSITIVI = 0.001
# Una categoria silenziosa non avvisa il figlio, che non potrebbe chiedere di aprire un sito
# bloccato per sbaglio: falsi positivi molto più rari (circa uno su un milione).
FALSI_POSITIVI_SILENZIOSE = 0.000001
SITI_MASSIMO = 500
# Un'etichetta del nome; il nome intero si controlla pezzo per pezzo, senza espressioni annidate.
ETICHETTA = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def eta(birth_date, today):
    anni = today.year - birth_date.year
    if (today.month, today.day) < (birth_date.month, birth_date.day):
        anni -= 1
    return anni


def fascia(birth_date, today=None):
    """Fascia d'età. Senza data di nascita vale la più protettiva."""
    if birth_date is None:
        return "fino_13"
    anni = eta(birth_date, today or date.today())
    if anni >= 18:
        return "adulto"
    if anni >= 16:
        return "16_17"
    if anni >= 14:
        return "14_15"
    return "fino_13"


def nome_sito(valore):
    """Nome di sito normalizzato (``Www.Esempio.IT.`` → ``www.esempio.it``) o ValueError."""
    if not isinstance(valore, str) or len(valore) > 2000:
        raise ValueError("sito non valido")
    v = valore.strip().lower()
    for prefisso in ("https://", "http://"):
        if v.startswith(prefisso):
            v = v[len(prefisso) :]
    v = v.split("/", 1)[0].split("?", 1)[0].split(":", 1)[0].rstrip(".")
    try:
        v = v.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError("sito non valido") from None
    etichette = v.split(".")
    if (
        len(v) > 253
        or len(etichette) < 2
        or not all(ETICHETTA.fullmatch(e) for e in etichette)
        or not etichette[-1][0].isalpha()
        or len(etichette[-1]) < 2
    ):
        raise ValueError("sito non valido")
    return v


# --- Filtri di Bloom ----------------------------------------------------------


def _indici(nome, m, k):
    h = hashlib.sha256(nome.encode("ascii")).digest()
    h1 = int.from_bytes(h[:8], "big")
    h2 = int.from_bytes(h[8:16], "big")
    return ((h1 + i * h2) % m for i in range(k))


def dimensioni(n, p=FALSI_POSITIVI):
    """Bit (multipli di 8) e funzioni per [n] nomi con probabilità di falso positivo [p]."""
    n = max(n, 1)
    m = math.ceil(-n * math.log(p) / (math.log(2) ** 2))
    m = (m + 7) // 8 * 8
    k = max(1, round(m / n * math.log(2)))
    return m, k


def crea_bloom(nomi, p=FALSI_POSITIVI):
    nomi = list(nomi)
    m, k = dimensioni(len(nomi), p)
    bit = bytearray(m // 8)
    for nome in nomi:
        for j in _indici(nome, m, k):
            bit[j >> 3] |= 1 << (j & 7)
    return bytes(bit), m, k


def nel_bloom(bit, m, k, nome):
    return all(bit[j >> 3] & (1 << (j & 7)) for j in _indici(nome, m, k))


def domini_di(nome):
    """``a.b.esempio.it`` → ``a.b.esempio.it``, ``b.esempio.it``, ``esempio.it``."""
    parti = nome.split(".")
    return [".".join(parti[i:]) for i in range(len(parti) - 1)]


# --- Liste sul server ---------------------------------------------------------


def cartella():
    return Path(getattr(settings, "EDUWISP_FAMILY_WEB_LISTS_DIR", "/var/lib/eduwisp/liste-web"))


def indice():
    """{categoria: {"versione", "bit", "funzioni", "nomi", "byte"}} delle liste pronte."""
    try:
        return json.loads((cartella() / "indice.json").read_text())["categorie"]
    except (OSError, ValueError, KeyError):
        return {}


TUTTE = (*CATEGORIE, DOH)


def file_lista(categoria):
    """File della lista. Il nome si prende dall'elenco fisso, mai da quello ricevuto."""
    for nota in TUTTE:
        if nota == categoria and nota in indice():
            percorso = cartella() / f"{nota}.bloom"
            return percorso if percorso.is_file() else None
    return None


def _nomi_da_tar(archivio, cartelle):
    nomi = set()
    for membro in archivio.getmembers():
        parti = membro.name.split("/")
        if not membro.isfile() or parti[-1] != "domains" or len(parti) < 2:
            continue
        if parti[-2] not in cartelle:
            continue
        with archivio.extractfile(membro) as f:
            for riga in io.TextIOWrapper(f, encoding="utf-8", errors="ignore"):
                riga = riga.strip()
                if not riga or riga.startswith("#"):
                    continue
                try:
                    nomi.add(nome_sito(riga))
                except ValueError:
                    continue
    return nomi


def _nomi_da_testo(percorso):
    nomi = set()
    with open(percorso, encoding="utf-8", errors="ignore") as f:
        for riga in f:
            riga = riga.split("#", 1)[0].strip()
            if not riga:
                continue
            try:
                nomi.add(nome_sito(riga))
            except ValueError:
                continue
    return nomi


def prepara_liste(percorso_tar, destinazione=None, testi=None):
    """Dall'archivio UT1 (``blacklists.tar.gz``) prepara un filtro per categoria e l'indice.

    [testi] è {categoria: file di testo} per le categorie di FONTI_TESTO.

    Scrive in una cartella nuova e poi la sostituisce, così i dispositivi non leggono mai
    una lista a metà. Restituisce l'indice.
    """
    dest = Path(destinazione or cartella())
    nuova = dest.with_name(dest.name + ".nuova")
    nuova.mkdir(parents=True, exist_ok=True)
    risultato = {}
    tutte = {c: cartelle for c, (_, cartelle) in CATEGORIE.items()} | {DOH: CARTELLE_DOH}
    with tarfile.open(percorso_tar) as archivio:
        insiemi = {c: _nomi_da_tar(archivio, set(cartelle)) for c, cartelle in tutte.items()}
    for categoria, percorso in (testi or {}).items():
        if categoria in FONTI_TESTO:
            insiemi[categoria] = _nomi_da_testo(percorso)
    for categoria, nomi in insiemi.items():
        # I siti di aiuto non finiscono mai in una lista.
        nomi = nomi - set(SITI_DI_AIUTO)
        if not nomi:
            continue
        p = FALSI_POSITIVI_SILENZIOSE if categoria in SILENZIOSE else FALSI_POSITIVI
        bit, m, k = crea_bloom(sorted(nomi), p)
        (nuova / f"{categoria}.bloom").write_bytes(bit)
        risultato[categoria] = {
            "versione": hashlib.sha256(bit).hexdigest()[:16],
            "bit": m,
            "funzioni": k,
            "nomi": len(nomi),
            "byte": len(bit),
        }
    (nuova / "indice.json").write_text(
        json.dumps(
            {
                "categorie": risultato,
                "fonte": "UT1, CC BY-SA 4.0; " + "; ".join(f for _, f in FONTI_TESTO.values()),
            },
            indent=1,
        )
    )
    vecchia = dest.with_name(dest.name + ".vecchia")
    if dest.exists():
        if vecchia.exists():
            for f in vecchia.iterdir():
                f.unlink()
            vecchia.rmdir()
        os.replace(dest, vecchia)
    os.replace(nuova, dest)
    if vecchia.exists():
        for f in vecchia.iterdir():
            f.unlink()
        vecchia.rmdir()
    return risultato
