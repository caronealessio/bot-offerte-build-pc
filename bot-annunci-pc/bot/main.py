"""Bot annunci SSD (dal 21/12/2026): cerca SSD nuovi e usati sotto target, verifica con l'IA, avvisa su Telegram.

Flusso di un giro:
1. raccoglie gli annunci di tutte le ricerche (Subito, Vinted, Wallapop, eBay; Idealo per il nuovo);
2. filtro gratuito sul titolo (SSD da 1/2 TB, non esterno, non PC...) e sul prezzo (sotto il target);
3. verifica SEMPRE con l'IA (Claude): tipo, formato, capienza, salute, difetti, falsi;
4. filtro anti-truffa: modelli inesistenti (prima dell'IA) e, su Vinted, profilo del venditore;
5. avvisa se il prodotto confermato dall'IA costa al massimo il suo target.

Uso:
    python -m bot.main                 # esecuzione normale
    python -m bot.main --dry-run       # stampa i messaggi invece di inviarli
    python -m bot.main --test-telegram # invia solo un messaggio di prova
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import yaml

from . import antitruffa, ia
from .common import Annuncio, Http, fmt_euro, prezzo_breve
from .matching import candidati, capienze, da_scartare
from .prezzi import costo, etichetta, extra_wallapop, fascia
from .sources import ebay, idealo, subito, vinted, wallapop
from .storico import ROMA, Stato, oggi, ora_iso
from .telegram import Telegram, esc

ROOT = Path(__file__).resolve().parent.parent
MAX_AVVISI_PER_PRODOTTO = 8
MAX_AVVISI_PRIMO_GIRO = 3
SOGLIA_ERRORI = 3  # esecuzioni consecutive fallite prima di avvisare
FONTE_IA = "IA (Claude)"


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
        self.prodotti = attivi(cfg)
        self.per_id = {p["id"]: p for p in self.prodotti}
        self.esiti: dict[str, list[bool]] = {}  # fonte -> esiti delle richieste
        self.errori_txt: dict[str, str] = {}
        self.bloccate: set[str] = set()         # fonti che hanno risposto 403/429: saltate per il resto del giro
        cfg_ia = cfg.get("ia") or {}
        self.ia_max = cfg_ia.get("max_per_giro", 40)
        self.ia_errori = 0
        self.ia: ia.Verificatore | None = None
        if ia.configurata():
            self.ia = ia.Verificatore(cfg_ia.get("modello", ia.MODELLO), cfg_ia.get("max_foto", ia.MAX_FOTO))
        self.rinviati = 0  # annunci da verificare al prossimo giro (limite IA o IA non disponibile)
        self.stat = {"candidati": 0, "sotto_target": 0, "avvisi": 0, "scartati": 0}  # riga STAT del log (dashboard)
        self.at = cfg.get("antitruffa") or {}  # filtro anti-truffa (modelli falsi, profili Vinted)

    # ------------------------------------------------------------------
    def _esito(self, fonte: str, ok: bool, err: str = ""):
        self.esiti.setdefault(fonte, []).append(ok)
        if not ok:
            if self.errori_txt.get(fonte) != err:  # lo stesso errore si stampa una volta sola
                print(f"{fonte} errore: {err}")
            self.errori_txt[fonte] = err
            if "403" in err or "429" in err:
                self.bloccate.add(fonte)
                print(f"{fonte} blocca: salto le altre richieste {fonte} in questo giro")

    def _prova(self, fonte: str, fn, *args, **kw) -> list[Annuncio]:
        if fonte in self.bloccate:
            return []
        try:
            out = fn(*args, **kw)
            self._esito(fonte, True)
            return out
        except Exception as e:  # noqa: BLE001
            self._esito(fonte, False, str(e))
            return []

    def _deve_leggere_nuovo(self) -> bool:
        ultimo = self.stato.get_meta("nuovo_ts")
        if not ultimo:
            return True
        ore = (datetime.now(ROMA) - datetime.fromisoformat(ultimo)).total_seconds() / 3600
        return ore >= self.cfg["frequenze"]["nuovo_ogni_ore"] - 0.1

    # ------------------------------------------------------------------
    def raccogli(self) -> list[Annuncio]:
        trovati: dict[str, Annuncio] = {}
        ricerche = self.cfg.get("ricerche") or {}
        for q in ricerche.get("usato", []):
            tb = next(iter(capienze(q)), None)
            pmin, pmax = fascia(self.prodotti, tb, self.regole)
            lotti = [
                self._prova("Subito", subito.cerca, self.http, q, "informatica", pmin, pmax),
                self._prova("Vinted", vinted.cerca, self.http, q, pmin, pmax),
                self._prova("Wallapop", wallapop.cerca, self.http, q, pmin, pmax),
            ]
            if ebay.configurato():
                lotti.append(self._prova("eBay", ebay.cerca, self.http, q))
            for lotto in lotti:
                for a in lotto:
                    trovati.setdefault(a.chiave, a)
        if self._deve_leggere_nuovo():
            esclusi = self.cfg.get("negozi_esclusi", [])
            letti = 0
            for q in ricerche.get("nuovo", []):
                for a in self._prova("Idealo", idealo.cerca, self.http, q, esclusi):
                    trovati.setdefault(a.chiave, a)
                letti += bool(self.esiti.get("Idealo", [False])[-1])
            if letti:
                self.stato.set_meta("nuovo_ts", ora_iso())
        return list(trovati.values())

    # ------------------------------------------------------------------
    def _verifica(self, a: Annuncio, prezzo: float) -> tuple[str | None, str] | None:
        """Verifica con l'IA (una volta per annuncio). None = non verificabile ora: si riprova al giro dopo."""
        gia = self.stato.verifica(a.chiave)
        if gia is not None:
            return gia
        if not self.ia:
            self._esito(FONTE_IA, False, "ANTHROPIC_API_KEY mancante: nessun annuncio può essere verificato")
            return None
        if self.ia_errori >= 2 or self.ia.chiamate >= self.ia_max:
            return None
        try:
            v = self.ia.verifica(a, prezzo)
        except ia.ErroreIA as e:
            # credito finito, chiave errata, API giù: niente avviso senza verifica
            self.ia_errori += 1
            self._esito(FONTE_IA, False, str(e))
            return None
        self.ia_errori = 0
        self._esito(FONTE_IA, True)
        self.stato.conta("verifiche")
        pid, nota = ia.classifica(v, self.prodotti, self.regole.get("salute_minima", 90))
        self.stato.segna_verifica(a.chiave, pid, nota)
        print(f"  IA {a.chiave}: {pid or 'scartato'} · {nota} · {v.osservazioni}")
        print(f"  link {a.chiave}: {a.url}")  # per la dashboard
        return pid, nota

    def _scarto(self, a: Annuncio, tipo: str, motivo: str):
        """Annuncio scartato dal filtro anti-truffa: riga nel log e conteggio per il riepilogo."""
        print(f"SCARTO {tipo} · {a.url} · venditore {a.venditore or 'n.d.'} · {motivo}")
        self.stato.conta(f"scartati_{tipo}")
        self.stat["scartati"] += 1

    def _profilo_vinted(self, uid: str) -> antitruffa.Profilo | None:
        """Profilo pubblico del venditore (cache 24 ore). None = non leggibile."""
        if not uid:
            return None
        ore = self.at.get("cache_ore", 24)
        gia = self.stato.profilo(uid, ore)
        if gia is not None:
            d = dict(gia)
            d["articoli"] = [antitruffa.Articolo(**x) for x in d.get("articoli", [])]
            return antitruffa.Profilo(**d)
        if "Vinted" in self.bloccate:
            return None
        try:
            p = vinted.profilo(self.http, uid)
        except Exception as e:  # noqa: BLE001
            print(f"Vinted: profilo {uid} non leggibile: {e}")
            return None
        self.stato.segna_profilo(uid, asdict(p))
        return p

    def valuta(self, annunci: list[Annuncio]) -> dict[str, list[tuple]]:
        """Ritorna {id prodotto: [(annuncio, nota IA, prezzo precedente se ribassato, righe extra), ...]}."""
        da_inviare: dict[str, list[tuple]] = {}
        minimo = min(p["target"] for p in self.prodotti) * self.regole["minimo_su_target"]
        for a in annunci:
            possibili = candidati(self.prodotti, a.titolo, a.descrizione if a.fonte == "Idealo" else "")
            if not possibili or a.totale < minimo:
                continue
            if da_scartare(a.titolo + " " + a.descrizione, self.cfg["scarta_se_contiene"]):
                continue
            self.stato.conta("annunci")
            self.stat["candidati"] += 1
            prec = self.stato.prezzo_visto(a.chiave)
            if prec is not None and a.totale > prec * 0.95:
                self.stato.rivisto(a.chiave)  # già visto e prezzo non sceso di almeno il 5%
                continue
            # Vinted: spedizione nota solo dopo dettagli(); Wallapop: con spedizione e protezione stimate
            stima = a.totale if a.fonte == "Vinted" else costo(a)
            if stima > max(p["target"] for p in possibili):
                self.stato.segna_visto(a.chiave, a.totale)
                continue
            if a.fonte == "Vinted" and "Vinted" not in self.bloccate:
                # la ricerca non dà descrizione, foto e spedizione: servono all'IA e al prezzo finale
                try:
                    vinted.dettagli(self.http, a)
                except Exception as e:  # noqa: BLE001
                    self._esito("Vinted", False, str(e))
            falso = antitruffa.modello_falso(f"{a.titolo} {a.descrizione}", self.at)
            if falso:  # modello inesistente: scartato prima dell'IA (non si paga la verifica)
                self.stato.segna_visto(a.chiave, a.totale)
                self._scarto(a, "modello_falso", f"modello inesistente: {falso}")
                continue
            prezzo = costo(a)
            esito = self._verifica(a, prezzo)
            if esito is None:
                self.rinviati += 1
                continue  # non segnato come visto: al prossimo giro si riprova
            self.stato.segna_visto(a.chiave, a.totale)
            pid, nota = esito
            p = self.per_id.get(pid)
            if p is None:
                print(f"[{a.chiave}] scartato: {nota} · {a.titolo[:60]}")
                if prec is None:
                    self.stato.conta("scartati_ia")
                continue
            if prezzo > p["target"]:
                print(f"[{a.chiave}] {p['nome']} a {prezzo} €: sopra il target di {p['target']} €")
                continue
            # anti-truffa: modello letto dall'IA (anche dalle foto) e, su Vinted, profilo del venditore
            su_vinted = a.fonte == "Vinted" and self.at.get("profilo_vinted", True)
            at = antitruffa.valuta(f"{a.titolo} {a.descrizione} {nota}", a.totale, p.get("riferimento_nuovo"),
                                   self.at, vinted=su_vinted,
                                   profilo=self._profilo_vinted(a.venditore) if su_vinted else None, escludi=a.id)
            if at.scarta:
                self._scarto(a, at.tipo, at.motivo)
                continue
            self.stat["sotto_target"] += 1
            da_inviare.setdefault(pid, []).append((a, nota, prec, at.righe))
        return da_inviare

    def avvisa(self, da_inviare: dict[str, list[tuple]]):
        primo_giro = not self.stato.get_meta("init")
        limite = MAX_AVVISI_PRIMO_GIRO if primo_giro else MAX_AVVISI_PER_PRODOTTO
        for p in self.prodotti:
            lista = sorted(da_inviare.get(p["id"], []), key=lambda x: costo(x[0]))
            for a, nota, prec, righe in lista[:limite]:
                self.tg.invia(self.messaggio(p, a, nota, prec, righe))
                self.stato.conta("avvisi")
                self.stat["avvisi"] += 1
            if len(lista) > limite:
                self.tg.invia(f"ℹ️ {esc(p['nome'])}: altri {len(lista) - limite} annunci sotto target non mostrati.")
        self.stato.set_meta("init", oggi())

    def messaggio(self, p: dict, a: Annuncio, nota: str, ribasso: float | None, extra: list[str] = ()) -> str:
        # stile "canale offerte": etichetta, 📌 titolo, 👉 link, 💰 prezzo, 🤖 verifica IA, 🚚 venditore
        tot = costo(a)
        if a.fonte == "Vinted":
            sped = f"sped. {fmt_euro(a.spedizione_min)}" if a.spedizione_min is not None else "sped. stimata"
            prezzo, spedizione = f"<b>{prezzo_breve(tot)}</b> (commissione Vinted e {sped} incluse)", ""
        elif a.fonte == "Wallapop":
            sped, prot = extra_wallapop(a)
            prezzo = (f"<b>{prezzo_breve(tot)}</b> ({prezzo_breve(a.prezzo)} + sped. ~{fmt_euro(sped)} "
                      f"e protezione acquisti ~{fmt_euro(prot)}, stimate)")
            spedizione = ""
        elif a.spedizione is None:
            prezzo, spedizione = f"<b>{prezzo_breve(a.prezzo)}</b>", "solo ritiro"
        elif a.spedizione == 0:
            prezzo, spedizione = f"<b>{prezzo_breve(a.prezzo)}</b>", "spedizione gratuita/non indicata"
        else:
            prezzo = f"<b>{prezzo_breve(tot)}</b>"
            spedizione = f"spedizione inclusa ({fmt_euro(a.spedizione)})"
        et = etichetta(p, tot, self.regole)
        righe = [f"{et} · <b>{esc(p['nome'])}</b> · {esc(a.fonte)}", *extra]
        if ribasso:
            righe.append(f"📉 Ribassato: prima {fmt_euro(ribasso)}")
        righe += [f"📌 {esc(a.titolo[:150])}", "", f"👉 {esc(a.url)}", "", f"💰 {prezzo}"]
        senza_modello = ia.AVVISO_MODELLO in nota
        nota = nota.replace(" · " + ia.AVVISO_MODELLO, "").replace(ia.AVVISO_MODELLO, "") or "verificato"
        righe.append(f"🤖 Verificato dall'IA: {esc(nota)}")
        if senza_modello:
            righe.append(ia.AVVISO_MODELLO)
        venditore = esc(a.venditore) if a.venditore else ("negozio" if a.negozio else "privato")
        dettagli = [spedizione, esc(a.luogo)]
        if a.fonte != "Idealo":
            dettagli.append(esc(a.condizione))
        if a.fonte == "eBay" and a.feedback is not None and a.feedback_pct is not None:
            dettagli.append(f"{a.feedback} feedback, {a.feedback_pct:.1f}%")
        if a.fonte == "Vinted" and a.feedback is not None:
            dettagli.append(f"{a.feedback} recensioni")
        righe.append(f"🚚 Venduto da <i>{venditore}</i>" + "".join(f" · {x}" for x in dettagli if x))
        if "TRUFFA" in et:
            righe.append("🛡️ Paga solo con il pagamento interno della piattaforma o con PayPal \"beni e servizi\". "
                         "Chiedi uno screenshot di CrystalDiskInfo con nome e data.")
        return "\n".join(righe)

    # ------------------------------------------------------------------
    def controlla_fonti(self):
        muti = set(self.cfg.get("fonti_senza_avvisi") or [])
        for fonte, esiti in self.esiti.items():
            if fonte in muti:  # niente messaggi né conteggio: l'errore resta solo nel log
                continue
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
                    + ("Finché l'IA non funziona non arriva nessun avviso." if fonte == FONTE_IA
                       else "Probabile blocco temporaneo o modifica del sito.")
                )
                e["avvisato"] = True

    def riepilogo(self, iniziale: bool = False):
        if iniziale:
            righe = ["🤖 <b>Bot SSD attivo!</b> Cerco nuovo e usato (Subito, Vinted, Wallapop, eBay, Idealo) "
                     "e ogni annuncio sotto target viene verificato dall'IA prima dell'avviso.", ""]
        else:
            s = self.stato.d["settimana"]
            righe = ["🗓️ <b>Riepilogo settimanale</b>",
                     f"Annunci di SSD 1/2 TB letti: {s.get('annunci', 0)} · verificati dall'IA: "
                     f"{s.get('verifiche', 0)} · avvisi: {s.get('avvisi', 0)}"]
            motivi = [(s.get("scartati_profilo_sospetto", 0), "profilo Vinted sospetto"),
                      (s.get("scartati_modello_falso", 0), "modello inesistente"),
                      (s.get("scartati_ia", 0), "bocciati dall'IA (non SSD interno, falso, difetti...)")]
            tot = sum(n for n, _ in motivi)
            righe.append(f"🚫 Scartati: {tot}" + (" (" + " · ".join(f"{n} {m}" for n, m in motivi if n) + ")"
                                                   if tot else ""))
            righe.append("")
        righe.append("🎯 Target (spedizione inclusa):")
        righe += [f"• {esc(p['nome'])}: <b>{fmt_euro(p['target'])}</b>" for p in self.prodotti]
        self.tg.invia("\n".join(righe))


def carica_env(path: Path):
    """Legge un file .env (CHIAVE=valore) se esiste; le variabili già impostate vincono."""
    if not path.exists():
        return
    for riga in path.read_text(encoding="utf-8-sig").splitlines():
        riga = riga.strip()
        if not riga or riga.startswith("#") or "=" not in riga:
            continue
        k, v = riga.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv=None) -> int:
    # console di Windows (cp1252): le emoji nel log non devono far fallire il giro
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    carica_env(ROOT.parent / ".env")
    carica_env(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test-telegram", action="store_true")
    args = ap.parse_args(argv)

    tg = Telegram(dry_run=args.dry_run)
    if args.test_telegram:
        tg.invia("✅ Test riuscito: il bot annunci SSD riesce a scriverti su Telegram.")
        return 0

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    stato = Stato(ROOT / "data" / "stato.json")
    run = Esecuzione(cfg, stato, tg)
    primo_avvio = not stato.get_meta("primo_avvio")

    annunci: list[Annuncio] = []
    try:
        annunci = run.raccogli()
        print(f"Annunci raccolti: {len(annunci)}")
        run.avvisa(run.valuta(annunci))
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
        stato.azzera_settimana()

    stato.set_meta("ultima_esecuzione", ora_iso())
    stato.salva()
    if run.ia:
        print(f"Verifiche IA ({run.ia.modello}): {run.ia.chiamate}")
    # una riga di statistiche per giro, letta dalla dashboard (statistiche.py)
    per_fonte: dict[str, int] = {}
    for a in annunci:
        per_fonte[a.fonte] = per_fonte.get(a.fonte, 0) + 1
    print("STAT " + json.dumps({
        "raccolti": len(annunci), "per_fonte": per_fonte, **run.stat,
        "verifiche": run.ia.chiamate if run.ia else 0,
        "token_in": getattr(run.ia, "token_in", 0), "token_out": getattr(run.ia, "token_out", 0),
        "rinviati": run.rinviati, "messaggi": tg.inviati,
        "fonti_ko": sorted(f for f, e in run.esiti.items() if not any(e)),
    }, ensure_ascii=False))
    if run.rinviati:
        print(f"Annunci rinviati al prossimo giro (IA non disponibile o limite raggiunto): {run.rinviati}")
    print(f"Fatto. Messaggi inviati: {tg.inviati}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
