# Changelog — eduwisp-family

## Non rilasciato / Unreleased

- Creazione del repository (fase di progettazione). / *Repository created (design phase).*
- Licenza AGPL-3.0-or-later con termini aggiuntivi (sezione 7), publiccode.yml e controllo DCO. / *AGPL-3.0-or-later licence with additional terms, publiccode.yml and DCO check.*
- Prototipo v0 del server (ADR-0024): figli creati dal genitore, collegamento del telefono del figlio con codice monouso, regole (limite giornaliero e per app, blocco notturno, app bloccate e sempre consentite), blocco temporaneo, **solo l'ultima posizione**, uso giornaliero conservato 30 giorni, richieste di tempo extra, rimozione dell'app solo con il familiare (o dai 18 anni), consenso del maggiorenne alla posizione, avvisi (protezione disattivata, telefono silenzioso, richiesta di disinstallare); API `/api/family/v1/` per il telefono del figlio e per l'app EduWISP Famiglia; comando periodico `family_controlli`. / *v0 server prototype: children, phone pairing, rules, pause, latest location only, usage kept 30 days, extra time, removal only with the parent, alerts.*
- Il familiare può togliere un telefono dall'elenco (`DELETE telefoni/<id>`): credenziale, posizione e uso cancellati. / *Family members can remove a phone from the list.*
- Secondo genitore: codice di invito valido 24 ore e una sola volta, avviso agli altri familiari, nome visibile al figlio; ogni familiare può smettere di seguire il figlio ma non escludere gli altri; uscito l'ultimo, figlio e dati si cancellano. / *Second parent: one-time 24-hour invite code, alert to the other guardians; each guardian can leave but not remove the others.*
- Tolti dall'amministrazione di Django figli, familiari e telefoni: i dati del controllo familiare li vedono solo i familiari, mai la scuola. / *Family control data removed from the Django admin: only family members see them, never the school.*
