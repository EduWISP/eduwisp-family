# Family Control — documentazione per sviluppatori

🇬🇧 *English summary at the end.*

## Installazione nel progetto

```python
INSTALLED_APPS += ["rest_framework", "eduwisp_api", "eduwisp_family"]
urlpatterns += [path("", include("eduwisp_family.urls"))]
```

Comando periodico, ogni 10 minuti circa: `python manage.py family_controlli` (avvisi per i telefoni che non comunicano da 30 minuti, cancellazione dell'uso più vecchio di 30 giorni, dei tentativi bloccati del filtro web e dei codici scaduti; avviso quando il figlio cambia fascia d'età e riepilogo giornaliero dei siti bloccati).

Filtro web (ADR-0042), una volta alla settimana: `python manage.py family_liste_web` scarica le liste UT1 (CC BY-SA 4.0, circa 100 MB) e prepara i filtri in `EDUWISP_FAMILY_WEB_LISTS_DIR` (predefinita `/var/lib/eduwisp/liste-web`); `--archivio` usa un `blacklists.tar.gz` già scaricato. La categoria «pubblicità e tracciamento» viene da HaGeZi Multi LIGHT (GPL-3.0, `filtro_web.FONTI_TESTO`); `--testo pubblicita=FILE` usa una lista già scaricata. Se una lista di testo non si scarica, le altre si preparano lo stesso. La fonte si cambia con `EDUWISP_FAMILY_WEB_LISTS_URL` (solo `https://`).

## API `/api/family/v1/`

Risposte JSON in italiano, `Cache-Control: no-store`. Errori: `{"errore": "…"}` con 400, 401, 403 o 404. Un familiare vede solo i figli che gestisce: per gli altri la risposta è sempre 404.

### Telefono del figlio

Credenziale `Authorization: Bearer <telefono>.<segreto>`, ottenuta con il codice di collegamento.

| Metodo e percorso | Corpo | Risposta |
|---|---|---|
| `POST telefono/collega` | `codice`, `modello`, `versione`, `tipo` (`phone` o `tablet`) | 201: `telefono`, `token` (una sola volta), `figlio` |
| `GET telefono/regole` | — | regole da applicare (vedi sotto) |
| `GET telefono/novita` | — | `versione` delle regole e `dal_vivo` (secondi): richiesta leggera e frequente |
| `POST telefono/stato` | `posizione` (`lat`, `lon`, `precisione`), `uso` (`pacchetto`, `nome`, `secondi` di oggi), `app` (facoltativo: elenco attuale delle app installate, `pacchetto` e `nome`), `protezioni` (`admin`, `accessibility`, `location`, `usage_access`, `notification`: sì/no), `versione` | regole aggiornate |
| `POST telefono/tempo-extra` | `minuti` (1–240), `nota`; `pacchetto` e `nome` per una sola app | 201 |
| `POST telefono/rimozione` | — | regole; avviso ai familiari |
| `POST telefono/consenso-posizione` | `consenso` | solo dai 18 anni, altrimenti 403 |
| `GET telefono/filtro-web/liste/<categoria>` | `If-None-Match` facoltativo | filtro di Bloom della categoria (`application/octet-stream`, `ETag` = versione), 304 se invariato, 404 se non c'è |
| `POST telefono/filtro-web/bloccato` | `sito` (solo il nome), `categoria` (una di `filtro_web.categorie`, `doh` o `genitore`) | 201: `avviso` (vero se è partito l'avviso: al massimo uno all'ora per sito) |
| `POST telefono/filtro-web/richiesta` | `sito`, `nota` | 201; il familiare decide |
| `POST telefono/filtro-web/da-adulto` | `resta` | solo dai 18 anni: tiene il filtro (adulti, azzardo), altrimenti 403 |

Regole: `versione`, `figlio`, `familiari`, `limite_giornaliero`, `tempo_extra_oggi`, `notte_dalle`, `notte_fino`, `app_bloccate`, `solo_scelte`, `app_scelte`, `limiti_app`, `sempre_consentite`, `pausa_fino`, `posizione` (se inviarla), `maggiorenne`, `consenso_posizione`, `rimozione_consentita`, `giorno`, `tempo_extra_app`, `limite_dispositivo`, `uso_altri`.

`uso_altri` sono i secondi di oggi sugli altri dispositivi del figlio: il limite giornaliero vale sul totale. `tempo_extra_app` è `{app: [{"da": secondi, "minuti": n}]}`: quei minuti partono da `da` secondi di uso, valgono anche a tempo finito e non contano nel totale e aprono a tempo anche un'app bloccata; notte e pausa restano. Extra e uso valgono solo per `giorno`.

La posizione si invia solo se `posizione` è vero: sul server resta soltanto l'ultima.

`filtro_web` (ADR-0042): `attivo`, `fascia` (`fino_13`, `14_15`, `16_17`, `adulto`), `categorie` bloccate e `nomi_categorie`, `consentiti` e `bloccati` (nomi di sito: valgono anche per i sottodomini; `consentiti` comincia sempre con i siti di aiuto di `filtro_web.SITI_DI_AIUTO` e vince sulle liste, `bloccati` blocca con categoria `genitore`), `liste` (`{categoria: {versione, bit, funzioni, nomi, byte}}`, compreso `doh`), `ricerca_sicura` (`[{nomi, verso}]`: rispondere con l'indirizzo di `verso`), `doh_spento` (nomi a cui rispondere «inesistente»). Il dispositivo controlla il nome e i domini da cui dipende; il formato del filtro di Bloom è descritto in `eduwisp_family/filtro_web.py` e il test `test_bloom_senza_falsi_negativi_e_formato_fisso` ha un vettore di prova. La protezione `web_filter` dice se il filtro è acceso.

### Familiari

Token dell'app EduWISP Famiglia (`eduwisp-api`); l'account in sola lettura della demo non può modificare. Serve la **verifica in due passaggi** attiva (ADR-0025): senza, la risposta è 403 con `codice: totp_richiesto` (esclusi gli account in sola lettura degli ambienti di prova). La scheda del figlio riporta `accessi_posizione` (chi ha visto la posizione e quando, ultime 20 righe).

`GET app-figlio` (ADR-0039): `disponibile`; se vero anche `componente`, `download_url` e `signature_checksum` per il QR della prima accensione, che rende l'app del figlio device owner. Si configura con `EDUWISP_FAMILY_CHILD_APP = {"download_url": "https://…/eduwisp-controllo-familiare.apk", "signature_checksum": "<SHA-256 del certificato in base64url>"}`.

La posizione si salva cifrata (`LastLocation.scrivi` / `leggi`, chiavi `EDUWISP_CIPHER_KEYS` di eduwisp-users).

| Metodo e percorso | Uso |
|---|---|
| `GET figli` · `POST figli` (`nome`, `data_nascita`) | elenco e creazione |
| `GET figli/<id>` | telefoni con posizione e protezioni, regole, uso degli ultimi 7 giorni, richieste, avvisi |
| `POST figli/<id>/codice` | codice di collegamento, valido 15 minuti |
| `PUT figli/<id>/regole` | aggiorna solo i campi presenti |
| `POST figli/<id>/app-nuova` (`pacchetto`, `minuti`: null libera, 0 bloccata) | decide un'app nuova; il telefono blocca quelle fuori da `app_approvate` |
| `POST figli/<id>/luoghi` (`nome`, `lat`, `lon`, `raggio`) · `DELETE luoghi/<id>` | luoghi salvati, al massimo 20 |
| `POST figli/<id>/numeri` (`nome`, `numero`) · `DELETE numeri/<id>` | chi il figlio può sempre chiamare, al massimo 50; `blocca_chiamate` nelle regole. Lo stato `chiamate` di ogni dispositivo è `ready`, `missing` o `unsupported` |
| `PUT figli/<id>/pin` (`impronta`: `v2:<giri>:<sale>:<hash>`) | PIN del genitore, mai in chiaro; i dispositivi lo ricevono in `pin` |
| `POST figli/<id>/pausa` (`minuti`, 0 la toglie) | blocco temporaneo, al massimo 24 ore |
| `POST figli/<id>/avvisi-letti` | segna gli avvisi come letti |
| `GET figli/<id>/filtro-web` · `PUT` (`categorie`: `{categoria: vero per bloccarla}`, `consentiti`, `bloccati`: al massimo 500 siti) | filtro web: fascia, categorie (`bloccata`, `di_base`), siti, ultimi 50 tentativi, richieste; dai 18 anni `PUT` dà 400 |
| `POST filtro-web/richieste/<id>` (`approva`) | decide una richiesta di aprire un sito; se approvata, il sito diventa consentito |
| `POST figli/<id>/invito` | codice per l'altro genitore, valido 24 ore e una sola volta |
| `POST inviti/accetta` (`codice`) | l'altro genitore segue il figlio; gli altri familiari ricevono l'avviso `guardian` |
| `POST figli/<id>/esci` | il familiare smette di seguire il figlio; se era l'ultimo, figlio e dati si cancellano (`figlio_cancellato`) |
| `POST figli/<id>/tempo-extra` (`minuti`, `pacchetto`, `nome`) | concede tempo extra per oggi; senza `pacchetto` vale per tutte le app |
| `POST tempo-extra/<id>` (`approva`) | decide una richiesta |
| `POST telefoni/<id>/rimozione` | consente di disinstallare l'app dal telefono del figlio |
| `POST telefoni/<id>/segui` | posizione in tempo reale per 5 minuti (400 se spenta) |
| `PUT telefoni/<id>` (`posizione`, `limite_giornaliero`) | impostazioni di un solo dispositivo; spegnendo la posizione, l'ultima si cancella |
| `DELETE telefoni/<id>` | toglie il telefono dall'elenco: credenziale, posizione e uso cancellati |

## Prove

```sh
pip install -e ".[test]"
pytest -q
```

---

🇬🇧 *Django app `eduwisp_family`, API under `/api/family/v1/`: `telefono/*` for the child's phone (credential from a one-time pairing code), the rest for family members with the EduWISP Family app token. Periodic command `family_controlli` (silent-phone alerts, web-filter age-band alerts and daily summary, purge of old usage, codes and blocked-site attempts); `family_liste_web` downloads the UT1 lists (plus HaGeZi Light, GPL-3.0, for the silent ads-and-tracking category) and builds per-category Bloom filters (ADR-0042). Only the latest location is stored; usage is kept 30 days.*
