"""Prezzi: costo reale per l'acquirente, fascia di ricerca ed etichetta dell'avviso."""
from __future__ import annotations

from .common import Annuncio

# Vinted: spedizione quando la pagina dell'annuncio non la indica (punto di ritiro, pacco piccolo)
SPEDIZIONE_VINTED_STIMATA = 3.50


def costo(a: Annuncio) -> float:
    """Quanto paga davvero l'acquirente. Per Vinted: prezzo + commissione (già in a.totale)
    + spedizione più economica (o stimata, se la pagina dell'annuncio non è stata letta)."""
    if a.fonte == "Vinted":
        sped = a.spedizione_min if a.spedizione_min is not None else SPEDIZIONE_VINTED_STIMATA
        return round(a.totale + sped, 2)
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
