# Privacy — eduwisp-family

Documento vivo: va aggiornato a ogni modifica che riguarda dati personali. Decisioni: [ADR-0014](https://eduwisp.org/docs/decisioni/0014-family-control-facoltativo-multipiattaforma/), [ADR-0024](https://eduwisp.org/docs/decisioni/0024-controllo-familiare-completo/). **Prototipo: solo dati fittizi.** Prima dell'uso reale servono DPIA, parere legale sul titolare del trattamento e informativa per il figlio.

## Dominio separato dalla scuola

Nessun legame con studenti, classi, tablet o personale dell'istituto: il figlio lo crea il genitore. **La scuola non vede mai posizione, mappe, uso del telefono né gli altri dati del controllo familiare**: sono uno strumento di sicurezza dei genitori. In concreto:

- nessun ruolo della scuola ha accesso all'API dei familiari, e il «vedi come» dell'amministratore non vale qui;
- nessun dato del controllo familiare compare nell'amministrazione di Django, neanche per chi amministra la piattaforma;
- nginx non registra le tessere della mappa (rivelerebbero la zona) né le richieste dei telefoni dei figli;
- **verifica in due passaggi obbligatoria** (TOTP, ADR-0025) per i familiari: con la sola password non si vede il figlio;
- la posizione è **cifrata** nel database (AES-256-GCM, chiave fuori dal database): una copia del database non dice dove si trova il figlio;
- l'**indirizzo** (via e numero civico) si ricava sul server stesso da un indice OpenStreetMap locale: **le coordinate non vengono mai mandate a servizi esterni** di geocodifica, e l'indirizzo non si salva (si calcola quando il familiare guarda);
- si registra **chi ha visto la posizione e quando**, senza coordinate: lo vedono i familiari, si cancella dopo 90 giorni;
- in produzione il server è un'**istanza separata** e il ruolo Ansible rifiuta di installarlo con la scuola; la demo, con soli dati fittizi, usa la stessa installazione.

## Dati trattati

| Dato | Finalità | Conservazione | Chi vi accede |
|---|---|---|---|
| Nome del figlio (scelto dal genitore) e data di nascita facoltativa | Riconoscere il figlio; la data serve solo per la maggiore età | Finché il familiare non lo elimina | Familiari collegati |
| Familiari collegati (account) | Chi gestisce le regole | Come sopra | Familiari collegati e il figlio (nomi nella notifica) |
| Inviti per l'altro genitore (impronta del codice, chi l'ha creato e usato) | Aggiungere il secondo genitore | 24 ore, poi cancellati entro un giorno | Nessuno (solo verifica del codice) |
| Telefono del figlio: modello, versione dell'app, impronta della credenziale, ultimo contatto, stato delle protezioni | Funzionamento e avvisi se il controllo viene disattivato | Finché il telefono è collegato | Familiari collegati |
| Registro degli accessi alla posizione (chi, quando; niente coordinate) | Trasparenza tra familiari, rispetto del GDPR | 90 giorni | Familiari collegati |
| **Ultima posizione** (latitudine, longitudine, precisione, ora), **cifrata** | Vedere dove si trova ora il figlio | **Solo l'ultima, sovrascritta**; cancellata se il familiare la spegne per quel dispositivo (sui tablet parte spenta) o se il maggiorenne revoca il consenso | Familiari collegati e il figlio sul suo telefono |
| Tempo d'uso per app e per giorno | Limiti di tempo e riepilogo, visibile anche al figlio; il totale di oggi per app passa agli altri suoi dispositivi collegati | **30 giorni**, poi cancellato | Familiari collegati e il figlio |
| PIN del genitore: solo l'impronta (PBKDF2, 600.000 giri), **cifrata** | Proteggere l'app sui dispositivi del figlio | Finché il figlio esiste | Nessuno; passa solo ai dispositivi del figlio |
| Luoghi salvati dal familiare (nome, coordinate, raggio), **cifrati** | Leggere «è a casa» invece di un punto sulla mappa | Finché il familiare non li toglie; **nessun registro delle visite** | Familiari collegati; il figlio vede i nomi |
| Rubrica di famiglia: numeri che i figli possono sempre chiamare (nome e numero di un'altra persona), **cifrati**; valgono per tutti i figli di quel familiare | Lasciar partire quelle chiamate quando le altre sono bloccate | Finché il familiare non li toglie; **nessun registro delle chiamate** | Familiari collegati e figlio |
| App installate con un'icona (nome del pacchetto e nome), **cifrate** | Decidere app per app cosa consentire | **Solo l'elenco attuale**, sovrascritto; cancellato con il telefono | Familiari collegati |
| Regole, blocchi temporanei, richieste di tempo extra con nota | Applicare le regole | Finché il figlio esiste | Familiari collegati e il figlio |
| Filtro web: categorie cambiate dal genitore e siti consentiti o bloccati, **cifrati** (ADR-0042) | Applicare il filtro scelto per l'età | Finché il figlio esiste | Familiari collegati e il figlio |
| **Tentativi di aprire un sito bloccato**: solo il nome del sito e la categoria, **cifrati**; mai l'indirizzo della pagina né il resto della navigazione | Avvisare il genitore e fare il riepilogo | **30 giorni**, poi cancellati | Familiari collegati |
| Richieste del figlio di aprire un sito (sito e nota), **cifrate** | Decidere se consentirlo | **30 giorni** | Familiari collegati e il figlio |
| Avvisi (protezione disattivata, telefono silenzioso, richiesta di disinstallare) | Proteggere il controllo scelto dal genitore | Finché il familiare non li cancella | Familiari collegati |

**Mai raccolti** (RC-005): messaggi, chat, email, contenuti, cronologia dei siti, tasti premuti, schermate, chiamate, storico delle posizioni.

**Dai 18 anni** il ragazzo decide sulla posizione dal suo telefono e può togliere l'app; non partono più avvisi di protezione. Il filtro web si spegne, a meno che non sia lui a tenerlo, e i suoi tentativi non arrivano più ai familiari.

Il **filtro web** lavora sul dispositivo del figlio: il server non riceve la cronologia della navigazione, solo i tentativi bloccati. Le liste per categoria sono quelle dell'Università di Tolosa (UT1, CC BY-SA 4.0); quella di pubblicità e tracciamento è HaGeZi Multi LIGHT (GPL-3.0). Per la pubblicità il server non riceve nemmeno i tentativi bloccati: il blocco riduce i dati che i terzi raccolgono sul minore e non ne aggiunge a EduWISP.

---

🇬🇧 *Separate from the school domain; prototype with fictitious data only. Stored: child's name and optional birth date, linked family members, device technical data and protection status, **only the latest location (overwritten, no history)**, per-app daily usage kept 30 days, rules, extra-time requests, alerts. Never collected: messages, browsing history, keystrokes, screenshots, calls, location history. From age 18 the young person decides on location and can remove the app.*
