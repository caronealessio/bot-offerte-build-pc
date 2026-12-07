# Bot annunci PC — contesto per Claude Code

Rispondi sempre in **italiano**, in modo conciso. Alessio non scrive codice per questo progetto: il codice lo scrivi tu, lui approva e testa.
Ambiente: Windows 11, PowerShell, repo in `C:\Workspace\bot-offerte-build-pc`. Installati con winget: Git, Python 3.12 (`%LOCALAPPDATA%\Programs\Python\Python312\python.exe`, non sempre nel PATH dei terminali aperti prima), GitHub CLI (`C:\Program Files\GitHub CLI\gh.exe`, autenticata).

## Cos'è
È un bot Python che cerca annunci usati e nuovi e manda avvisi su Telegram con un'etichetta anti-truffa. **Dal 07/12/2026 cerca solo iPhone** (componenti PC tutti acquistati) e verifica ogni annuncio con l'IA (Claude Haiku 5.5: testo + foto).
**Gira sul PC di Alessio** con l'Utilità di pianificazione: attività `Bot annunci PC`, ogni 10 min (Idealo ogni 2 h, Trovaprezzi ogni 8 h: dal 23/11/2026 blocca l'IP di casa con DataDome/captcha; dopo un 403 il giro salta le altre pagine Trovaprezzi), lancia `esegui-bot.ps1` (log in `logs/`, 14 giorni). Token in `.env` nella radice del repo (ignorato da git, modello in `.env.example`); senza token lo script non parte.
Motivo: Trovaprezzi risponde 403 agli IP di GitHub Actions anche con curl_cffi (Subito invece funziona da GitHub).
Il workflow `.github/workflows/bot.yml` (repo `caronealessio/bot-offerte-build-pc`) è rimasto solo con avvio manuale (`workflow_dispatch`, `modalita`: `normale` | `test-telegram`), senza storico persistente.
Prossimo passo: spostare il bot su un **Raspberry Pi** (Linux, cron ogni 10 min, stesso `.env`).

## Struttura (attenzione: il codice è nella SOTTOCARTELLA `bot-annunci-pc/`)
```
esegui-bot.ps1                  # lanciatore per l'Utilità di pianificazione (accetta --dry-run)
.env / .env.example             # TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, EBAY_*, ANTHROPIC_API_KEY (letti da main.carica_env)
.github/workflows/bot.yml       # solo manuale; defaults.run.working-directory: bot-annunci-pc
bot-annunci-pc/
  config.yaml                   # regole %, filtri negozi, parole da scartare/sospette, target telefoni, sezione `ia:`; attivi solo gli iPhone (GPU/CPU/RAM `attivo: false`)
  requirements.txt              # requests, beautifulsoup4, PyYAML, curl_cffi, tzdata, anthropic
  bot/ia.py                     # verifica iPhone con Claude (`claude-haiku-5-5`, effort low, output strutturato Pydantic `Verifica`): fino a 8 foto scaricate in base64; `decidi()` applica le regole; max 40 verifiche/giro (le altre: `stato.dimentica` → giro dopo); verifiche salvate in stato `verifiche`; errore API → regole sul testo (`prezzi.verifica_testo`) e fonte "IA (Claude)" nella salute fonti
  bot/main.py                   # orchestrazione: nuovo() per Trovaprezzi, usato() per Subito/eBay, riepiloghi, salute fonti
  bot/common.py                 # Annuncio, Offerta, euro(), Http (curl_cffi impersonate="chrome", 1 ritentativo su 403), esclusioni GPU (PC completi, accessori)
  bot/matching.py               # corrisponde() via regex tutti/escludi + esclusioni per tipo + cl_max RAM
  bot/prezzi.py                 # migliore_offerta (scarta offerte <50% della mediana offerte), calcola_riferimenti, valuta_usato
  bot/storico.py                # Stato: visti, storico nuovo, storico usato, avvisi, errori, meta; VERSIONE_DATI per migrazioni
  bot/telegram.py               # sendMessage HTML; --dry-run stampa invece di inviare
  bot/sources/subito.py         # __NEXT_DATA__ → props.pageProps.initialState.items.originalList; prezzo "/price" SENZA punto migliaia ("1000")
  bot/sources/trovaprezzi.py    # li.listing_item ...; 404 = nessuna offerta
  bot/sources/vinted.py         # usato: pagina /catalog (Next.js self.__next_f.push → "productItem"); internazionale (FR/DE/ES); ricerca con `price_from` (= minimo 15% del nuovo) e, per i telefoni, `price_to` (= target più alto, 450): senza fascia di prezzo i 96 risultati erano cover o annunci troppo cari; pagina annuncio letta solo per gli avvisi (recensioni, foto, descrizione, spedizione) → prezzi.segnali_vinted
  bot/sources/wallapop.py       # usato (28/11/2026): API pubblica api.wallapop.com/api/v3/search (header Accept json + X-DeviceOS: 0); mescola annunci IT ed ES (titoli tradotti), ES tenuti solo se spedibili; niente costo di spedizione (0 = non indicata), niente condizione; `order_by=newest` dà 0 risultati → ordinamento predefinito + min/max_sale_price; link it.wallapop.com/item/{web_slug}
  bot/sources/idealo.py         # nuovo (2ª fonte, niente marketplace) + offerte AliExpress: /risultati.html, JSON base64 in initialData['searchResult']
  bot/sources/ebay.py           # API Browse ufficiale (EBAY_CLIENT_ID/SECRET, facoltative)
  tests/test_bot.py             # test offline: python tests\test_bot.py
  data/stato.json               # SOLO LOCALE (ignorato da git): non va più su GitHub
```
Comandi (da `bot-annunci-pc/`): `pip install -r requirements.txt` · `python tests\test_bot.py` · `python -m bot.main --dry-run` · `python -m bot.main --test-telegram`
Il `--dry-run` modifica comunque `data/stato.json`: fai una copia prima e ripristinala dopo.

## Regole di prezzo decise con Alessio (non cambiarle senza chiedere)
- **Budget massimo** (`budget:` in config.yaml, spedizione inclusa): GPU **550 €** (alzato il 26/11/2026, prima 500), CPU 250 €, RAM 180 €. Sopra il budget non si avvisa mai (né usato né nuovo). Sotto il budget le etichette restano decise dalle mediane.
- **CPU e RAM già acquistate** (26/11/2026), **GPU acquistata** (07/12/2026): prodotti con `attivo: false`, il bot li salta (anche nel riepilogo). Le regole GPU qui sotto restano nel codice ma non sono in uso.
- **Telefoni a target** (aggiornato 07/12/2026, `target: telefono:` in config.yaml, spedizione inclusa): iPhone dal 15 in poi (esclusi 16e, 17e e Air), **350 € per nuovo, ricondizionato eccellente e usato**; batteria **100% e mai sostituita** per tutti (`prezzi.BATTERIA_MIN_USATO = 100`, `prezzi.batteria_sostituita`); la batteria si legge dal testo o dalle foto (IA, anche screenshot di Impostazioni > Batteria); un nuovo sigillato vale 100%; **batteria non indicata = scartato**; scartati anche modello chiaramente diverso, schermo/vetro rotto, iCloud, Face ID guasto, pezzi non originali, ricambi, scambi. Nell'avviso compare la riga 🔋 (es. "Batteria 100%, dalle foto, originale"); si avvisa per qualsiasi annuncio sotto target (niente mediane/tetti), 🔴 se <50% del nuovo. Condizione (`prezzi.stato_prodotto`): eBay per `conditionId` (1000/1500 nuovo, 2000/2010 ricondizionato; filtro API `ebay_condizioni`); Subito/Vinted condizione "Nuovo…" = nuovo, "ricondizionato" nel testo + condizione nuovo/come nuovo e niente grado B/C/"buono" = ricondizionato; AliExpress escluso (falsi). Un "Nuovo" smentito da titolo/descrizione (`prezzi.usato_da_testo`: batteria <100%, "usato", "come nuovo", "très bon état", graffi…, multilingua, negazioni tipo "mai usato" ignorate) diventa usato; ogni altra condizione (Ottime/Buone, eBay 3000, ricondizionato non eccellente) = usato. Scartati anche schermo rotto/incrinato/"à réparer" e la truffa "vendo solo la foto" (`scarta_se_contiene`); per Vinted la descrizione si legge prima di avvisare (27/11/2026; dal 07/12/2026 serve anche per le foto da dare all'IA). Subito cerca in `subito_categoria: telefonia`. Niente Trovaprezzi per gli iPhone (rischio blocco DataDome): il nuovo viene solo da Idealo; Idealo sotto 350 € → avviso "sotto il tuo target".
- **Riferimento nuovo** = mediana a 30 giorni del prezzo minimo giornaliero tra Trovaprezzi e Idealo, spedizione inclusa. Trovaprezzi: negozi con ≥3,5★ e ≥30 recensioni. Idealo (niente recensioni): esclusi i marketplace. eBay e AliExpress esclusi.
- Annunci sotto il 15% del nuovo ignorati (scatole, cavi, accessori). AliExpress passa come "annuncio" ma non entra nella mediana dell'usato.
- **Tetto usato** = min(70% del riferimento nuovo, mediana a 30 giorni dell'usato). La mediana dell'usato vale solo con ≥5 campioni, outlier rimossi con IQR, ed esclude i prezzi sotto il 50% del nuovo (truffe).
- Etichette usato: ✅ ≤ tetto · 🟡 50-60% del nuovo · 🔴 <50% = possibile truffa (si avvisa sempre).
- Nuovo: 📉 avviso se ≤90% della mediana a 30 giorni o se è il minimo storico (dopo 7 giorni di storico).
- Senza offerte del nuovo (5700X3D, RX 7900 GRE): riferimento = mediana dell'usato (🟡 <85%, 🔴 <75%).
- Formato avvisi (28/11/2026, stile canale offerte, senza immagine): etichetta · fonte, 📌 titolo, 👉 link intero, 💰 prezzo totale, 🚚 venditore/spedizione; Alessio ha chiesto di NON mostrare né la riga 📊 dei riferimenti né i segnali ⚠️ (le funzioni segnali_* restano in prezzi.py/matching.py ma non sono più usate nei messaggi; per gli iPhone sparisce anche "batteria non indicata").
- Segnali (calcolati ma non mostrati): parole sospette nella descrizione (bonifico, whatsapp, telefono...), venditori eBay con <10 feedback o <97% di positivi, Subito "solo ritiro".
- Annuncio già segnalato: nessun nuovo messaggio, salvo ribasso ≥5% ("📉 Ribassato"). Finché resta online non viene dimenticato.
- RX 9060 XT e RTX 5060 Ti: "16GB" obbligatorio in titolo o descrizione (`richiede:` in config.yaml).
- Primo giro: massimo 3 avvisi per prodotto; poi 8. Riepilogo il lunedì. Avviso se una fonte fallisce 3 esecuzioni di fila.
- Questione aperta: per GPU fuori produzione (RTX 4070 Ti Super, RX 7900 XT) il nuovo su Trovaprezzi è gonfiato (Marketplace) e l'usato normale esce 🔴. Proposto di usare solo la mediana dell'usato: in attesa di decisione di Alessio.

## Prodotti (config.yaml)
iPhone (tipo `telefono`), **attivi dal 07/12/2026**: 15, 15 Plus, 15 Pro, 15 Pro Max, 16, 16 Plus, 16 Pro, 16 Pro Max, 17, 17 Pro, 17 Pro Max. Esclusi (`attivo: false`): 16e, 17e (ex linea SE) e Air.
GPU (tutte disattivate dal 07/12/2026): RX 9060 XT 16GB, RX 9070, RX 9070 XT, RX 7800 XT, RX 7900 GRE, RX 7900 XT, RTX 5060 Ti 16GB, RTX 5070 Ti, RTX 4070 Ti Super.
RAM (disattivata): DDR4 32GB 2x16 3600 CL≤18 e 3200 CL≤16 (no 4 banchi, no SO-DIMM).
CPU (disattivata): Ryzen 7 5700X3D, 5800X3D (escludere bundle e PC completi).
PC di Alessio: AM4, B450M micro-ATX, PCIe 3.0, case Q300L (GPU max 360 mm), alimentatore 750W.

## Piano
1. ✅ curl_cffi, correzioni matching/prezzi, esecuzione locale con l'Utilità di pianificazione.
2. Raspberry Pi: installare Python + requirements, copiare `.env` e `data/stato.json`, cron ogni 10 min; poi disattivare l'attività Windows.
3. ✅ Vinted, Idealo, AliExpress, Wallapop (28/11/2026) (solo tramite Idealo: la pagina AliExpress carica i prodotti con un'API firmata, non la usiamo).
4. Chiavi eBay (facoltative, le crea Alessio). Facebook Marketplace è escluso (richiede login).
5. ✅ Verifica IA degli iPhone (07/12/2026): chiave Anthropic nel `.env` (Console platform.claude.com, credito prepagato 5 USD, limite di spesa mensile 5 USD impostato da Alessio).

## Regole operative
- Prima di ogni commit esegui i test. Messaggi di commit in italiano.
- **Non chiedere né scrivere mai token in file o commit**: il `.env` lo compila Alessio.
- Scraping educato: pause ≥1,5 s, niente login né bypass di CAPTCHA, solo pagine pubbliche e API ufficiali.
- GitHub CLI: `gh workflow run bot.yml -f modalita=normale`, `gh run watch`, `gh run view --log`.
