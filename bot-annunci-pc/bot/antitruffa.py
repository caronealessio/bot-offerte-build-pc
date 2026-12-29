"""Filtro anti-truffa (29/12/2026): modelli di SSD inesistenti e profili Vinted sospetti.

Schema da bloccare su Vinted: profilo nuovo, 0 recensioni, 1-3 vestiti economici per bambini
"per sembrare normale" più un SSD molto sottocosto.
Nessuna chiamata di rete qui: il profilo lo legge `sources/vinted.profilo()`.
Soglie, parole, categorie e modelli stanno in config.yaml (sezione `antitruffa`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Articolo:
    """Un altro articolo in vendita dallo stesso venditore."""
    id: str
    titolo: str
    taglia: str = ""       # es. "18-24 mesi / 86 cm"
    prezzo: float | None = None
    categoria: str = ""    # codice Vinted, se noto


@dataclass
class Profilo:
    """Dati pubblici di un venditore Vinted."""
    id: str
    nome: str = ""
    recensioni: int = 0
    valutazione: float | None = None   # stelle 0-5 (None senza recensioni)
    verifiche: list[str] = field(default_factory=list)  # "email", "facebook", "google"...
    foto: bool = False
    paese: str = ""
    n_articoli: int = 0                 # articoli in vendita in totale (compreso l'SSD)
    articoli: list[Articolo] = field(default_factory=list)
    categorie: dict[str, int] = field(default_factory=dict)  # codice categoria del guardaroba -> articoli


@dataclass
class Esito:
    scarta: bool = False
    motivo: str = ""                    # perché è scartato (per log e riepilogo)
    tipo: str = ""                      # "modello_falso" | "profilo_sospetto"
    righe: list[str] = field(default_factory=list)  # righe da aggiungere all'avviso


# ---------------------------------------------------------------- modelli falsi
def _compatto(t: str) -> str:
    """Minuscolo, senza spazi, trattini e trattini bassi: "990 EVO-Plus" -> "990evoplus"."""
    return re.sub(r"[\s\-_]+", "", (t or "").lower())


def _capienza_rx(c: str) -> str:
    n = int(re.match(r"\d+", c).group(0))
    return rf"(?<![\d.,]){n}(tb|to)|(?<!\d){n * 1000}gb?|(?<!\d){n * 1024}gb?"


def modello_falso(testo: str, cfg: dict) -> str | None:
    """Nome del modello inesistente trovato nel testo (con o senza spazi), altrimenti None."""
    t = _compatto(testo)
    for m in cfg.get("modelli_falsi") or []:
        rx = r"(?<![0-9])" + re.escape(_compatto(m["nome"]))
        if m.get("tranne"):
            rx += f"(?!{re.escape(_compatto(m['tranne']))})"
        if not re.search(rx, t):
            continue
        if m.get("solo_capienza") and not re.search(_capienza_rx(m["solo_capienza"]), t):
            continue
        return m["nome"] + (f" {m['solo_capienza']}" if m.get("solo_capienza") else "")
    return None


# ---------------------------------------------------------------- vestiti per bambini
def _taglia_bambino(taglia: str, cfg: dict) -> bool:
    t = (taglia or "").lower()
    if any(re.search(rx, t) for rx in cfg.get("taglie_bambini") or []):
        return True
    lo, hi = cfg.get("altezza_bambini_cm", [50, 164])
    return any(lo <= int(n) <= hi for n in re.findall(r"(\d{2,3})\s?cm\b", t))


def vestito_bambini(a: Articolo, cfg: dict) -> bool:
    """Categoria prima (se nota); altrimenti taglia da bambino o parole nel titolo.
    "robe" non è tra le parole (c'è anche da donna): conta solo con una taglia da bambino."""
    if a.categoria:
        cat = a.categoria.upper()
        if any(cat.startswith(c) for c in cfg.get("categorie_bambini") or []):
            return True
    if _taglia_bambino(a.taglia, cfg):
        return True
    t = a.titolo.lower()
    return any(re.search(rf"\b{re.escape(p)}\b", t) for p in cfg.get("parole_bambini") or [])


def vestiti_bambini(p: Profilo, cfg: dict, escludi: str = "") -> int:
    """Quanti vestiti per bambini ha in vendita il venditore (l'annuncio dell'SSD escluso).
    Le categorie del guardaroba (codici Vinted) vengono prima; taglie e parole coprono
    le categorie non riconosciute."""
    da_categorie = sum(n for c, n in p.categorie.items()
                       if any(c.upper() == x for x in cfg.get("categorie_bambini") or []))
    da_testo = sum(vestito_bambini(a, cfg) for a in p.articoli if a.id != escludi)
    return max(da_categorie, da_testo)


# ---------------------------------------------------------------- regole sul profilo
def valuta_profilo(p: Profilo | None, totale: float, nuovo: float | None, cfg: dict,
                   escludi: str = "") -> Esito:
    """Regole decise con Alessio (29/12/2026). totale = prezzo con commissione Vinted.
    1. scarta: 0 recensioni + vestiti per bambini + al massimo `max_articoli` articoli
       + prezzo < `soglia_nuovo` del nuovo (eccezione voluta a "sotto il 50% si avvisa sempre");
    2. "🔴 Profilo sospetto": 0 recensioni + almeno `segnali_minimi` segnali;
    3. vestiti per bambini non penalizzati con >= 10 recensioni e valutazione >= 4,5;
    4. profilo non leggibile: niente scarto, "⚠️ Venditore non verificato"."""
    if p is None:
        return Esito(righe=["⚠️ <b>Venditore non verificato</b>: profilo Vinted non leggibile, controllalo prima di comprare"])
    affidabile = (p.recensioni >= cfg.get("recensioni_affidabili", 10)
                  and (p.valutazione or 0) >= cfg.get("valutazione_affidabile", 4.5))
    bambini = 0 if affidabile else vestiti_bambini(p, cfg, escludi)
    quota = totale / nuovo if nuovo else None
    sottocosto = quota is not None and quota < cfg.get("soglia_nuovo", 0.5)
    if p.recensioni > 0:
        return Esito()

    if bambini and p.n_articoli <= cfg.get("max_articoli", 5) and sottocosto:
        return Esito(scarta=True, tipo="profilo_sospetto",
                     motivo=f"profilo sospetto: 0 recensioni, {bambini} vestiti per bambini, "
                            f"{p.n_articoli} articoli, prezzo al {quota:.0%} del nuovo")
    segnali = []
    if set(p.verifiche) == {"email"}:
        segnali.append("solo e-mail verificata")
    if not p.foto:
        segnali.append("nessuna foto profilo")
    if bambini:
        segnali.append(f"vestiti per bambini tra gli altri articoli ({bambini})")
    if sottocosto:
        segnali.append(f"prezzo al {quota:.0%} del nuovo")
    if len(segnali) >= cfg.get("segnali_minimi", 2):
        return Esito(righe=["🔴 <b>Profilo sospetto</b>: " + " · ".join(["0 recensioni"] + segnali)])
    return Esito()


def valuta(testo: str, totale: float, nuovo: float | None, cfg: dict, vinted: bool = False,
           profilo: Profilo | None = None, escludi: str = "") -> Esito:
    """Prima il modello (vale per tutte le fonti), poi il profilo (solo Vinted)."""
    falso = modello_falso(testo, cfg)
    if falso:
        return Esito(scarta=True, tipo="modello_falso", motivo=f"modello inesistente: {falso}")
    if not vinted:
        return Esito()
    return valuta_profilo(profilo, totale, nuovo, cfg, escludi)
