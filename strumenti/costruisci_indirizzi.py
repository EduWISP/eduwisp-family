#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Costruisce l'indice degli indirizzi (eduwisp_family.indirizzi) da un estratto OpenStreetMap.

Si esegue fuori dal server, per esempio una volta al mese:

    osmium tags-filter italy-latest.osm.pbf nw/addr:housenumber w/highway -o filtrato.osm.pbf
    python3 strumenti/costruisci_indirizzi.py filtrato.osm.pbf indirizzi-it.sqlite

Serve pyosmium (Debian: python3-pyosmium). Dati © OpenStreetMap contributors, licenza ODbL:
chi mostra gli indirizzi deve citarlo.
"""

import argparse
import datetime
import os
import sqlite3
import sys

import osmium

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from eduwisp_family.indirizzi import SCHEMA, metri  # noqa: E402

# Strade di cui vale la pena dire il nome a un genitore.
STRADE = {
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "living_street",
    "pedestrian",
    "service",
    "road",
    "track",
}
PASSO_M = 40  # un punto ogni 40 m lungo le strade


class Indice(osmium.SimpleHandler):
    def __init__(self, db):
        super().__init__()
        self.db = db
        self.strade, self.comuni = {}, {}
        self.civici, self.lungo = [], []
        self.conta = {"civici": 0, "strade": 0}

    def _id(self, tabella, cache, nome):
        if nome not in cache:
            cache[nome] = self.db.execute(
                f"INSERT INTO {tabella} (nome) VALUES (?)",  # noqa: S608 (solo "strade" o "comuni")
                (nome,),
            ).lastrowid
        return cache[nome]

    def _civico(self, tags, lat, lon):
        numero = tags.get("addr:housenumber")
        via = tags.get("addr:street") or tags.get("addr:place")
        if not numero or not via:
            return
        comune = tags.get("addr:city") or tags.get("addr:municipality")
        self.civici.append(
            (
                self._id("strade", self.strade, via[:120]),
                numero[:20],
                self._id("comuni", self.comuni, comune[:80]) if comune else None,
                lat,
                lon,
            )
        )
        self.conta["civici"] += 1
        if len(self.civici) >= 50_000:
            self.scrivi()

    def node(self, n):
        if "addr:housenumber" in n.tags and n.location.valid():
            self._civico(n.tags, n.location.lat, n.location.lon)

    def way(self, w):
        punti = [(nd.lat, nd.lon) for nd in w.nodes if nd.location.valid()]
        if not punti:
            return
        if "addr:housenumber" in w.tags:
            # Edificio o area con il civico: il centro dei suoi vertici basta.
            lat = sum(p[0] for p in punti) / len(punti)
            lon = sum(p[1] for p in punti) / len(punti)
            self._civico(w.tags, lat, lon)
        nome = w.tags.get("name")
        if nome and w.tags.get("highway") in STRADE:
            strada = self._id("strade", self.strade, nome[:120])
            ultimo = None
            for i, (lat, lon) in enumerate(punti):
                if ultimo is None or i == len(punti) - 1 or metri(*ultimo, lat, lon) >= PASSO_M:
                    self.lungo.append((strada, None, None, lat, lon))
                    ultimo = (lat, lon)
                    self.conta["strade"] += 1
            if len(self.lungo) >= 50_000:
                self.scrivi()

    def scrivi(self):
        for righe, rtree in ((self.civici, "pos_civici"), (self.lungo, "pos_strade")):
            for strada, civico, comune, lat, lon in righe:
                pid = self.db.execute(
                    "INSERT INTO punti (strada, civico, comune, lat, lon) VALUES (?, ?, ?, ?, ?)",
                    (strada, civico, comune, lat, lon),
                ).lastrowid
                self.db.execute(
                    f"INSERT INTO {rtree} VALUES (?, ?, ?, ?, ?)",  # noqa: S608 (costante)
                    (pid, lat, lat, lon, lon),
                )
            righe.clear()


def main():
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("pbf", help="estratto OSM (meglio già filtrato con osmium tags-filter)")
    a.add_argument("uscita", help="file SQLite da creare")
    args = a.parse_args()
    temporaneo = args.uscita + ".parziale"
    if os.path.exists(temporaneo):
        os.remove(temporaneo)
    db = sqlite3.connect(temporaneo)
    db.execute("PRAGMA journal_mode = OFF")
    db.execute("PRAGMA synchronous = OFF")
    db.executescript(SCHEMA)
    indice = Indice(db)
    indice.apply_file(args.pbf, locations=True, idx="flex_mem")
    indice.scrivi()
    for chiave, valore in (
        ("fonte", os.path.basename(args.pbf)),
        ("costruito", datetime.date.today().isoformat()),
        ("licenza", "ODbL 1.0 — © OpenStreetMap contributors"),
        ("civici", str(indice.conta["civici"])),
        ("punti_strade", str(indice.conta["strade"])),
    ):
        db.execute("INSERT OR REPLACE INTO info VALUES (?, ?)", (chiave, valore))
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(temporaneo, args.uscita)
    print(
        f"{args.uscita}: {indice.conta['civici']} civici, {indice.conta['strade']} punti di strade"
    )


if __name__ == "__main__":
    main()
