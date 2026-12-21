"""Idealo.it: pagina pubblica di ricerca (risultati in JSON base64 dentro la pagina).

È la fonte del NUOVO: ogni risultato (prodotto con il prezzo più basso tra i negozi, oppure
offerta singola di un negozio) diventa un Annuncio con fonte "Idealo". Le "characteristics"
di Idealo (es. "SSD interno", "2.000 GB", "Protocollo NVMe", "M.2") finiscono nella descrizione,
così l'IA le legge. I negozi esclusi (AliExpress, Temu...: capienze false) si scartano qui.
"""
from __future__ import annotations

import base64
import json
import re
from urllib.parse import quote

from ..common import Annuncio, Http, euro

URL = "https://www.idealo.it/risultati.html?q={q}"


def parse(html: str) -> list[dict]:
    m = re.search(r"initialData\['searchResult'\]\s*=\s*\"([^\"]+)\"", html)
    if not m:
        raise RuntimeError("Idealo: struttura pagina cambiata o accesso bloccato (searchResult assente)")
    return json.loads(base64.b64decode(m.group(1))).get("items", [])


def _prezzo(it: dict) -> tuple[float | None, float]:
    prezzo = it.get("rawPrice")
    if prezzo is None:
        prezzo = euro(((it.get("offerInfo") or {}).get("formattedPrice")) or "")
    sped = euro(((it.get("shopInfo") or {}).get("shippingCosts")) or "") or 0.0
    return (float(prezzo) if prezzo else None), sped


def _negozio(it: dict) -> str:
    return ((it.get("shopInfo") or {}).get("shopName") or "").strip()


def annunci(items: list[dict], negozi_esclusi: list[str] = ()) -> list[Annuncio]:
    out = []
    escl = [n.lower() for n in negozi_esclusi]
    for it in items:
        oi = it.get("offerInfo") or {}
        negozio = _negozio(it)
        if oi.get("usedOnly") or any(n in negozio.lower() for n in escl):
            continue
        prezzo, sped = _prezzo(it)
        if not prezzo:
            continue
        href = it.get("href") or ""
        url = href if href.startswith("http") else oi.get("leadoutHref") or ""
        offerte = oi.get("offerCount")
        out.append(Annuncio(
            fonte="Idealo",
            id=str(it.get("id") or it.get("offerId") or ""),
            titolo=it.get("title") or "",
            prezzo=prezzo,
            spedizione=sped,
            url=url,
            descrizione="Caratteristiche: " + ", ".join(it.get("characteristics") or []),
            venditore=negozio + (f" (più economico tra {offerte} offerte)" if offerte and offerte > 1 else ""),
            negozio=True,
            condizione="Nuovo",
            immagini=[it["imageUrl"]] if it.get("imageUrl") else [],
        ))
    return out


def cerca(http: Http, query: str, negozi_esclusi: list[str] = ()) -> list[Annuncio]:
    r = http.get(URL.format(q=quote(query)))
    return annunci(parse(r.text), negozi_esclusi)
