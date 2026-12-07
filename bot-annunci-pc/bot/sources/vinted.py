"""Vinted.it: pagina pubblica di ricerca (dati Next.js in self.__next_f.push)."""
from __future__ import annotations

import json
import re
from urllib.parse import quote, urljoin

from ..common import Annuncio, Http, euro

BASE = "https://www.vinted.it"
URL = BASE + "/catalog?search_text={q}&order=newest_first"


def _flight(html: str) -> str:
    parti = []
    for c in re.findall(r"self\.__next_f\.push\((\[.*?\])\)</script>", html, re.S):
        try:
            j = json.loads(c)
        except ValueError:
            continue
        if len(j) > 1 and isinstance(j[1], str):
            parti.append(j[1])
    return "".join(parti)


def _importo(v) -> float | None:
    if isinstance(v, dict):
        v = v.get("amount")
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return euro(str(v))


def commissione_stimata(prezzo: float) -> float:
    """Commissione Vinted ("protezione acquisti") quando manca nei dati: 5% del prezzo + 0,70 €.
    Formula ricavata dagli annunci reali (es. 600 € -> serviceFee 30,70 €)."""
    return round(prezzo * 0.05 + 0.70, 2)


def parse(html: str) -> list[Annuncio]:
    flight = _flight(html)
    if not flight:
        raise RuntimeError("Vinted: struttura pagina cambiata o accesso bloccato (dati Next.js assenti)")
    dec = json.JSONDecoder()
    out: dict[str, Annuncio] = {}
    for m in re.finditer(r'"productItem":\s*\{', flight):
        try:
            it, _ = dec.raw_decode(flight, m.end() - 1)
        except ValueError:
            continue
        iid = str(it.get("id") or "")
        titolo = it.get("title") or ""
        # prezzo totale = prezzo + commissione Vinted (spedizione esclusa)
        prezzo = _importo(it.get("totalItemPrice"))
        if prezzo is None and _importo(it.get("price")):
            base = _importo(it.get("price"))
            prezzo = base + (_importo(it.get("serviceFee")) or commissione_stimata(base))
        if not (iid and titolo and prezzo) or iid in out:
            continue
        box = it.get("itemBox") or {}
        cond = box.get("secondLine") if isinstance(box.get("secondLine"), str) else ""
        out[iid] = Annuncio(
            fonte="Vinted",
            id=iid,
            titolo=titolo,
            prezzo=prezzo,
            spedizione=0.0,  # non indicata nella ricerca: si paga a parte
            url=urljoin(BASE, it.get("url") or f"/items/{iid}"),
            negozio=bool((it.get("user") or {}).get("isBusiness")),
            venditore=str((it.get("user") or {}).get("id", "")),
            condizione=cond,
        )
    return list(out.values())


def url_ricerca(query: str, prezzo_min: float | None = None, prezzo_max: float | None = None) -> str:
    """Senza filtri la ricerca (96 risultati) è piena di cover e accessori a pochi euro, e
    per i telefoni di annunci troppo cari: gli annunci utili non ci rientrano mai.
    La fascia di prezzo filtrata direttamente su Vinted restituisce solo annunci utili."""
    url = URL.format(q=quote(query))
    if prezzo_min:
        url += f"&price_from={int(prezzo_min)}"
    if prezzo_max:
        url += f"&price_to={int(prezzo_max) + 1}"
    return url


def cerca(http: Http, query: str, prezzo_min: float | None = None,
          prezzo_max: float | None = None) -> list[Annuncio]:
    r = http.get(url_ricerca(query, prezzo_min, prezzo_max))
    return parse(r.text)


def _oggetto(testo: str, pattern: str):
    """Decodifica il JSON che inizia alla fine del match (ultimo carattere: { oppure [)."""
    m = re.search(pattern, testo)
    if not m:
        return None
    try:
        return json.JSONDecoder().raw_decode(testo, m.end() - 1)[0]
    except ValueError:
        return None


def parse_dettagli(html: str, a: Annuncio) -> Annuncio:
    """Completa l'annuncio con i dati della sua pagina: descrizione, recensioni del
    venditore, numero di foto, spedizione più economica. I campi assenti restano None."""
    f = _flight(html)
    if not f:
        raise RuntimeError("Vinted: pagina annuncio senza dati (struttura cambiata o accesso bloccato)")
    iid = re.escape(a.id)
    ld = _oggetto(f, r'"jsonLd":\s*\{')
    if isinstance(ld, dict) and isinstance(ld.get("description"), str):
        a.descrizione = ld["description"]
    m = re.search(r'"feedback_count":(\d+),[^{}]*?"item_id":"' + iid + '"', f)
    if m:
        a.feedback = int(m.group(1))
    foto = _oggetto(f, r'"item_id":"' + iid + r'","photos":\[')
    if isinstance(foto, list):
        a.foto = len(foto)
        a.immagini = [p["url"] for p in foto if isinstance(p, dict) and p.get("url")]
    sped = _oggetto(f, r'"shipping":\{(?="type":"shipping")')
    if isinstance(sped, dict):
        # prezzo finale (con eventuale promo) dell'opzione più economica; altrimenti quello pieno
        v = _importo(sped.get("finalPrice"))
        a.spedizione_min = v if v is not None else _importo(sped.get("originalPrice"))
    return a


def dettagli(http: Http, a: Annuncio) -> Annuncio:
    r = http.get(a.url)
    return parse_dettagli(r.text, a)
