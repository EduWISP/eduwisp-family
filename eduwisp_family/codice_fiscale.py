# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Michele Salerno e i contributori di EduWISP
"""Controllo del codice fiscale delle persone fisiche (DM 23/12/1976, DPR 605/1973).

Verifica la forma, il carattere di controllo e la coerenza con cognome, nome e data di
nascita, omocodie comprese. Il sesso non si chiede: il giorno vale sia così com'è (uomo) sia
più 40 (donna). Il comune di nascita si controlla solo nella forma (lettera e tre cifre): la
tabella dei codici catastali non è inclusa. Nessun servizio esterno.
"""

import re
import unicodedata
from datetime import date

from django.utils.translation import gettext_noop

MESI = "ABCDEHLMPRST"
OMOCODIA = "LMNPQRSTUV"  # sostituti di 0..9
POSIZIONI_NUMERICHE = (6, 7, 9, 10, 12, 13, 14)
FORMA = re.compile(
    r"^[A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z]$"
)
DISPARI = {
    **dict(zip("0123456789", (1, 0, 5, 7, 9, 13, 15, 17, 19, 21), strict=True)),
    **dict(
        zip(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            (
                1,
                0,
                5,
                7,
                9,
                13,
                15,
                17,
                19,
                21,
                2,
                4,
                18,
                20,
                11,
                3,
                6,
                8,
                12,
                14,
                16,
                10,
                22,
                25,
                24,
                23,
            ),
            strict=True,
        )
    ),
}


class CodiceNonValido(ValueError):
    """Il messaggio è una frase per la persona, da tradurre con gettext quando si mostra."""


def normalizza(codice: str) -> str:
    return re.sub(r"\s+", "", codice or "").upper()


def carattere_di_controllo(primi15: str) -> str:
    somma = 0
    for i, c in enumerate(primi15):
        if i % 2 == 0:  # posizioni dispari contando da 1
            somma += DISPARI[c]
        else:
            somma += int(c) if c.isdigit() else ord(c) - 65
    return chr(65 + somma % 26)


def _senza_omocodia(codice: str) -> str:
    c = list(codice)
    for i in POSIZIONI_NUMERICHE:
        if c[i] in OMOCODIA:
            c[i] = str(OMOCODIA.index(c[i]))
    return "".join(c)


def _lettere(testo: str) -> str:
    t = unicodedata.normalize("NFD", testo or "")
    return "".join(ch for ch in t.upper() if "A" <= ch <= "Z")


def _consonanti_vocali(testo):
    lettere = _lettere(testo)
    vocali = [c for c in lettere if c in "AEIOU"]
    consonanti = [c for c in lettere if c not in "AEIOU"]
    return consonanti, vocali


def codice_cognome(cognome: str) -> str:
    c, v = _consonanti_vocali(cognome)
    return ("".join(c + v) + "XXX")[:3]


def codice_nome(nome: str) -> str:
    c, v = _consonanti_vocali(nome)
    if len(c) >= 4:
        return c[0] + c[2] + c[3]
    return ("".join(c + v) + "XXX")[:3]


def codice_luogo(codice: str) -> str:
    """Il codice catastale del luogo di nascita (lettera e tre cifre), senza omocodie."""
    return _senza_omocodia(normalizza(codice))[11:15]


def controlla(
    codice: str, *, nome: str = "", cognome: str = "", nascita: date | None = None
) -> str:
    """Restituisce il codice normalizzato o solleva ``CodiceNonValido``."""
    cf = normalizza(codice)
    if len(cf) != 16 or not FORMA.match(cf):
        raise CodiceNonValido(
            gettext_noop(
                "Il codice fiscale deve avere 16 caratteri: controlla di averlo scritto bene."
            )
        )
    if carattere_di_controllo(cf[:15]) != cf[15]:
        raise CodiceNonValido(
            gettext_noop("Il codice fiscale non è valido: controlla di averlo scritto bene.")
        )
    if cognome and cf[0:3] != codice_cognome(cognome):
        raise CodiceNonValido(gettext_noop("Il codice fiscale non corrisponde al cognome."))
    if nome and cf[3:6] != codice_nome(nome):
        raise CodiceNonValido(gettext_noop("Il codice fiscale non corrisponde al nome."))
    if nascita is not None:
        base = _senza_omocodia(cf)
        anno, mese, giorno = int(base[6:8]), base[8], int(base[9:11])
        if (
            anno != nascita.year % 100
            or MESI.index(mese) + 1 != nascita.month
            or giorno not in (nascita.day, nascita.day + 40)
        ):
            raise CodiceNonValido(
                gettext_noop("Il codice fiscale non corrisponde alla data di nascita.")
            )
    return cf
