# Bot annunci SSD: guida

## Cosa fa

Ogni 10 minuti, su GitHub Actions (non serve nessun PC acceso):

1. legge gli annunci di **Subito, Vinted, Wallapop** ed **eBay** (se ci sono le chiavi) e, ogni ora, le offerte dei negozi su **Idealo**.
   Su Subito, Vinted e Wallapop tiene **solo gli annunci acquistabili sulla piattaforma** (spedizione col pagamento protetto): gli annunci "solo ritiro" non arrivano mai;
2. tiene solo gli SSD da 1 o 2 TB che costano al massimo il target, spedizione inclusa;
3. li fa controllare all'**IA** (Claude Haiku), che guarda testo e foto. L'IA controlla:
   - il tipo: M.2 NVMe 2280 oppure SATA 2,5". Sono scartati M.2 SATA, 2230/2242, esterni, hard disk, box e adattatori;
   - la capienza, e che l'annuncio venda un solo disco;
   - la salute, se è indicata (anche da uno screenshot di CrystalDiskInfo): sotto il 90% l'annuncio è scartato;
   - guasti, falsi (marche sconosciute con capienze irreali), richieste di pagamento fuori piattaforma;
4. ti manda su Telegram solo gli annunci confermati.

| Prodotto | Target (spedizione inclusa) |
|---|---|
| SSD M.2 NVMe 2TB | 150 € |
| SSD M.2 NVMe 1TB | 70 € |
| SSD SATA 2,5" 2TB | 100 € |
| SSD SATA 2,5" 1TB | 50 € |

Etichette: 🎯 sotto target · 🔴 sotto metà del target (possibile truffa, controlla bene).
Se l'IA non è disponibile (chiave mancante, credito finito), il bot **non manda avvisi**: gli annunci vengono riprovati
al giro successivo. Dopo 3 giri senza IA arriva un messaggio ⚠️.

## Cambiare target o ricerche

Su GitHub apri `bot-annunci-pc/config.yaml`, clicca sulla matita, modifica `target:` (o `attivo: false` per sospendere un prodotto) e premi **Commit changes**. Vale dal giro successivo.

## Secrets (Settings → Secrets and variables → Actions)

| Nome | Obbligatorio | Cos'è |
|---|---|---|
| `TELEGRAM_TOKEN` | sì | token del bot (da @BotFather) |
| `TELEGRAM_CHAT_ID` | sì | il tuo chat ID |
| `ANTHROPIC_API_KEY` | sì | chiave dell'IA (platform.claude.com) |
| `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` | no | API eBay |

## Avvio manuale e controlli

Su GitHub: **Actions → Bot annunci SSD → Run workflow**, con una di queste modalità:
- `normale`: un giro vero;
- `prova`: i messaggi finiscono solo nel log e lo stato non viene salvato;
- `test-telegram`: manda solo un messaggio di prova.

Il log di ogni giro è in **Actions** (clicca un'esecuzione → *run* → *Esegui il bot*).
Il lunedì arriva un riepilogo con gli annunci letti, quelli verificati e gli avvisi della settimana.

## Dove sta lo storico

Annunci già visti e verifiche dell'IA (per non pagarle due volte) stanno nella **cache di GitHub Actions**, non nei
file del repository (che è pubblico). Se la cache si perde, il bot riparte da zero: al primo giro manda al massimo
3 avvisi per prodotto.
