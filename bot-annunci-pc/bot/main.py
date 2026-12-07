"""Bot annunci PC (dal 07/12/2026 solo iPhone): cerca usato e nuovo, avvisa su Telegram.

Uso:
    python -m bot.main                 # esecuzione normale
    python -m bot.main --dry-run       # stampa i messaggi invece di inviarli
    python -m bot.main --test-telegram # invia solo un messaggio di prova
"""
from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime
from pathlib import Path

import yaml

from . import ia
from .common import Annuncio, Http, fmt_euro, prezzo_breve
from .matching import corrisponde, da_scartare, richiesti_ok
from .prezzi import (batteria, calcola_riferimenti, migliore_offerta,
                     stato_prodotto, totale_vinted, usato_da_testo, valuta_target, valuta_usato,
                     verifica_testo)
from .sources import ebay, idealo, subito, trovaprezzi, vinted, wallapop
from .storico import ROMA, Stato, oggi, ora_iso
from .telegram import Telegram, esc

ROOT = Path(__file__).resolve().parent.parent
MAX_AVVISI_PER_PRODOTTO = 8
MAX_AVVISI_PRIMO_GIRO = 3
SOGLIA_ERRORI = 3  # esecuzioni consecutive fallite prima di avvisare


def attivi(cfg: dict) -> list[dict]:
    """Prodotti da cercare: quelli con "attivo: false" vengono saltati."""
    return [p for p in cfg["prodotti"] if p.get("attivo", True)]


class Esecuzione:
    def __init__(self, cfg: dict, stato: Stato, tg: Telegram):
        self.cfg = cfg
        self.stato = stato
        self.tg = tg
        self.http = Http()
        self.regole = cfg["regole"]
        self.esiti: dict[str, list[bool]] = {}  # fonte -> esiti delle richieste
        self.errori_txt: dict[str, str] = {}
        self.aliexpress: dict[str, list[Annuncio]] = {}  # pid -> offerte AliExpress viste su Idealo
        self.trovaprezzi_bloccato = False  # dopo un 403 non si insiste per il resto del giro
        self.vinted_bloccato = False       # idem per Vinted (ricerca e pagine annuncio)
        self.vinted_letti: set[str] = set()  # pagine annuncio Vinted già lette in questo giro
        self.wallapop_bloccato = False     # idem per Wallapop
        # verifica dei telefoni con l'IA (Claude): solo se c'è ANTHROPIC_API_KEY nel .env
        cfg_ia = cfg.get("ia") or {}
        self.ia_max = cfg_ia.get("max_per_giro", 40)
        self.ia_errori = 0
        self.ia: ia.Verificatore | None = None
        if cfg_ia.get("attiva", True) and ia.configurata():
            self.ia = ia.Verificatore(cfg_ia.get("modello", ia.MODELLO), cfg_ia.get("max_foto", ia.MAX_FOTO))

    # ------------------------------------------------------------------
    def _esito(self, fonte: str, ok: bool, err: str = ""):
        self.esiti.setdefault(fonte, []).append(ok)
        if not ok:
            self.errori_txt[fonte] = err

    def budget(self, p: dict) -> float | None:
        """Spesa massima (spedizione inclusa): sopra non si avvisa."""
        return p.get("budget") or (self.cfg.get("budget") or {}).get(p.get("tipo"))

    def target(self, p: dict) -> dict | None:
        """Target per condizione ({'nuovo': 450, 'ricondizionato': 350}): si avvisa per
        qualsiasi annuncio sotto la cifra, senza guardare mediane e tetti."""
        return p.get("target") or (self.cfg.get("target") or {}).get(p.get("tipo"))

    def _deve_aggiornare_nuovo(self, pid: str) -> bool:
        ultimo = self.stato.get_meta(f"nuovo_ts_{pid}")
        if not ultimo:
            return True
        ore = (datetime.now(ROMA) - datetime.fromisoformat(ultimo)).total_seconds() / 3600
        return ore >= self.cfg["frequenze"]["nuovo_ogni_ore"] - 0.1

    def _deve_leggere_trovaprezzi(self, pid: str) -> bool:
        """Trovaprezzi ha una frequenza sua (più bassa) e si salta per il resto del giro se blocca."""
        if self.trovaprezzi_bloccato:
            return False
        ultimo = self.stato.get_meta(f"trovaprezzi_ts_{pid}")
        if not ultimo:
            return True
        ogni = self.cfg["frequenze"].get("trovaprezzi_ogni_ore", self.cfg["frequenze"]["nuovo_ogni_ore"])
        ore = (datetime.now(ROMA) - datetime.fromisoformat(ultimo)).total_seconds() / 3600
        return ore >= ogni - 0.1

    # ------------------------------------------------------------------
    def nuovo(self, p: dict):
        pid = p["id"]
        if not self._deve_aggiornare_nuovo(pid):
            return
        offerte = []
        riuscite = 0
        if p.get("trovaprezzi") and self._deve_leggere_trovaprezzi(pid):
            self.stato.set_meta(f"trovaprezzi_ts_{pid}", ora_iso())
            try:
                offerte += trovaprezzi.cerca(self.http, p["trovaprezzi"])
                self._esito("Trovaprezzi", True)
                riuscite += 1
            except Exception as e:  # noqa: BLE001
                self._esito("Trovaprezzi", False, str(e))
                print(f"[{pid}] Trovaprezzi errore: {e}")
                if "403" in str(e):
                    self.trovaprezzi_bloccato = True
                    print("Trovaprezzi blocca (403): salto le altre pagine in questo giro")
        q_idealo = p.get("idealo") or (p.get("subito") or [None])[0]
        if q_idealo:
            try:
                items = idealo.cerca(self.http, q_idealo)
                self._esito("Idealo", True)
                riuscite += 1
                offerte += [o for o in idealo.offerte(items) if richiesti_ok(p, o.titolo)]
                self.aliexpress[pid] = idealo.aliexpress(items)
            except Exception as e:  # noqa: BLE001
                self._esito("Idealo", False, str(e))
                print(f"[{pid}] Idealo errore: {e}")
        if not riuscite:
            return
        self.stato.set_meta(f"nuovo_ts_{pid}", ora_iso())
        best = migliore_offerta(p, offerte, self.cfg["negozi"])
        for o in offerte:
            if corrisponde(p, o.titolo):
                self.stato.registra_negozio(o.negozio)
        if not best:
            print(f"[{pid}] nessuna offerta valida sul nuovo")
            return
        med_prec = self.stato.mediana_nuovo(pid, self.regole["giorni_mediana"], escludi_oggi=True)
        min_storico = self.stato.minimo_storico_nuovo(pid)
        giorni = self.stato.giorni_storico_nuovo(pid)
        self.stato.registra_nuovo(pid, best.totale)
        fonte = best.extra.get("fonte", "Trovaprezzi")
        print(f"[{pid}] nuovo: {best.totale} € da {best.negozio} ({fonte})")

        motivo = None
        target = self.target(p)
        if target:
            # prodotti a target: avviso solo se il nuovo scende sotto il target del nuovo
            if target.get("nuovo") and best.totale <= target["nuovo"]:
                motivo = f"sotto il tuo target di {fmt_euro(target['nuovo'])}"
        elif med_prec and best.totale <= med_prec * self.regole["nuovo_calo"]:
            motivo = f"-{(1 - best.totale / med_prec) * 100:.0f}% rispetto alla mediana a 30 giorni ({fmt_euro(med_prec)})"
        elif (min_storico and giorni >= self.regole["min_giorni_storico_nuovo"]
              and best.totale < min_storico):
            motivo = f"nuovo minimo storico (prima: {fmt_euro(min_storico)})"
        if not motivo:
            return
        budget = self.budget(p)
        if budget and best.totale > budget:
            return
        ultimo = self.stato.ultimo_avviso_nuovo(pid)
        if ultimo is not None and best.totale >= ultimo:
            return
        stelle = f" · ⭐ {best.stelle:.1f}" if best.stelle else ""
        rec = f" ({best.recensioni} recensioni)" if best.recensioni else ""
        self.tg.invia(
            f"📉 <b>Calo di prezzo sul NUOVO · {fonte}</b>\n"
            f"📌 {esc(best.titolo[:150])}\n\n"
            f"👉 {esc(best.url)}\n\n"
            f"💰 <b>{prezzo_breve(best.totale)}</b> spedizione inclusa\n"
            f"🚚 Venduto da <i>{esc(best.negozio)}</i>{stelle}{rec}\n"
            f"📊 {esc(motivo)}"
        )
        self.stato.segna_avviso_nuovo(pid, best.totale)

    # ------------------------------------------------------------------
    def _raccogli_usato(self, p: dict, prezzo_min: float | None = None) -> list[Annuncio]:
        trovati: dict[str, Annuncio] = {}
        for q in p.get("subito", []):
            try:
                for a in subito.cerca(self.http, q, p.get("subito_categoria", "informatica")):
                    trovati[a.chiave] = a
                self._esito("Subito", True)
            except Exception as e:  # noqa: BLE001
                self._esito("Subito", False, str(e))
                print(f"[{p['id']}] Subito errore ({q}): {e}")
        q_vinted = p.get("vinted") or (p.get("subito") or [None])[0]
        if q_vinted and not self.vinted_bloccato:
            try:
                # fascia di prezzo: minimo (niente cover) e, per i prodotti a target, il target più alto
                # (senza filtri i 96 risultati sono quasi tutti cover o annunci troppo cari)
                target = self.target(p)
                for a in vinted.cerca(self.http, q_vinted, prezzo_min=prezzo_min,
                                      prezzo_max=max(target.values()) if target else None):
                    trovati[a.chiave] = a
                self._esito("Vinted", True)
            except Exception as e:  # noqa: BLE001
                self._errore_vinted(p, e)
        q_wallapop = p.get("wallapop") or (p.get("subito") or [None])[0]
        if q_wallapop and not self.wallapop_bloccato:
            try:
                target = self.target(p)
                for a in wallapop.cerca(self.http, q_wallapop, prezzo_min=prezzo_min,
                                        prezzo_max=max(target.values()) if target else None):
                    trovati[a.chiave] = a
                self._esito("Wallapop", True)
            except Exception as e:  # noqa: BLE001
                self._esito("Wallapop", False, str(e))
                print(f"[{p['id']}] Wallapop errore: {e}")
                if "403" in str(e) or "429" in str(e):
                    self.wallapop_bloccato = True
                    print("Wallapop blocca: salto le altre richieste Wallapop in questo giro")
        for a in self.aliexpress.pop(p["id"], []):
            trovati[a.chiave] = a
        if p.get("ebay") and ebay.configurato():
            try:
                for a in ebay.cerca(self.http, p["ebay"], p.get("ebay_condizioni", "")):
                    trovati[a.chiave] = a
                self._esito("eBay", True)
            except Exception as e:  # noqa: BLE001
                self._esito("eBay", False, str(e))
                print(f"[{p['id']}] eBay errore: {e}")
        return list(trovati.values())

    def _errore_vinted(self, p: dict, e: Exception):
        self._esito("Vinted", False, str(e))
        print(f"[{p['id']}] Vinted errore: {e}")
        if "403" in str(e) or "429" in str(e):
            self.vinted_bloccato = True
            print("Vinted blocca: salto le altre richieste Vinted in questo giro")

    def _dettagli_vinted(self, p: dict, a: Annuncio):
        """Solo per gli annunci da segnalare: recensioni, descrizione, foto, spedizione."""
        if self.vinted_bloccato or a.chiave in self.vinted_letti:
            return
        self.vinted_letti.add(a.chiave)
        try:
            vinted.dettagli(self.http, a)
        except Exception as e:  # noqa: BLE001
            self._errore_vinted(p, e)

    def _verifica_telefono(self, p: dict, a: Annuncio, stato: str) -> bool | None:
        """Ultimo controllo prima di avvisare per un telefono: batteria al 100% e originale,
        modello giusto, niente difetti gravi. Con l'IA legge testo e foto; senza, solo il testo.
        Ritorna True (avvisa), False (scarta) o None (limite di verifiche del giro: si riprova dopo)."""
        gia = self.stato.verifica(a.chiave)
        if gia is not None:
            ok, nota = gia
        elif self.ia and self.ia_errori < 2:
            if self.ia.chiamate >= self.ia_max:
                return None
            try:
                ok, nota = ia.decidi(self.ia.verifica(a, p["nome"]))
                self.stato.segna_verifica(a.chiave, ok, nota)
                self._esito("IA (Claude)", True)
                self.ia_errori = 0
            except ia.ErroreIA as e:
                # credito finito, chiave errata, API giù: si va avanti con le regole sul testo
                self._esito("IA (Claude)", False, str(e))
                self.ia_errori += 1
                print(f"[{p['id']}] IA errore: {e}")
                ok, nota = verifica_testo(a, stato)
        else:
            ok, nota = verifica_testo(a, stato)
        print(f"[{p['id']}] {a.chiave} {a.totale} € {'OK' if ok else 'scartato'}: {nota}")
        if ok:
            a.batteria_ok = nota
        return ok

    def riferimenti(self, pid: str):
        """Riferimenti di prezzo; la mediana dell'usato ignora i prezzi da truffa."""
        g = self.regole["giorni_mediana"]
        nuovo_oggi = self.stato.nuovo_oggi(pid)
        med_nuovo = self.stato.mediana_nuovo(pid, g)
        pavimento = self._pavimento_usato(pid)
        return calcola_riferimenti(
            nuovo_oggi, med_nuovo,
            self.stato.mediana_usato(pid, g, self.regole["min_campioni_usato"], pavimento),
            self.regole,
        )

    def _pavimento_usato(self, pid: str) -> float | None:
        rif_nuovo = self.stato.mediana_nuovo(pid, self.regole["giorni_mediana"]) or self.stato.nuovo_oggi(pid)
        return rif_nuovo * self.regole["soglia_truffa"] if rif_nuovo else None

    def usato(self, p: dict):
        pid = p["id"]
        primo_giro = not self.stato.get_meta(f"init_{pid}")
        pavimento = self._pavimento_usato(pid)
        rif_nuovo = self.stato.mediana_nuovo(pid, self.regole["giorni_mediana"]) or self.stato.nuovo_oggi(pid)
        # sotto il 15% del nuovo non è mai il prodotto: scatole, cavi, accessori
        minimo = max(20, rif_nuovo * self.regole.get("minimo_su_nuovo", 0.15)) if rif_nuovo else 20
        target = self.target(p)
        annunci = []
        for a in self._raccogli_usato(p, minimo):
            if target and not stato_prodotto(a):  # es. batteria sotto il 98%, AliExpress
                continue
            if not corrisponde(p, a.titolo):
                continue
            if not richiesti_ok(p, a.titolo + " " + a.descrizione):  # es. "16GB" non indicato
                continue
            if da_scartare(a.titolo + " " + a.descrizione, self.cfg["scarta_se_contiene"]):
                continue
            if a.prezzo < minimo:  # prezzi simbolici ("1 €", "trattabile") o accessori
                continue
            annunci.append(a)
            # le truffe e AliExpress (nuovo da venditori esteri) non entrano nella mediana dell'usato
            if a.fonte != "AliExpress" and (pavimento is None or a.totale >= pavimento):
                self.stato.registra_usato(pid, a.chiave, a.totale)

        rif = self.riferimenti(pid)
        budget = self.budget(p)

        da_inviare = []
        for a in annunci:
            prec = self.stato.prezzo_visto(a.chiave)
            ribasso = None
            if prec is not None:
                if a.totale > prec * 0.95:  # già visto e prezzo non sceso di almeno il 5%: niente messaggio
                    self.stato.rivisto(a.chiave)
                    continue
                ribasso = prec
            self.stato.segna_visto(a.chiave, a.totale)
            if target:
                avvisa, etichetta, rapporto = valuta_target(a, stato_prodotto(a), target, rif, self.regole)
                if avvisa and a.fonte == "Vinted":
                    # la ricerca non dà la descrizione: la si legge prima di avvisare,
                    # perché spesso "Nuovo" è smentito dal testo ("1 mese di uso", "batteria 95%")
                    self._dettagli_vinted(p, a)
                    if not stato_prodotto(a):
                        print(f"[{pid}] Vinted {a.id} scartato: batteria al "
                              f"{batteria(a.titolo + ' ' + a.descrizione)}% o sostituita")
                        continue
                    avvisa, etichetta, rapporto = valuta_target(a, stato_prodotto(a), target, rif, self.regole)
                if avvisa:
                    esito = self._verifica_telefono(p, a, stato_prodotto(a))
                    if esito is None:
                        self.stato.dimentica(a.chiave)  # troppe verifiche in questo giro: al prossimo
                        continue
                    avvisa = esito
            else:
                avvisa, etichetta, rapporto = valuta_usato(a, rif, self.regole)
                avvisa = avvisa and (not budget or a.totale <= budget)
            if avvisa:
                da_inviare.append((a, etichetta, rapporto, ribasso))

        da_inviare.sort(key=lambda x: x[0].totale)
        limite = MAX_AVVISI_PRIMO_GIRO if primo_giro else MAX_AVVISI_PER_PRODOTTO
        for a, etichetta, rapporto, ribasso in da_inviare[:limite]:
            if a.fonte == "Vinted":
                self._dettagli_vinted(p, a)
            self.tg.invia(self._msg_usato(p, a, etichetta, rapporto, ribasso, rif))
        if len(da_inviare) > limite:
            self.tg.invia(f"ℹ️ {esc(p['nome'])}: altri {len(da_inviare) - limite} annunci sotto soglia non mostrati.")
        self.stato.set_meta(f"init_{pid}", oggi())
        print(f"[{pid}] usato: {len(annunci)} annunci validi, {len(da_inviare)} avvisi, "
              f"tetto {rif.tetto_usato}, " + (f"target {target}" if target else f"budget {budget}"))

    def _msg_usato(self, p, a: Annuncio, etichetta, rapporto, ribasso, rif) -> str:
        # stile "canale offerte": etichetta, 📌 titolo, 👉 link, 💰 prezzo, 🚚 venditore/spedizione
        if a.fonte == "Vinted":
            sped = f"sped. da {fmt_euro(a.spedizione_min)}" if a.spedizione_min is not None else "sped. stimata"
            prezzo = f"<b>{prezzo_breve(a.totale)}</b> (+ {sped} = {fmt_euro(totale_vinted(a))})"
            spedizione = "commissione Vinted inclusa"
        elif a.spedizione is None:
            prezzo, spedizione = f"<b>{prezzo_breve(a.prezzo)}</b>", "solo ritiro"
        elif a.spedizione == 0:
            prezzo, spedizione = f"<b>{prezzo_breve(a.prezzo)}</b>", "spedizione gratuita/non indicata"
        else:
            prezzo = f"<b>{prezzo_breve(a.totale)}</b>"
            spedizione = f"spedizione inclusa ({fmt_euro(a.spedizione)})"
        if rapporto is not None:
            prezzo += f" · {rapporto * 100:.0f}% del nuovo"
        righe = [f"{etichetta} · <b>{esc(a.fonte)}</b>"]
        if ribasso:
            righe.append(f"📉 Ribassato: prima {fmt_euro(ribasso)}")
        righe.append(f"📌 {esc(a.titolo[:150])}")
        righe.append("")
        righe.append(f"👉 {esc(a.url)}")
        righe.append("")
        righe.append(f"💰 {prezzo}")
        if a.batteria_ok:
            righe.append(f"🔋 Batteria {esc(a.batteria_ok)}")
        venditore = esc(a.venditore) if a.venditore else ("negozio" if a.negozio else "privato")
        dettagli = [spedizione, esc(a.luogo), esc(a.condizione)]
        if a.fonte == "eBay" and a.feedback is not None and a.feedback_pct is not None:
            dettagli.append(f"{a.feedback} feedback, {a.feedback_pct:.1f}%")
        if a.fonte == "Vinted":
            dettagli += [f"{a.feedback} recensioni" if a.feedback is not None else "",
                         f"{a.foto} foto" if a.foto is not None else ""]
        righe.append(f"🚚 Venduto da <i>{venditore}</i> · " + " · ".join(x for x in dettagli if x))
        if "TRUFFA" in etichetta:
            righe.append("🛡️ Paga solo con il pagamento interno della piattaforma o con PayPal \"beni e servizi\". "
                         "Prima chiedi una foto con un foglio con nome e data.")
        return "\n".join(righe)

    # ------------------------------------------------------------------
    def controlla_fonti(self):
        for fonte, esiti in self.esiti.items():
            if any(esiti):
                if self.stato.ok(fonte):
                    self.tg.invia(f"✅ {fonte} è tornato a funzionare.")
                continue
            n = self.stato.errore(fonte)
            e = self.stato.d["errori"][fonte]
            if n >= SOGLIA_ERRORI and not e.get("avvisato"):
                self.tg.invia(
                    f"⚠️ <b>{fonte} non risponde</b> da {n} esecuzioni consecutive.\n"
                    f"Errore: <code>{esc(self.errori_txt.get(fonte, '')[:300])}</code>\n"
                    f"Probabile blocco temporaneo o modifica del sito."
                )
                e["avvisato"] = True

    def riepilogo(self, iniziale: bool = False):
        titolo = "🤖 <b>Bot attivo!</b> Riferimenti di partenza:" if iniziale else "🗓️ <b>Riepilogo settimanale</b>"
        righe = [titolo, ""]
        for p in attivi(self.cfg):
            rif = self.riferimenti(p["id"])
            target = self.target(p)
            if target:
                righe.append(
                    f"<b>{esc(p['nome'])}</b>: nuovo {fmt_euro(rif.nuovo_oggi)} · target "
                    + " · ".join(f"{k} <b>{fmt_euro(v)}</b>" for k, v in target.items())
                )
                continue
            righe.append(
                f"<b>{esc(p['nome'])}</b>: nuovo {fmt_euro(rif.nuovo_oggi)} · "
                f"mediana nuovo {fmt_euro(rif.mediana_nuovo)} · mediana usato {fmt_euro(rif.mediana_usato)} · "
                f"tetto usato <b>{fmt_euro(rif.tetto_usato)}</b>"
            )
        if not iniziale:
            negozi = sorted(self.stato.d["negozi_visti"])
            if negozi:
                righe += ["", f"🏪 Negozi trovati ({len(negozi)}): " + esc(", ".join(negozi))]
        else:
            righe += ["", "La mediana dell'usato diventa affidabile dopo qualche giorno di raccolta dati."]
        self.tg.invia("\n".join(righe))


def carica_env(path: Path):
    """Legge un file .env (CHIAVE=valore) se esiste; le variabili già impostate vincono."""
    if not path.exists():
        return
    import os
    for riga in path.read_text(encoding="utf-8-sig").splitlines():
        riga = riga.strip()
        if not riga or riga.startswith("#") or "=" not in riga:
            continue
        k, v = riga.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv=None) -> int:
    carica_env(ROOT.parent / ".env")
    carica_env(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test-telegram", action="store_true")
    args = ap.parse_args(argv)

    tg = Telegram(dry_run=args.dry_run)
    if args.test_telegram:
        tg.invia("✅ Test riuscito: il bot annunci PC riesce a scriverti su Telegram.")
        return 0

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    stato = Stato(ROOT / "data" / "stato.json")
    run = Esecuzione(cfg, stato, tg)
    primo_avvio = not stato.get_meta("primo_avvio")

    for p in attivi(cfg):
        try:
            run.nuovo(p)
            run.usato(p)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    run.controlla_fonti()

    adesso = datetime.now(ROMA)
    if primo_avvio:
        run.riepilogo(iniziale=True)
        stato.set_meta("primo_avvio", oggi())
    elif adesso.weekday() == 0 and adesso.hour >= 8 and stato.get_meta("ultimo_riepilogo") != oggi():
        run.riepilogo()
        stato.set_meta("ultimo_riepilogo", oggi())

    stato.set_meta("ultima_esecuzione", ora_iso())
    stato.salva()
    if run.ia:
        print(f"Verifiche IA ({run.ia.modello}): {run.ia.chiamate}")
    print(f"Fatto. Messaggi inviati: {tg.inviati}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
