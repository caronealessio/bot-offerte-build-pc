"""Primo filtro sul titolo (gratis, prima dell'IA): è un SSD da 1 o 2 TB? Di che tipo può essere?

Il filtro è largo apposta: nel dubbio l'annuncio passa e decide l'IA.
Scarta solo ciò che di sicuro non è un SSD interno singolo da 1/2 TB.
"""
from __future__ import annotations

import re

# deve comparire almeno una di queste parole
_SSD = r"\bssd|nvme|\bm\.?2\b|stato solido|solid state|\bsn\d{3}|\b(9[0-9]0|8[67]0)\s?(pro|evo)"

# capienze: "2TB", "2 tb", "2000GB", "2048 gb", "1To" (francese), "1000GB"...
_TB = {
    2: r"(?<![\d.,])2\s?(tb|to|t)\b|\b(1920|2000|2048)\s?gb?\b",
    1: r"(?<![\d.,])1\s?(tb|to|t)\b|\b(960|1000|1024)\s?gb?\b",
}

# tipi: NVMe ("nvme", "pcie", "gen4", modelli noti) e SATA ("sata", "2,5", modelli noti)
_NVME = (r"nvme|pci-?e|\bgen\s?[345]\b|\bm\.?2\b|\b(9[0-9]0|9100)\s?(pro|evo)|\bsn\d{3}|\bp[35]\b|p310|p3 plus|t[57]00|"
         r"\bnv[1-3]\b|kc3000|fury renegade|\bmp\d{2}|nm\d{3}|xpg|sabrent rocket")
_SATA = r"\bsata|2[.,]5|\b8[67]0\s?(evo|qvo)|mx500|bx500|\ba400\b|\bwd blue\b(?!.*sn)|\bsa510|\bkc600"

# certamente non un SSD interno singolo: esterni, box, adattatori, computer interi, lotti
ESCLUSIONI = [
    r"estern[oi]", r"external", r"extern[oe]?\b", r"portable", r"port[aá]til\b",
    r"(?<!per )(?<!da )(?<!pc )portatil[ei]\b",  # "SSD portatile" = esterno; "SSD per portatile" = interno da laptop
    r"\busb\b", r"type-?c\b",
    r"thunderbolt",
    r"enclosure", r"\bbox\b", r"\bcase\b", r"alloggiament", r"\bcustodi", r"adattator", r"adapter",
    r"\bdock", r"\briser\b", r"dissipator\w* (per|for)",
    r"\bnas\b", r"notebook", r"laptop", r"macbook", r"\bimac\b", r"mac ?mini", r"\bpc\b", r"computer",
    r"desktop", r"workstation", r"\bram\b", r"\bi[3579]\b", r"ryzen", r"intel core", r"\bserver\b", r"\bps[45]\b(?!.*\bssd)", r"\bconsole\b",
    r"hard ?(dis[ck]|drive)", r"\bhdd\b", r"\bmsata\b", r"\b(2230|2242)\b", r"steam ?deck", r"\brog ally\b",
    r"\blott[oi]\b", r"\blot de\b", r"\bstock\b", r"\b\d\s?x\s?[12]\s?tb\b", r"\bkit\b",
    r"\b(3|4|8)\s?tb\b", r"\b(120|128|240|250|256|480|500|512)\s?gb?\b",
    r"\bcerco\b", r"\bcompro\b",
]


def _norm(t: str) -> str:
    t = re.sub(r"\s+", " ", (t or "").lower())
    return t.replace("&amp;", "&")


def capienze(titolo: str) -> set[int]:
    """Capienze (1 e/o 2 TB) scritte nel titolo."""
    t = _norm(titolo)
    return {tb for tb, rx in _TB.items() if re.search(rx, t)}


def tipi_possibili(titolo: str) -> set[str]:
    """Tipi compatibili con il titolo: se non dice nulla, entrambi (decide l'IA)."""
    t = _norm(titolo)
    tipi = set()
    if re.search(_NVME, t):
        tipi.add("nvme")
    if re.search(_SATA, t):
        tipi.add("sata")
    return tipi or {"nvme", "sata"}


def escluso(titolo: str) -> str | None:
    t = _norm(titolo)
    for rx in ESCLUSIONI:
        if re.search(rx, t):
            return rx
    return None


def candidati(prodotti: list[dict], titolo: str, caratteristiche: str = "") -> list[dict]:
    """Prodotti a cui l'annuncio potrebbe corrispondere, solo dal titolo.
    caratteristiche: scheda tecnica del negozio (Idealo: "SSD interno, Protocollo NVMe, M.2"), dove
    i titoli spesso non dicono "SSD" ("Crucial P310 2TB 2280"): conta per riconoscere SSD e tipo.
    Lista vuota = di sicuro non interessa (non è un SSD, capienza diversa, esterno...)."""
    t = _norm(titolo)
    tc = f"{t} {_norm(caratteristiche)}"
    if not re.search(_SSD, tc) or escluso(t):
        return []
    tb = capienze(t)
    if len(tb) != 1:  # nessuna capienza o più capienze insieme ("512GB 1TB 2TB"): annuncio generico
        return []
    tipi = tipi_possibili(tc)
    return [p for p in prodotti if p["tb"] in tb and p["tipo"] in tipi]


def da_scartare(testo: str, parole: list[str]) -> str | None:
    t = _norm(testo)
    for rx in parole:
        if re.search(rx, t):
            return rx
    return None
