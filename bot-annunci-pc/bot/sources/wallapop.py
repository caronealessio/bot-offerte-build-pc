"""Wallapop: API pubblica di ricerca usata dal sito (api.wallapop.com/api/v3/search).

La ricerca è nazionale ma mescola annunci italiani e spagnoli (titoli già tradotti in italiano).
Si tengono solo gli annunci acquistabili su Wallapop (spedizione col pagamento protetto):
`is_shippable=true` nella ricerca (filtra solo in parte) e controllo `shipping` sui risultati.
Il costo di spedizione non è nei risultati: spedizione 0 = "non indicata".
Niente condizione né recensioni nei risultati. `order_by=newest` restituisce 0 risultati:
si usa l'ordinamento predefinito (pertinenza), con la fascia di prezzo per togliere gli accessori.
"""
from __future__ import annotations

from urllib.parse import urlencode

from ..common import Annuncio, Http

URL = "https://api.wallapop.com/api/v3/search"
URL_ANNUNCIO = "https://it.wallapop.com/item/{slug}"
# centro Italia: la ricerca resta nazionale, la posizione serve solo come parametro obbligatorio
LAT, LON = 41.9028, 12.4964
HEADERS = {
    "Accept": "application/json",
    "X-DeviceOS": "0",
    "Origin": "https://it.wallapop.com",
    "Referer": "https://it.wallapop.com/",
}
PAESI = {"ES": "Spagna", "PT": "Portogallo"}


def url_ricerca(query: str, prezzo_min: float | None = None, prezzo_max: float | None = None) -> str:
    params = {"source": "search_box", "keywords": query, "latitude": LAT, "longitude": LON,
              "is_shippable": "true"}
    if prezzo_min:
        params["min_sale_price"] = int(prezzo_min)
    if prezzo_max:
        params["max_sale_price"] = int(prezzo_max)
    return f"{URL}?{urlencode(params)}"


def parse(data: dict) -> list[Annuncio]:
    try:
        items = data["data"]["section"]["payload"]["items"]
    except (KeyError, TypeError):
        raise RuntimeError("Wallapop: struttura della risposta cambiata (items assente)") from None
    out: list[Annuncio] = []
    for it in items:
        if (it.get("reserved") or {}).get("flag"):
            continue  # riservato a un altro acquirente
        prezzo = (it.get("price") or {}).get("amount")
        if not prezzo or not it.get("web_slug"):
            continue
        loc = it.get("location") or {}
        paese = loc.get("country_code", "IT")
        sped = it.get("shipping") or {}
        spedibile = bool(sped.get("item_is_shippable") and sped.get("user_allows_shipping"))
        if not spedibile:
            continue  # non acquistabile su Wallapop (solo ritiro / contatto diretto)
        luogo = loc.get("city", "")
        if paese != "IT":
            luogo = f"{luogo} ({PAESI.get(paese, paese)})" if luogo else PAESI.get(paese, paese)
        out.append(Annuncio(
            fonte="Wallapop",
            id=str(it.get("id", "")),
            titolo=it.get("title", "") or "",
            prezzo=float(prezzo),
            spedizione=0.0,  # costo non nei risultati
            url=URL_ANNUNCIO.format(slug=it["web_slug"]),
            luogo=luogo,
            descrizione=it.get("description", "") or "",
            venditore=str(it.get("user_id", "")),
            negozio=bool((it.get("is_top_profile") or {}).get("flag")),
            condizione="ricondizionato" if (it.get("is_refurbished") or {}).get("flag") else "",
            immagini=[u for u in ((im.get("urls") or {}).get("big") for im in it.get("images") or []) if u],
        ))
    return out


def cerca(http: Http, query: str, prezzo_min: float | None = None,
          prezzo_max: float | None = None) -> list[Annuncio]:
    r = http.get(url_ricerca(query, prezzo_min, prezzo_max), headers=HEADERS)
    return parse(r.json())
