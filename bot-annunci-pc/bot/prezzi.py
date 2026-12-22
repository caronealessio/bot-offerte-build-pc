"""Prezzi: costo reale per l'acquirente, fascia di ricerca ed etichetta dell'avviso."""
from __future__ import annotations

from .common import Annuncio

# Vinted: spedizione quando la pagina dell'annuncio non la indica (punto di ritiro, pacco piccolo)
SPEDIZIONE_VINTED_STIMATA = 3.50

# Wallapop: i risultati non danno spedizione né commissione "Protezione acquisti" (a carico di chi compra).
# Stime prudenti (22/12/2026): spedizione piccolo pacco dall'Italia ~3-4 €, dalla Spagna (BRT) di più;
# protezione circa il 5% del prezzo, minimo 1 €.
SPEDIZIONE_WALLAPOP_IT = 4.00
SPEDIZIONE_WALLAPOP_ESTERO = 8.00
PROTEZIONE_WALLAPOP = 0.05
PROTEZIONE_WALLAPOP_MIN = 1.00


def extra_wallapop(a: Annuncio) -> tuple[float, float]:
    """(spedizione stimata, protezione acquisti stimata) di un annuncio Wallapop."""
    sped = SPEDIZIONE_WALLAPOP_ESTERO if a.luogo.endswith(")") or a.luogo in ("Spagna", "Portogallo") \
        else SPEDIZIONE_WALLAPOP_IT
    return sped, round(max(a.prezzo * PROTEZIONE_WALLAPOP, PROTEZIONE_WALLAPOP_MIN), 2)


def costo(a: Annuncio) -> float:
    """Quanto paga davvero l'acquirente. Per Vinted: prezzo + commissione (già in a.totale)
    + spedizione più economica (o stimata, se la pagina dell'annuncio non è stata letta).
    Per Wallapop: prezzo + spedizione e protezione acquisti stimate."""
    if a.fonte == "Vinted":
        sped = a.spedizione_min if a.spedizione_min is not None else SPEDIZIONE_VINTED_STIMATA
        return round(a.totale + sped, 2)
    if a.fonte == "Wallapop":
        return round(a.totale + sum(extra_wallapop(a)), 2)
    return a.totale


def fascia(prodotti: list[dict], tb: int | None, regole: dict) -> tuple[float, float]:
    """Fascia di prezzo per una ricerca (min, max): dal minimo sensato al target più alto.
    tb=None: tutte le capienze."""
    targets = [p["target"] for p in prodotti if tb is None or p["tb"] == tb] or [p["target"] for p in prodotti]
    return round(min(targets) * regole["minimo_su_target"], 2), max(targets)


def etichetta(prodotto: dict, totale: float, regole: dict) -> str:
    if totale < prodotto["target"] * regole["soglia_truffa"]:
        return "🔴 POSSIBILE TRUFFA"
    return f"🎯 Sotto target ({prodotto['target']:.0f} €)"
