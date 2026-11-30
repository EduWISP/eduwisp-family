# Changelog — eduwisp-family

## Non rilasciato / Unreleased

- Creazione del repository (fase di progettazione). / *Repository created (design phase).*
- Licenza AGPL-3.0-or-later con termini aggiuntivi (sezione 7), publiccode.yml e controllo DCO. / *AGPL-3.0-or-later licence with additional terms, publiccode.yml and DCO check.*
- Prototipo v0 del server (ADR-0024): figli creati dal genitore, collegamento del telefono del figlio con codice monouso, regole (limite giornaliero e per app, blocco notturno, app bloccate e sempre consentite), blocco temporaneo, **solo l'ultima posizione**, uso giornaliero conservato 30 giorni, richieste di tempo extra, rimozione dell'app solo con il familiare (o dai 18 anni), consenso del maggiorenne alla posizione, avvisi (protezione disattivata, telefono silenzioso, richiesta di disinstallare); API `/api/family/v1/` per il telefono del figlio e per l'app EduWISP Famiglia; comando periodico `family_controlli`. / *v0 server prototype: children, phone pairing, rules, pause, latest location only, usage kept 30 days, extra time, removal only with the parent, alerts.*
- Il familiare può togliere un telefono dall'elenco (`DELETE telefoni/<id>`): credenziale, posizione e uso cancellati. / *Family members can remove a phone from the list.*
