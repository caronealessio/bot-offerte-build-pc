# Bot annunci SSD — contesto per Claude Code

Rispondi sempre in **italiano**, in modo conciso. Alessio non scrive codice per questo progetto: il codice lo scrivi tu, lui approva e testa.
Ambiente: Windows 11, PowerShell, repo in `C:\Workspace\bot-offerte-build-pc`. Installati con winget: Git, Python 3.12 (`%LOCALAPPDATA%\Programs\Python\Python312\python.exe`, non sempre nel PATH dei terminali aperti prima), GitHub CLI (`C:\Program Files\GitHub CLI\gh.exe`, autenticata).

## Cos'è
È un bot Python che cerca **SSD nuovi e usati sotto un prezzo target** e manda avvisi su Telegram. **Dal 21/12/2026 cerca solo SSD**: tutto il codice di iPhone, GPU, CPU e RAM è stato rimosso (resta nella storia di git, commit fino a `dc54ba2`). **Ogni annuncio sotto target viene verificato dall'IA** (Claude Haiku 5.5: testo e foto) prima dell'avviso, sempre: senza IA non parte nessun avviso.
**Gira su GitHub Actions** (repo pubblico `caronealessio/bot-offerte-build-pc`, minuti gratuiti illimitati): `.github/workflows/bot.yml`, avviato **ogni 10 min da cron-job.org** (dal 22/12/2026) con l'API `workflow_dispatch` (token GitHub fine-grained solo "Actions: scrittura" su questo repo, gestito da Alessio su cron-job.org); il cron `schedule` di GitHub è stato tolto perché saltava quasi tutti i giri (2 su ~100 in 16 ore). Anche avvio manuale (`modalita`: `normale` | `prova` = dry-run senza salvare lo stato | `test-telegram`). Secrets: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, `ANTHROPIC_API_KEY` (obbligatori), `EBAY_CLIENT_ID/SECRET` (facoltativi).
**Stato** (`data/stato.json`) nella **cache di Actions**: si ripristina l'ultima copia (`restore-keys: stato-`) e se ne salva una nuova per giro (`stato-<run_id>-<attempt>`); il workflow cancella le copie oltre le 5 più recenti. Non va nel repository (pubblico). Senza `schedule` non c'è più il rischio che GitHub disattivi il workflow dopo 60 giorni: il passo "Tieni attivo" è stato tolto. Se il token di cron-job.org scade, i giri si fermano: cron-job.org avvisa via email.
Trovaprezzi è stato tolto: blocca gli IP di GitHub (403/DataDome). Il PC di casa non serve più: l'attività `Bot annunci PC` dell'Utilità di pianificazione è da disattivare; `esegui-bot.ps1` resta per prove locali (legge `.env`).

## Struttura (attenzione: il codice è nella SOTTOCARTELLA `bot-annunci-pc/`)
```
esegui-bot.ps1                  # lanciatore locale (prove), accetta --dry-run
.env / .env.example             # chiavi per le prove locali (ignorato da git)
.github/workflows/bot.yml       # solo workflow_dispatch (cron-job.org ogni 10 min + manuale); stato nella cache di Actions
bot-annunci-pc/
  config.yaml                   # prodotti (id, tipo nvme|sata, tb, target), ricerche usato/nuovo, regole, ia, negozi_esclusi, scarta_se_contiene
  GUIDA.md / README.md          # guida per Alessio
  bot/main.py                   # Esecuzione: raccogli() → valuta() → avvisa(); controlla_fonti(), riepilogo()
  bot/matching.py               # filtro gratuito sul titolo: candidati() (parola SSD, capienza 1/2 TB unica, ESCLUSIONI: esterni, box, PC, HDD, lotti, 2230/2242...), tipi_possibili()
  bot/antitruffa.py             # senza rete: modello_falso(), vestiti_bambini(), valuta_profilo() (regole 1-4), valuta()
  bot/ia.py                     # Verifica (Pydantic, output strutturato, effort low, max 6 foto) + classifica(): regole finali indipendenti dal prezzo
  bot/prezzi.py                 # costo() (Vinted: + commissione + spedizione; Wallapop: + sped. 4 € IT/8 € estero + protezione 5% min 1 €, stime), fascia(), etichetta()
  bot/storico.py                # Stato: visti, verifiche, errori, meta, settimana; VERSIONE_DATI=3 (i dati vecchi si azzerano)
  bot/common.py                 # Annuncio, euro(), Http (curl_cffi impersonate="chrome", 1 ritentativo su 403)
  bot/telegram.py               # sendMessage HTML; --dry-run stampa invece di inviare
  bot/sources/subito.py         # __NEXT_DATA__; fascia di prezzo con &ps=/&pe= (senza, i risultati sono PC interi)
  bot/sources/vinted.py         # /catalog (Next.js) con price_from/price_to; dettagli() legge descrizione, foto, spedizione (prima dell'IA); profilo() legge /member/<id> (utente, initialWardrobeItems, categorie con code/itemCount)
  bot/sources/wallapop.py       # API pubblica api.wallapop.com/api/v3/search (IT + ES spedibili), min/max_sale_price, 10 pagine (meta.next_page); dai server GitHub spesso 403
  bot/sources/idealo.py         # NUOVO: /risultati.html, JSON base64; ogni risultato → Annuncio fonte "Idealo"; characteristics → descrizione
  bot/sources/ebay.py           # API Browse ufficiale (facoltativa)
  statistiche.py                # dashboard: legge i log dei giri con gh (cache data/log_giri/) e scrive data/dashboard/*.json
  tests/test_bot.py             # test offline: python tests\test_bot.py
```
Comandi (da `bot-annunci-pc/`): `pip install -r requirements.txt` · `python tests\test_bot.py` · `python -m bot.main --dry-run` · `python -m bot.main --test-telegram`
In locale il `--dry-run` modifica `data/stato.json` (che in locale non serve più a nulla). Su GitHub usa la modalità `prova`.

## Regole decise con Alessio (21/12/2026, non cambiarle senza chiedere)
- **Target** (spedizione inclusa, valgono per nuovo e usato): M.2 NVMe 2TB **150 €**, NVMe 1TB **70 €**, SATA 2,5" 2TB **100 €**, SATA 1TB **50 €**. Si avvisa per qualsiasi annuncio confermato dall'IA con costo ≤ target.
- **Solo M.2 NVMe 2280** (scartati M.2 SATA e 2230/2242/22110) e **SATA 2,5"**. Niente esterni, mSATA, HDD, lotti/più capienze.
- **Salute**: se indicata (testo o screenshot CrystalDiskInfo) e sotto **90%** → scartato; se non indicata passa.
- **IA sempre**: senza chiave o con API in errore nessun avviso; l'annuncio non viene segnato come visto e si riprova al giro dopo (max 40 verifiche/giro; dopo 2 errori di fila l'IA si salta per il giro). Fonte "IA (Claude)" nella salute fonti: dopo 3 giri falliti arriva ⚠️.
- Campi della `Verifica` in ordine voluto: prima `osservazioni`, poi `ssd_singolo`, tipo… `probabile_falso`, `problemi`. Con i campi decisionali in testa Haiku (effort low) era incoerente (accettava un adattatore Dell descritto come "non è un SSD", e un "Acos 2TB" a 36 €).
- Tipo "non_chiaro" (l'IA non capisce se NVMe o SATA): vale il target più basso della capienza (SATA), nota "chiedi al venditore".
- Verifica IA salvata per annuncio (stato `verifiche`, senza prezzo): un ribasso ≥5% riavvisa ("📉 Ribassato") senza pagare di nuovo l'IA.
- Etichette: 🎯 sotto target · 🔴 POSSIBILE TRUFFA sotto il 50% del target (si avvisa comunque). Sotto il 20% del target l'annuncio è ignorato.
- **Solo annunci acquistabili sulla piattaforma** (21/12/2026): Subito solo TuttoSubito (`shp=true` + `/item_shippable`), Wallapop solo spedibili (`is_shippable=true` + `shipping`), Vinted lo è sempre. Niente "solo ritiro".
- Idealo: negozi esclusi AliExpress, Temu, Wish, Joom (capienze false); letto ogni ora.
- Formato avvisi: etichetta · prodotto · fonte, 📌 titolo, 👉 link, 💰 prezzo, 🤖 nota IA (marca/modello, salute, condizione), 🚚 venditore/spedizione.
- Primo giro: massimo 3 avvisi per prodotto; poi 8. Riepilogo il lunedì (annunci letti, verifiche, avvisi della settimana). Avviso se una fonte fallisce 3 esecuzioni di fila.
- `fonti_senza_avvisi` in config.yaml (24/12/2026): **Wallapop** niente messaggi "non risponde"/"tornato a funzionare" (da GitHub risponde sempre 403, da casa funziona). Viene comunque cercato; errore solo nel log.
- **Anti-truffa** (29/12/2026, sezione `antitruffa` di config.yaml; `riferimento_nuovo` per prodotto = mediana Idealo del 29/12: 370/190/310/190 €). Schema: profilo Vinted con 0 recensioni, 1-3 vestiti per bambini, SSD sottocosto (es. SN850X 2TB a 126,70 €).
  - Modelli inesistenti ("980 EVO", "990 EVO" 4TB ma non Plus, "1080 PRO", con o senza spazi): scartati per tutte le fonti, prima dell'IA (titolo+descrizione) e dopo (marca/modello letto dall'IA).
  - Profilo Vinted letto solo per annunci già confermati dall'IA e sotto target, cache 24 h nello stato (`venditori`). Regola 1 = scarto senza avviso (0 recensioni + vestiti bambini + ≤5 articoli + prezzo con commissione <50% del nuovo): eccezione voluta a "sotto il 50% si avvisa sempre". Regola 2 = riga "🔴 Profilo sospetto" (0 recensioni + ≥2 segnali). Regola 3: con ≥10 recensioni e ≥4,5 i vestiti per bambini non contano. Profilo illeggibile → "⚠️ Venditore non verificato".
  - Vestiti per bambini: prima le categorie del guardaroba (`GIRLS_NEW`, `BOYS_NEW`), poi taglia ("N mesi/anni", 50-164 cm, solo sul campo taglia) e parole nel titolo; "robe" da sola non basta.
  - IA: marca o modello mancante → riga "⚠️ Modello non indicato: chiedi foto dell'etichetta" (`ia.AVVISO_MODELLO` nella nota).
  - Log `SCARTO <tipo> · link · venditore · motivo`; riepilogo del lunedì con "🚫 Scartati" per motivo (settimana: `scartati_profilo_sospetto`, `scartati_modello_falso`, `scartati_ia`).
- Prezzi di mercato a dicembre 2026 molto sopra i target (2TB NVMe nuovo 255-440 €, 1TB NVMe usato 115-150 €): avvisi rari, è voluto.
- Costo IA: circa 0,1 centesimi per annuncio; primo giro ~25 verifiche. Credito prepagato con limite mensile 5 USD (impostato da Alessio).

## Dashboard statistiche (24/12/2026)
Artifact "Bot annunci SSD — statistiche" (slug `f1ef2a89-059a-4ece-916f-fd7f75766d8f`, tipo Data): token IA per giorno, verifiche, avvisi, annunci letti, fonti, elenco verifiche.
Dati = file JSON caricati come asset (giorni, giri, verifiche, fonti) generati da `python statistiche.py`; per aggiornarla si rigenera e si ricaricano i file.
Ogni verifica IA stampa anche `  link <chiave>: <url>`; ogni giro stampa nel log una riga `STAT {json}` (raccolti, candidati, sotto target, avvisi, verifiche, token_in/out, fonti KO): i token esistono solo dai giri dopo il 24/12.

## PC di Alessio
AM4, B450M micro-ATX (slot M.2 NVMe, PCIe 3.0: un Gen4 va a velocità Gen3), case Q300L, alimentatore 750W.

## Regole operative
- Prima di ogni commit esegui i test. Messaggi di commit in italiano.
- **Non chiedere né scrivere mai token in file o commit**: il `.env` e i Secrets li gestisce Alessio.
- Scraping educato: pause ≥1,5 s, niente login né bypass di CAPTCHA, solo pagine pubbliche e API ufficiali.
- GitHub CLI: `gh workflow run bot.yml -f modalita=prova`, `gh run watch`, `gh run view --log`.
