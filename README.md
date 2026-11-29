<p align="center"><img src="https://raw.githubusercontent.com/EduWISP/.github/main/branding/eduwisp-mark.svg" alt="EduWISP" height="72"></p>

# eduwisp-family

**Family Control** · *Family Control*

Parental control **open source e gratuito**, **facoltativo e scelto dal genitore**: regole aggiuntive sul tablet della scuola e gestione dei **dispositivi della famiglia** (telefoni e tablet Android, PC Windows e Linux; Apple in programma). Limiti di tempo, fasce orarie, filtro web, app consentite, riepiloghi visibili anche al figlio. Nessuna sorveglianza nascosta. Vedi [ADR-0014](https://eduwisp.org/docs/decisioni/0014-family-control-facoltativo-multipiattaforma/).

> 🧪 **Stato: prototipo v0 del server**, solo dati fittizi ([ADR-0024](https://eduwisp.org/docs/decisioni/0024-controllo-familiare-completo/)): figli creati dal genitore, collegamento del **telefono del figlio** con un codice, limiti di tempo e per app, blocco notturno, app bloccate, **blocco temporaneo**, **posizione attuale** (mai nascosta, nessuno storico), riepilogo d'uso, tempo extra su richiesta, rimozione dell'app solo con il genitore (o dai 18 anni) e avvisi. L'app del telefono del figlio (`eduwisp-family-android`) e la sezione nell'app EduWISP Famiglia sono in arrivo.

🇬🇧 *Optional, parent-chosen, free and open-source parental control for the school tablet and family devices (Android, Windows, Linux; Apple planned). **Status: v0 server prototype** (ADR-0024): child phone pairing, time limits, schedules, blocked apps, pause, current location (never hidden, no history), usage summary, extra time, removal only with the parent, alerts. Fictitious data only. See the [design docs](https://eduwisp.org/docs/en/modules/family-control/).*

## Documentazione / Documentation

- Progettazione / Design: <https://eduwisp.org/docs/moduli/family-control/>
- Mappa dei repository / Repository map: <https://eduwisp.org/docs/architettura/repository/>
- Documentazione del modulo / Module docs: [`docs/user/`](docs/user/) · [`docs/developer/`](docs/developer/)

## Dipendenze / Dependencies

[`eduwisp-users`](https://github.com/EduWISP/eduwisp-users), [`eduwisp-devices`](https://github.com/EduWISP/eduwisp-devices) (gestione dei segreti), [`eduwisp-api`](https://github.com/EduWISP/eduwisp-api) (accesso dei familiari con il token dell'app EduWISP Famiglia)

## Privacy

Dati personali previsti e regole: [PRIVACY.md](PRIVACY.md). Il rispetto della normativa su privacy e minori è un vincolo bloccante ([ADR-0008](https://eduwisp.org/docs/decisioni/0008-conformita-normativa/)).

## Responsabile del modulo / Module owner

Cerchiamo persone che vogliano prendere in carico questo modulo! Proponiti in [Discussions](https://github.com/EduWISP/docs/discussions). / *Want to own this module? Say hi in Discussions.*

## Contribuire / Contributing

Vedi [CONTRIBUTING](https://github.com/EduWISP/.github/blob/main/CONTRIBUTING.md) e il [Codice di condotta](https://github.com/EduWISP/.github/blob/main/CODE_OF_CONDUCT.md). **Mai dati personali reali** di studenti, famiglie o personale.

## Licenza / License

**AGPL-3.0-or-later**, con termini aggiuntivi di attribuzione e tutela del nome (sezione 7): vedi [LICENSE](LICENSE) e [NOTICE.md](NOTICE.md). Chi usa o modifica EduWISP deve sempre indicare «Basato su EduWISP» e non può usare il nome e il logo per versioni modificate. Licenza scelta secondo le [linee guida AgID](https://eduwisp.org/docs/decisioni/0006-licenza/) per il software usato via rete.

*AGPL-3.0-or-later with additional attribution and trademark terms (section 7): see LICENSE and NOTICE.md.*

I contributi richiedono il [DCO](https://github.com/EduWISP/.github/blob/main/CONTRIBUTING.md#dco) (`git commit -s`).
