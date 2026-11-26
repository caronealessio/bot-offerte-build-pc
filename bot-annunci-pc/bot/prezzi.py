"""Calcolo riferimenti, tetti ed etichette."""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass

from .common import Annuncio, Offerta
from .matching import corrisponde

# Un'offerta del nuovo sotto il 50% della mediana delle offerte valide è un errore
PREZZO_MIN_SU_MEDIANA_OFFERTE = 0.5


@dataclass
class Riferimenti:
    nuovo_oggi: float | None
    mediana_nuovo: float | None    # mediana 30 gg del minimo giornaliero
    mediana_usato: float | None    # mediana 30 gg degli annunci usati
    tetto_usato: float | None
    base: str                      # "nuovo" oppure "usato" (se manca il nuovo)

    @property
    def rif_nuovo(self) -> float | None:
        return self.mediana_nuovo or self.nuovo_oggi


def migliore_offerta(prodotto: dict, offerte: list[Offerta], cfg_negozi: dict) -> Offerta | None:
    escludi = {n.lower() for n in cfg_negozi.get("escludi", [])}
    valide = []
    for o in offerte:
        if not o.disponibile or any(e in o.negozio.lower() for e in escludi):
            continue
        if not corrisponde(prodotto, o.titolo):
            continue
        if o.stelle is not None and o.stelle < cfg_negozi.get("stelle_minime", 0):
            continue
        if o.recensioni is not None and o.recensioni < cfg_negozi.get("recensioni_minime", 0):
            continue
        valide.append(o)
    if len(valide) >= 3:
        # scarta prezzi assurdi (accessori o inserzioni sbagliate sfuggiti al filtro)
        med = statistics.median(o.totale for o in valide)
        valide = [o for o in valide if o.totale >= med * PREZZO_MIN_SU_MEDIANA_OFFERTE]
    return min(valide, key=lambda o: o.totale) if valide else None


def calcola_riferimenti(nuovo_oggi, mediana_nuovo, mediana_usato, regole) -> Riferimenti:
    rif = mediana_nuovo or nuovo_oggi
    if rif:
        tetto = rif * regole["usato_max_su_nuovo"]
        if mediana_usato:
            tetto = min(tetto, mediana_usato)
        return Riferimenti(nuovo_oggi, mediana_nuovo, mediana_usato, round(tetto, 2), "nuovo")
    if mediana_usato:
        # Nuovo non disponibile (es. CPU fuori produzione): si usa solo l'usato
        return Riferimenti(nuovo_oggi, mediana_nuovo, mediana_usato, mediana_usato, "usato")
    return Riferimenti(nuovo_oggi, mediana_nuovo, mediana_usato, None, "nessuno")


def valuta_usato(a: Annuncio, rif: Riferimenti, regole: dict) -> tuple[bool, str, float | None]:
    """Ritorna (da_avvisare, etichetta, rapporto_sul_nuovo)."""
    tot = a.totale
    if rif.base == "nuovo":
        r = tot / rif.rif_nuovo
        if r < regole["soglia_truffa"]:
            return True, "🔴 POSSIBILE TRUFFA", r
        if r < regole["soglia_affare"]:
            return True, "🟡 Affare, da verificare", r
        if tot <= rif.tetto_usato:
            return True, "✅ Buon prezzo", r
        return False, "", r
    if rif.base == "usato":
        # 50%/60% del nuovo ≈ 75%/85% della mediana dell'usato
        r = tot / rif.mediana_usato
        if r < 0.75:
            return True, "🔴 POSSIBILE TRUFFA (rispetto all'usato)", None
        if r < 0.85:
            return True, "🟡 Affare, da verificare (rispetto all'usato)", None
        if tot <= rif.tetto_usato:
            return True, "✅ Sotto la mediana dell'usato", None
        return False, "", None
    return False, "", None


# --- Prodotti a "target" (telefoni): solo nuovo o ricondizionato eccellente ---------
EBAY_NUOVO = {"1000", "1500"}             # Nuovo, Nuovo: altro
EBAY_RICONDIZIONATO = {"2000", "2010"}    # Ricondizionato certificato, Ricondizionato - Eccellente
_COME_NUOVO = r"come nuovo|comme neuf|wie neu|como nuevo|like new"
_NUOVO = r"\b(nuovo|neuf|neu|nuevo|new)\b"
_RICOND_BASSO = r"grado\s?[bc]\b|\bbuono\b|buone condizioni|discret|segni|graffi"


def stato_prodotto(a: Annuncio) -> str | None:
    """'nuovo', 'ricondizionato' (eccellente) oppure None se l'annuncio non rientra."""
    if a.fonte == "eBay":
        if a.condizione_id in EBAY_NUOVO:
            return "nuovo"
        if a.condizione_id in EBAY_RICONDIZIONATO:
            return "ricondizionato"
        return None
    if a.fonte == "AliExpress":
        return None  # telefoni "nuovi" sotto prezzo da venditori esteri: troppi falsi
    testo = (a.titolo + " " + a.descrizione).lower()
    cond = a.condizione.strip().lower()
    nuovo = bool(re.search(_NUOVO, cond)) and not re.search(_COME_NUOVO, cond)
    if re.search(r"ricondizionat|refurbish|reconditionn|generalüberholt|reacondicionad", testo):
        if (nuovo or re.search(_COME_NUOVO, cond)) and not re.search(_RICOND_BASSO, testo):
            return "ricondizionato"
        return None
    return "nuovo" if nuovo else None


def valuta_target(a: Annuncio, stato: str, target: dict, rif: Riferimenti, regole: dict):
    """Avvisa per qualsiasi annuncio sotto il target della sua condizione.
    Ritorna (da_avvisare, etichetta, rapporto_sul_nuovo)."""
    limite = target.get(stato)
    if not limite or a.totale > limite:
        return False, "", None
    r = a.totale / rif.rif_nuovo if rif.rif_nuovo else None
    if r is not None and r < regole["soglia_truffa"]:
        return True, "🔴 POSSIBILE TRUFFA", r
    nome = "Nuovo" if stato == "nuovo" else "Ricondizionato eccellente"
    return True, f"🎯 {nome} sotto target ({limite:.0f} €)", r


def segnali_venditore(a: Annuncio) -> list[str]:
    s = []
    if a.fonte != "Vinted" and a.feedback is not None and a.feedback < 10:
        s.append(f"venditore con pochi feedback ({a.feedback})")
    if a.feedback_pct is not None and a.feedback_pct < 97:
        s.append(f"feedback positivi solo {a.feedback_pct:.1f}%")
    if a.fonte == "Subito" and a.spedizione is None:
        s.append("solo ritiro di persona (nessuna spedizione TuttoSubito)")
    return s


# --- Segnali specifici di Vinted -------------------------------------------
# Un "nuovo" su Vinted sotto questa quota del riferimento nuovo è sospetto
NUOVO_DA_USATO = 0.70
# Spedizione quando la pagina dell'annuncio non la indica (punto di ritiro, pacco piccolo)
SPEDIZIONE_VINTED_STIMATA = 3.50

# Parole frequenti e tipiche di ciascuna lingua (escluse quelle comuni a più lingue)
PAROLE = {
    "it": set("""il di che è per non della del delle dei degli nel nella sono ho ha molto alla al gli
        anche più solo perfetta perfetto perfettamente funzionante funziona usata usato condizioni ottime
        ottimo spedizione prezzo mai come questo questa vendo ancora garanzia scatola originale tutto
        nessun nessuno graffi mesi anno pochi utilizzata acquistata cambio upgrade venduta""".split()),
    "fr": set("""le et est les des pour avec une je vends vend très état bon bonne parfait pas du carte
        graphique sans jamais boîte fonctionne utilisé achetée mois aucun aucune rien dire""".split()),
    "de": set("""der die das und ist mit nicht ich ein eine für sehr guter gutem zustand grafikkarte
        verkaufe keine auch wurde funktioniert originalverpackung""".split()),
    "es": set("""el y es para muy estado tarjeta gráfica funciona perfecto sin caja nunca está uso los las""".split()),
    "en": set("""the and is with for of very condition card works working used never box great it""".split()),
}
MIN_PAROLE_LINGUA = 8  # sotto questa lunghezza la descrizione non basta per giudicare


def descrizione_italiana(testo: str) -> bool | None:
    """True/False se la lingua è riconoscibile, None se il testo è troppo corto o ambiguo.
    Euristica: conta le parole tipiche di ogni lingua; è "non italiana" solo se un'altra
    lingua ha almeno 2 parole riconosciute e più dell'italiano."""
    parole = re.findall(r"[a-zà-öø-ÿ]+", (testo or "").lower())
    if len(parole) < MIN_PAROLE_LINGUA:
        return None
    conti = {lingua: sum(w in voc for w in parole) for lingua, voc in PAROLE.items()}
    altra = max(v for k, v in conti.items() if k != "it")
    if altra >= 2 and altra > conti["it"]:
        return False
    if conti["it"] >= 2:
        return True
    return None


def totale_vinted(a: Annuncio) -> float:
    """Costo reale per l'acquirente: articolo + commissione Vinted (già in a.totale) + spedizione minima."""
    sped = a.spedizione_min if a.spedizione_min is not None else SPEDIZIONE_VINTED_STIMATA
    return round(a.totale + sped, 2)


def segnali_vinted(a: Annuncio, rif_nuovo: float | None) -> list[str]:
    """Segnali ⚠️ aggiuntivi per Vinted (non cambiano l'etichetta)."""
    if a.fonte != "Vinted":
        return []
    s = []
    if a.feedback == 0:
        s.append("venditore senza recensioni (0)")
    if (rif_nuovo and a.condizione.lower().startswith("nuovo")
            and totale_vinted(a) < rif_nuovo * NUOVO_DA_USATO):
        s.append("nuovo a prezzo da usato")
    if descrizione_italiana(a.descrizione) is False:
        s.append("descrizione non in italiano")
    if a.foto == 1:
        s.append("una sola foto")
    return s
