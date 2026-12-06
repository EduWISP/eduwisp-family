# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Indirizzo (via, numero civico, comune) dalla posizione, tutto sul server della famiglia.

Le coordinate di un minore non escono mai dal server: niente servizi esterni di geocodifica.
L'indice è un file SQLite di sola lettura costruito da un estratto OpenStreetMap
(``strumenti/costruisci_indirizzi.py``; dati © OpenStreetMap contributors, licenza ODbL).
Senza il file (``EDUWISP_FAMILY_INDIRIZZI`` vuoto o mancante) l'indirizzo semplicemente non c'è.
Nessun indirizzo viene salvato: si calcola quando il familiare guarda la posizione.
"""

import math
import sqlite3
import threading
from functools import lru_cache

SCHEMA = """
CREATE TABLE IF NOT EXISTS info (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS strade (id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS comuni (id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE);
-- civico NULL: punto lungo una strada con nome, dove manca il numero civico.
CREATE TABLE IF NOT EXISTS punti (
    id INTEGER PRIMARY KEY, strada INTEGER NOT NULL, civico TEXT, comune INTEGER,
    lat REAL NOT NULL, lon REAL NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS pos_civici USING rtree(id, minlat, maxlat, minlon, maxlon);
CREATE VIRTUAL TABLE IF NOT EXISTS pos_strade USING rtree(id, minlat, maxlat, minlon, maxlon);
"""

# Distanze massime (metri): oltre, il numero civico o la via direbbero una cosa sbagliata.
CIVICO_M = 40
STRADA_M = 80
VICINO_M = 150
# Oltre: «vicino a Via X» e, ancora più lontano, solo «nei pressi di <comune>».
LONTANO_M = 400
COMUNE_M = (500, 2000, 6000)

_locale = threading.local()


def _percorso():
    from django.conf import settings

    return getattr(settings, "EDUWISP_FAMILY_INDIRIZZI", "") or ""


def _db(percorso):
    c = getattr(_locale, "connessione", None)
    if c is not None and _locale.percorso == percorso:
        return c
    try:
        c = sqlite3.connect(f"file:{percorso}?mode=ro&immutable=1", uri=True)
        c.execute("SELECT 1 FROM punti LIMIT 1")
    except sqlite3.Error:
        return None
    _locale.connessione, _locale.percorso = c, percorso
    return c


def metri(lat1, lon1, lat2, lon2):
    """Distanza approssimata, più che precisa entro qualche chilometro."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6_371_000 * math.hypot(x, y)


TABELLE_POSIZIONE = ("pos_civici", "pos_strade")


def _vicino(c, tabella, lat, lon, raggio, solo_con_comune=False):
    """Il punto più vicino entro [raggio] metri: (metri, via, civico, comune) o None."""
    if tabella not in TABELLE_POSIZIONE:
        raise ValueError(tabella)
    dlat = raggio / 111_320
    dlon = raggio / (111_320 * max(math.cos(math.radians(lat)), 0.01))
    filtro = " AND p.comune IS NOT NULL" if solo_con_comune else ""
    righe = c.execute(
        # Il nome della tabella viene solo da TABELLE_POSIZIONE; i valori sono parametri.
        f"""SELECT p.lat, p.lon, s.nome, p.civico, m.nome
            FROM {tabella} r JOIN punti p ON p.id = r.id
            JOIN strade s ON s.id = p.strada LEFT JOIN comuni m ON m.id = p.comune
            WHERE r.minlat >= ? AND r.maxlat <= ? AND r.minlon >= ? AND r.maxlon <= ?{filtro}
            LIMIT 5000""",  # noqa: S608
        (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
    )
    migliore = None
    for plat, plon, via, civico, comune in righe:
        d = metri(lat, lon, plat, plon)
        if d <= raggio and (migliore is None or d < migliore[0]):
            migliore = (d, via, civico, comune)
    return migliore


def cerca(c, lat, lon):
    """{"via", "civico", "comune", "metri", "vicino"} dalla posizione, o None se non c'è niente."""
    trovato = _vicino(c, "pos_civici", lat, lon, CIVICO_M)
    if trovato is None:
        trovato = _vicino(c, "pos_strade", lat, lon, STRADA_M)
    if trovato is None:
        trovato = _vicino(c, "pos_civici", lat, lon, VICINO_M)
        if trovato is not None:
            trovato = (trovato[0], trovato[1], None, trovato[3])  # la via sì, il numero no
    vicino = False
    if trovato is None:
        trovato = _vicino(c, "pos_strade", lat, lon, LONTANO_M)
        vicino = trovato is not None
    if trovato is None:
        for raggio in COMUNE_M:
            solo_comune = _vicino(c, "pos_civici", lat, lon, raggio, solo_con_comune=True)
            if solo_comune:
                return {
                    "via": "",
                    "civico": "",
                    "comune": solo_comune[3],
                    "metri": None,
                    "vicino": True,
                }
        return None
    d, via, civico, comune = trovato
    for raggio in COMUNE_M:
        if comune:
            break
        con_comune = _vicino(c, "pos_civici", lat, lon, raggio, solo_con_comune=True)
        comune = con_comune[3] if con_comune else None
    return {
        "via": via,
        "civico": civico or "",
        "comune": comune or "",
        "metri": round(d),
        "vicino": vicino,
    }


def testo(trovato):
    """«Via Roma 12, Matera»; «vicino a Via Roma, Matera»; «nei pressi di Matera»."""
    if not trovato:
        return None
    via = f"{trovato['via']} {trovato['civico']}".strip()
    if not via:
        return f"nei pressi di {trovato['comune']}"
    if trovato.get("vicino"):
        via = f"vicino a {via}"
    return ", ".join(p for p in (via, trovato["comune"]) if p)


@lru_cache(maxsize=512)
def _indirizzo(percorso, lat, lon):
    c = _db(percorso)
    if c is None:
        return None
    try:
        return testo(cerca(c, lat, lon))
    except sqlite3.Error:
        return None


def indirizzo(lat, lon):
    """Testo dell'indirizzo, o None (indice assente o nessuna via vicina)."""
    percorso = _percorso()
    if not percorso:
        return None
    # Arrotondato a ~1 m: la cache serve quando il familiare riapre la scheda.
    return _indirizzo(percorso, round(float(lat), 5), round(float(lon), 5))
