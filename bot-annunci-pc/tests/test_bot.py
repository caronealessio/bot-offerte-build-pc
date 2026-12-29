"""Test offline: parser, filtro sul titolo, regole IA e giri completi simulati (senza rete né IA vera).
Esegui con:  python -m pytest -q   (oppure  python tests/test_bot.py)
"""
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):  # console di Windows: le emoji nel log
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import yaml  # noqa: E402

from bot import antitruffa as A  # noqa: E402
from bot import ia  # noqa: E402
from bot import main as M  # noqa: E402
from bot.common import Annuncio, HttpErrore, euro  # noqa: E402
from bot.matching import candidati, capienze, da_scartare, tipi_possibili  # noqa: E402
from bot.prezzi import costo, etichetta, fascia  # noqa: E402
from bot.sources import ebay, idealo, subito, vinted, wallapop  # noqa: E402
from bot.storico import VERSIONE_DATI, Stato  # noqa: E402
from bot.telegram import Telegram  # noqa: E402

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text(encoding="utf-8"))
PROD = {p["id"]: p for p in CFG["prodotti"]}
os.environ.pop("ANTHROPIC_API_KEY", None)  # i test non chiamano mai l'IA vera
for k in ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ.pop(k, None)


# ---------------------------------------------------------------- dati finti
def subito_html(items):
    data = {"props": {"pageProps": {"initialState": {"items": {"originalList": items}}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def sub_item(i, titolo, prezzo, sped="0,99", body="", cond="Come nuovo"):
    feats = {"/price": {"values": [{"key": str(prezzo)}]}}
    if sped is not None:
        feats["/item_shippable"] = {"values": [{"key": "1"}]}
        feats["/item_shipping_cost_tuttosubito"] = {"values": [{"key": sped}]}
    feats["/item_condition"] = {"values": [{"key": "20", "value": cond}]}
    return {"kind": "AdItem", "urn": f"id:ad:x:list:{i}", "subject": titolo, "body": body,
            "features": feats, "advertiser": {"userId": "1", "company": False},
            "geo": {"town": {"value": "Roma"}, "city": {"shortName": "RM"}},
            "urls": {"default": f"https://www.subito.it/informatica/x-{i}.htm"},
            "images": [{"cdnBaseUrl": f"https://images.sbito.it/{i}"}]}


def vinted_html(items):
    righe = []
    for i, (titolo, totale) in enumerate(items):
        righe.append({"id": i, "productItem": {
            "id": 100 + i, "title": titolo, "url": f"/items/{100 + i}-x",
            "price": {"amount": f"{totale - 1:.2f}", "currencyCode": "EUR"},
            "totalItemPrice": {"amount": f"{totale:.2f}", "currencyCode": "EUR"},
            "user": {"id": 7, "isBusiness": False},
            "itemBox": {"firstLine": "Samsung", "secondLine": "Ottime"}}})
    flight = '1:["$","div",null,' + json.dumps({"items": righe}) + "]"
    meta = len(flight) // 2  # i dati arrivano spezzati in più push
    return "".join(f"<script>self.__next_f.push({json.dumps([1, p])})</script>" for p in (flight[:meta], flight[meta:]))


def vinted_item_html(iid="100", feedback=4, foto=2, descrizione="SSD usato poco", sped="2.99"):
    dati = [
        {"jsonLd": {"@type": "Product", "name": "SSD", "description": descrizione}},
        {"data": {"business": False, "feedback_count": feedback, "feedback_reputation": 1, "item_id": iid, "name": "x"}},
        {"data": {"accessibility_label": "SSD", "is_closed": False, "item_id": iid,
                  "photos": [{"id": f"f{i}", "is_main": i == 0, "url": f"https://img/{i}.webp"} for i in range(foto)]}},
    ]
    if sped is not None:
        dati.append({"shipping": {"type": "shipping", "originalPrice": {"amount": "4.35"}, "finalPrice": {"amount": sped}}})
    flight = "1:" + json.dumps(dati, separators=(",", ":"))
    return f"<script>self.__next_f.push({json.dumps([1, flight])})</script>"


def vinted_profilo_html(uid="7", recensioni=0, reputazione=0, verifiche=("email",), foto=False, paese="Francia",
                        articoli=(), categorie=()):
    """Pagina /member/<id> come quella vera: utente completo, guardaroba, categorie con i conteggi.
    articoli: (id, titolo, seconda riga "taglia · condizione", prezzo totale); categorie: (codice, n)."""
    user = {"id": int(uid), "login": "venditore", "country_code": "FR", "country_title": paese,
            "item_count": len(articoli), "photo": {"url": "https://img/u.jpg"} if foto else None,
            "verification": {k: {"valid": k in verifiche, "available": True} for k in ("email", "facebook", "google")},
            "feedback_count": recensioni, "feedback_reputation": reputazione}
    items = [{"id": int(i), "title": t, "user": {"id": int(uid), "isBusiness": False},
              "totalItemPrice": {"amount": f"{pr:.2f}", "currencyCode": "EUR"},
              "itemBox": {"firstLine": "x", "secondLine": riga}} for i, t, riga, pr in articoli]
    cats = [{"id": 1000 + n, "title": c, "code": c, "photo": None, "catalogIds": [], "depth": 0,
             "itemCount": k, "catalogs": [], "parentId": -1} for n, (c, k) in enumerate(categorie)]
    dati = [{"currentUser": None, "user": user}, {"catalogs": cats},
            {"initialWardrobeItems": {"items": items, "pagination": {"totalEntries": len(items)}}}]
    flight = "1:" + json.dumps(dati, separators=(",", ":"), ensure_ascii=False)
    meta = len(flight) // 2
    return "".join(f"<script>self.__next_f.push({json.dumps([1, p])})</script>" for p in (flight[:meta], flight[meta:]))


def idealo_html(items):
    data = base64.b64encode(json.dumps({"items": items}).encode()).decode()
    return f"<script>window.csr.initialData['searchResult'] = \"{data}\";</script>"


def idealo_item(i, titolo, prezzo, negozio, sped="€ 0,00", tipo="PRODUCT", usato=False, offerte=5):
    return {"id": str(i), "type": tipo, "title": titolo, "rawPrice": prezzo,
            "characteristics": ["SSD interno", "2.000 GB", "Protocollo NVMe", "M.2"],
            "imageUrl": f"https://cdn.idealo.com/{i}.jpg",
            "href": f"https://www.idealo.it/confronta-prezzi/{i}.html",
            "offerInfo": {"usedOnly": usato, "offerCount": offerte, "leadoutHref": "https://www.idealo.it/relocator/x"},
            "shopInfo": {"shopName": negozio, "shippingCosts": sped}}


def wp_item(i, titolo, prezzo, paese="IT", spedibile=True, riservato=False, citta="Torino"):
    return {"id": f"w{i}", "user_id": "u1", "title": titolo, "description": "",
            "price": {"amount": prezzo, "currency": "EUR"}, "reserved": {"flag": riservato},
            "location": {"city": citta, "country_code": paese},
            "shipping": {"item_is_shippable": spedibile, "user_allows_shipping": spedibile},
            "web_slug": f"annuncio-{i}", "is_refurbished": {"flag": False}, "is_top_profile": {"flag": False},
            "images": [{"urls": {"small": "s", "big": f"https://cdn.wallapop.com/{i}.jpg"}}]}


def wp_json(items):
    return {"data": {"section": {"payload": {"items": items}}}, "meta": {}}


def ann(titolo, prezzo, fonte="Subito", sped=0.0, i="1", descrizione=""):
    return Annuncio(fonte=fonte, id=i, titolo=titolo, prezzo=prezzo, spedizione=sped,
                    url=f"https://x/{i}", descrizione=descrizione)


def verifica(**kw):
    base = dict(osservazioni="ok", ssd_singolo=True, tipo="nvme", formato="2280", capacita_gb=2000, piu_dischi=False,
                condizione="usato", salute=None, marca_modello="Samsung 990 Pro", probabile_falso=False, problemi=[])
    base.update(kw)
    return ia.Verifica(**base)


# ---------------------------------------------------------------- funzioni di base
def test_euro():
    assert euro("1.234,56 €") == 1234.56
    assert euro("750") == 750
    assert euro("1000") == 1000          # Subito: niente punto delle migliaia
    assert euro("12.50") == 12.5
    assert euro("0,99") == 0.99
    assert euro("€ 18,95") == 18.95


def test_config():
    assert {p["id"]: (p["tipo"], p["tb"], p["target"]) for p in CFG["prodotti"]} == {
        "nvme_2tb": ("nvme", 2, 150), "nvme_1tb": ("nvme", 1, 70),
        "sata_2tb": ("sata", 2, 100), "sata_1tb": ("sata", 1, 50)}
    assert all(p.get("attivo", True) for p in CFG["prodotti"])


# ---------------------------------------------------------------- parser
def test_parser_subito():
    ads = subito.parse(subito_html([sub_item(1, "SSD Samsung 990 Pro 2TB", 140),
                                    sub_item(2, "Crucial MX500 1TB", 40, sped=None)]))
    assert len(ads) == 1 and ads[0].totale == 140.99   # solo ritiro: scartato
    assert ads[0].immagini == ["https://images.sbito.it/1?rule=fullscreen-1x-auto"]
    u = subito.url_ricerca("ssd 2tb", "informatica", 20, 150)
    assert u.endswith("informatica/?q=ssd+2tb&order=datedesc&shp=true&ps=20&pe=150")


def test_parser_vinted():
    ads = vinted.parse(vinted_html([("Samsung 990 Pro 2TB", 120.0), ("WD SN770 1TB", 60.0)]))
    assert [a.totale for a in ads] == [120.0, 60.0] and ads[0].url == "https://www.vinted.it/items/100-x"
    a = vinted.parse_dettagli(vinted_item_html(foto=3, sped="2.99"), ads[0])
    assert a.descrizione == "SSD usato poco" and a.feedback == 4 and a.spedizione_min == 2.99
    assert a.immagini == [f"https://img/{i}.webp" for i in range(3)]
    assert costo(a) == 122.99
    a.spedizione_min = None
    assert costo(a) == 123.5   # spedizione stimata 3,50 €
    assert "price_from=10&price_to=151" in vinted.url_ricerca("ssd 2tb", 10, 150)


def test_parser_idealo():
    items = idealo.parse(idealo_html([
        idealo_item(1, "Samsung 990 Pro 2TB", 139.9, "esseshop.it", sped="€ 5,90"),
        idealo_item(2, "Kingston NV3 2TB", 120, "ebay.it", usato=True),                     # solo usato: no
        idealo_item(3, "SSD Netac 2TB", 26.19, "it.aliexpress.com", tipo="OFFER", offerte=1),  # escluso: falsi
        idealo_item(4, "Crucial P310 2TB", 145, "amazon-marketplace.it", tipo="OFFER", offerte=1),
    ]))
    out = idealo.annunci(items, CFG["negozi_esclusi"])
    assert [a.id for a in out] == ["1", "4"]
    a = out[0]
    assert a.fonte == "Idealo" and a.totale == 145.8 and a.condizione == "Nuovo" and a.negozio
    assert a.url == "https://www.idealo.it/confronta-prezzi/1.html" and a.immagini == ["https://cdn.idealo.com/1.jpg"]
    assert "Protocollo NVMe" in a.descrizione and "5 offerte" in a.venditore
    assert out[1].venditore == "amazon-marketplace.it"
    try:
        idealo.parse("<html>captcha</html>")
        assert False
    except RuntimeError:
        pass


def test_parser_wallapop():
    out = wallapop.parse(wp_json([
        wp_item(1, "SSD NVMe 2TB", 130),
        wp_item(2, "SSD NVMe 2TB", 100, spedibile=False),                  # IT solo ritiro: scartato
        wp_item(3, "SSD NVMe 2TB", 120, paese="ES", citta="Madrid"),       # ES spedibile: tenuto
        wp_item(4, "SSD NVMe 2TB", 90, paese="ES", spedibile=False),       # ES solo ritiro: scartato
        wp_item(5, "SSD NVMe 2TB", 90, riservato=True),                    # riservato: scartato
    ]))
    assert [a.id for a in out] == ["w1", "w3"]
    assert out[1].luogo == "Madrid (Spagna)"
    assert out[0].immagini == ["https://cdn.wallapop.com/1.jpg"]
    # costo: + spedizione stimata (4 € Italia, 8 € dall'estero) + protezione 5% (minimo 1 €)
    assert costo(out[0]) == 140.5     # 130 + 4 + 6,50
    assert costo(out[1]) == 134.0     # 120 + 8 + 6
    assert costo(ann("SSD 1TB", 15, fonte="Wallapop")) == 20.0  # 15 + 4 + 1 (minimo)


class FintoHttp:
    """Risponde con le pagine date, in ordine; un'eccezione nella lista viene sollevata."""

    def __init__(self, risposte):
        self.risposte, self.urls = list(risposte), []

    def get(self, url, **kw):
        self.urls.append(url)
        r = self.risposte.pop(0)
        if isinstance(r, Exception):
            raise r
        return type("R", (), {"json": lambda self, d=r: d})()


def test_wallapop_pagine():
    def pagina(i, nxt):
        d = wp_json([wp_item(i, "SSD NVMe 2TB", 100)])
        d["meta"] = {"next_page": nxt} if nxt else {}
        return d
    http = FintoHttp([pagina(1, "t2"), pagina(2, "t3"), pagina(3, None)])
    out = wallapop.cerca(http, "ssd 2tb", 20, 150)
    assert [a.id for a in out] == ["w1", "w2", "w3"]
    assert http.urls[1] == "https://api.wallapop.com/api/v3/search?next_page=t2"
    # limite di pagine
    http = FintoHttp([pagina(i, f"t{i + 1}") for i in range(1, 21)])
    assert len(wallapop.cerca(http, "ssd 2tb")) == wallapop.PAGINE
    # errore dopo la prima pagina: si tengono i risultati letti
    http = FintoHttp([pagina(1, "t2"), HttpErrore("HTTP 403", 403)])
    assert [a.id for a in wallapop.cerca(http, "ssd 2tb")] == ["w1"]
    # errore sulla prima pagina: si propaga (salute fonti)
    http = FintoHttp([HttpErrore("HTTP 403", 403)])
    try:
        wallapop.cerca(http, "ssd 2tb")
        assert False
    except HttpErrore:
        pass


def test_parser_ebay():
    data = {"itemSummaries": [{"itemId": "v1|1|0", "title": "Samsung 870 EVO 1TB", "price": {"value": "40.00", "currency": "EUR"},
                               "shippingOptions": [{"shippingCost": {"value": "5.90"}}], "conditionId": "3000",
                               "seller": {"username": "pippo", "feedbackScore": 30, "feedbackPercentage": "99.5"},
                               "itemWebUrl": "https://ebay.it/itm/1", "image": {"imageUrl": "i0"}}]}
    a = ebay.parse(data)[0]
    assert a.totale == 45.9 and a.feedback == 30 and a.immagini == ["i0"]


# ---------------------------------------------------------------- filtro sul titolo
def test_capienze_e_tipi():
    assert capienze("Samsung 990 Pro 2TB") == {2}
    assert capienze("WD SN770 2 TB") == {2}
    assert capienze("Crucial MX500 1000GB") == {1}
    assert capienze("Kingston 1024 GB") == {1}
    assert capienze("SSD 1To Samsung") == {1}
    assert capienze("SSD 512GB") == set()
    assert capienze("Seagate 12TB") == set() and capienze("SSD 1.2TB") == set()
    assert tipi_possibili("Samsung 990 Pro 2TB") == {"nvme"}
    assert tipi_possibili("SSD M.2 NVMe 1TB") == {"nvme"}
    assert tipi_possibili("Samsung 870 EVO 1TB") == {"sata"}
    assert tipi_possibili("Crucial MX500 2TB 2,5\"") == {"sata"}
    assert tipi_possibili("SSD Kingston 1TB") == {"nvme", "sata"}   # non si capisce: decide l'IA


def test_candidati():
    prod = CFG["prodotti"]
    ids = lambda t: [p["id"] for p in candidati(prod, t)]  # noqa: E731
    assert ids("SSD NVMe Samsung 990 PRO M.2 2TB MZ-V9P2T0BW") == ["nvme_2tb"]
    assert ids("Samsung 870 EVO 1TB SATA") == ["sata_1tb"]
    assert ids("Disco SSD 2TB Crucial") == ["nvme_2tb", "sata_2tb"]
    assert ids("ssd sata 2tb no nvme") == ["nvme_2tb", "sata_2tb"]      # l'IA dirà sata
    assert ids("WD Blue SN580 1TB") == ["nvme_1tb"]
    # casi reali (Subito/Idealo 21/12/2026): non SSD interni singoli da 1/2 TB
    for t in ["Apple Mac mini Apple i7 2.3 Quad-Core Ssd +HD 2TB",
              "Hard disk esterno Verbatim 2TB",
              "Hard Drive 2TB per ssd m.2 portatile",
              "SSD PNY 2TB esterno USB-C",
              "Samsung T7 Portable SSD 1TB USB 3.2",
              "Dell Vostro 3650 I5 8gb ram ssd 256 + 2Tb storage",
              "BIWIN SSD NV3500 M.2 NVMe PCIe Gen3x4 1TB/512GB",
              "HARD DISK SATA 3TB 2TB 1TB 3,5 PC NOTEBOOK PS3 PS4",
              "Ugreen Case SSD M.2 NVMe 2TB enclosure",
              "Lotto 2 SSD 1TB",
              "SSD 2230 NVMe 1TB Steam Deck",
              "Corsair MP600 1TB e 2TB",
              "SSD NVMe 512GB SK hynix BC711",
              "Cerco SSD NVMe 2TB",
              "Disco Duro SSD Portátil 1TB", "Disque SSD externe 2TB", "M.2 ssd 2TB type-C charge",
              # Wallapop 22/12/2026: titoli spagnoli tradotti in italiano
              "Disco SSD portatile da 2TB", "SSD portatile 1TB", "Disco SSD portatili 1TB"]:
        assert ids(t) == [], t
    # "per portatile" = SSD interno da laptop: passa
    assert ids("SSD Crucial MX500 1TB per portatile") == ["sata_1tb"]
    assert ids("SSD 2TB da portatile Samsung 870 EVO") == ["sata_2tb"]
    assert da_scartare("SSD 2TB guasto, non rilevato", CFG["scarta_se_contiene"])
    assert not da_scartare("SSD 2TB perfetto", CFG["scarta_se_contiene"])


def test_prezzi():
    prod = CFG["prodotti"]
    assert fascia(prod, 2, CFG["regole"]) == (20.0, 150)
    assert fascia(prod, 1, CFG["regole"]) == (10.0, 70)
    assert fascia(prod, None, CFG["regole"]) == (10.0, 150)
    assert etichetta(PROD["nvme_2tb"], 140, CFG["regole"]).startswith("🎯")
    assert "TRUFFA" in etichetta(PROD["nvme_2tb"], 70, CFG["regole"])


# ---------------------------------------------------------------- regole IA
def test_ia_classifica():
    prod = CFG["prodotti"]
    assert ia.classifica(verifica(), prod) == ("nvme_2tb", "Samsung 990 Pro · usato")
    assert ia.classifica(verifica(capacita_gb=2048, salute=98), prod) == ("nvme_2tb", "Samsung 990 Pro · salute 98% · usato")
    assert ia.classifica(verifica(tipo="sata", formato="2,5", capacita_gb=960, marca_modello="non indicato",
                                  condizione="non indicata"), prod) == ("sata_1tb", ia.AVVISO_MODELLO)
    assert ia.classifica(verifica(salute=85), prod) == (None, "salute al 85%")
    assert ia.classifica(verifica(salute=90), prod)[0] == "nvme_2tb"
    assert ia.classifica(verifica(tipo="m2_sata"), prod)[0] is None
    assert ia.classifica(verifica(tipo="esterno"), prod)[0] is None
    assert ia.classifica(verifica(tipo="altro"), prod)[0] is None
    assert ia.classifica(verifica(formato="2230"), prod) == (None, "formato 2230, non 2280")
    assert ia.classifica(verifica(formato="non indicato"), prod)[0] == "nvme_2tb"
    assert ia.classifica(verifica(piu_dischi=True), prod)[0] is None
    assert ia.classifica(verifica(capacita_gb=512), prod)[0] is None
    assert ia.classifica(verifica(capacita_gb=None), prod)[0] is None
    assert ia.classifica(verifica(problemi=["guasto"]), prod) == (None, "guasto")
    assert ia.classifica(verifica(ssd_singolo=False), prod) == (None, "non vende un singolo SSD")
    assert ia.classifica(verifica(probabile_falso=True), prod)[0] is None
    # tipo non chiaro: vale il target più basso della capienza (SATA)
    assert ia.classifica(verifica(tipo="non_chiaro", marca_modello="Crucial"), prod) == (
        "sata_2tb", "Crucial · tipo non indicato (NVMe o SATA?): chiedi al venditore · usato · " + ia.AVVISO_MODELLO)
    assert ia.modello_mancante("Kingston") and ia.modello_mancante("non indicato") and ia.modello_mancante("")
    assert not ia.modello_mancante("WD Black") and not ia.modello_mancante("Samsung 990 Pro")
    # prodotto disattivato: non cercato
    assert ia.classifica(verifica(), [PROD["nvme_1tb"]]) == (None, "nvme 2TB non cercato")


def test_stato_migrazione():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "stato.json"
        p.write_text(json.dumps({"visti": {"Subito:1": ["2026-12-01", 300]}, "nuovo": {"iphone15": {}},
                                 "meta": {"versione_dati": 2}}), encoding="utf-8")
        s = Stato(p)
        assert s.d["visti"] == {} and "nuovo" not in s.d and s.get_meta("versione_dati") == VERSIONE_DATI


# ---------------------------------------------------------------- giri completi simulati
class IAFinta:
    """Al posto di Claude: risponde in base al titolo."""
    modello = "finta"

    def __init__(self, risposte=None, errore=None):
        self.chiamate = 0
        self.viste: list[str] = []
        self.risposte = risposte or {}
        self.errore = errore

    def verifica(self, a, prezzo):
        self.chiamate += 1
        self.viste.append(a.titolo)
        if self.errore:
            raise ia.ErroreIA(self.errore)
        for parola, kw in self.risposte.items():
            if parola in a.titolo:
                return verifica(**kw)
        return verifica()


SUBITO_PAGINA = [
    sub_item(1, "SSD NVMe Samsung 990 PRO 2TB", 120, body="Salute 100%"),       # sotto 150: avviso
    sub_item(2, "WD Black SN850X 2TB", 180),                                     # sopra target: niente IA
    sub_item(3, "Samsung 870 EVO 2TB", 90),                                      # SATA sotto 100: avviso
    sub_item(4, "Disco SSD 2TB Crucial", 110),                                   # l'IA dice sata: 110 > 100
    sub_item(5, "Hard disk esterno 2TB", 50),                                    # filtro titolo
    sub_item(6, "SSD 2TB guasto", 30),                                           # parole da scartare
    sub_item(7, "SSD M.2 2TB Kingston", 100),                                    # l'IA dice m2_sata: scartato
]


PROFILO_OK = A.Profilo(id="7", nome="mario", recensioni=25, valutazione=4.9, verifiche=["email", "google"],
                       foto=True, paese="Italia", n_articoli=12)


def giro(tmp, ia_finta, subito_items=SUBITO_PAGINA, idealo_items=(), vinted_items=(), profilo=PROFILO_OK):
    """profilo: profilo Vinted del venditore (None = pagina non leggibile)."""
    sub_orig, vin_orig, wal_orig, ide_orig, vdet_orig, vpro_orig = (subito.cerca, vinted.cerca, wallapop.cerca,
                                                                    idealo.cerca, vinted.dettagli, vinted.profilo)
    letti = []

    def finto_profilo(http, uid):
        letti.append(uid)
        if profilo is None:
            raise HttpErrore("HTTP 500", 500)
        return profilo
    vinted.profilo = finto_profilo
    subito.cerca = lambda http, q, *a, **kw: subito.parse(subito_html(subito_items)) if "2tb" in q else []
    vinted.cerca = lambda http, q, *a, **kw: vinted.parse(vinted_html(vinted_items)) if q == "ssd 2tb" and vinted_items else []
    vinted.dettagli = lambda http, a: vinted.parse_dettagli(vinted_item_html(iid=a.id), a)
    wallapop.cerca = lambda http, q, *a, **kw: []
    idealo.cerca = lambda http, q, esclusi=(): idealo.annunci(idealo.parse(idealo_html(list(idealo_items))), esclusi) \
        if q == "ssd nvme 2tb" else []
    try:
        stato = Stato(Path(tmp) / "stato.json")
        tg = Telegram(dry_run=True)
        msgs = []
        tg.invia = lambda t: msgs.append(t)
        run = M.Esecuzione(CFG, stato, tg)
        run.http.pausa = 0
        run.ia = ia_finta
        run.avvisa(run.valuta(run.raccogli()))
        run.controlla_fonti()
        stato.salva()
        run.profili_letti = letti
        return run, stato, msgs
    finally:
        subito.cerca, vinted.cerca, wallapop.cerca, idealo.cerca, vinted.dettagli, vinted.profilo = (
            sub_orig, vin_orig, wal_orig, ide_orig, vdet_orig, vpro_orig)


def test_giro_completo():
    risposte = {"Samsung 870": dict(tipo="sata", formato="2,5", marca_modello="Samsung 870 EVO"),
                "Crucial": dict(tipo="sata", formato="2,5", marca_modello="Crucial MX500"),
                "Kingston": dict(tipo="m2_sata", marca_modello="Kingston KC600")}
    with tempfile.TemporaryDirectory() as tmp:
        f = IAFinta(risposte)
        run, stato, msgs = giro(tmp, f)
        # l'IA vede solo gli annunci sotto target che passano il filtro sul titolo
        assert sorted(f.viste) == sorted(["SSD NVMe Samsung 990 PRO 2TB", "Samsung 870 EVO 2TB",
                                          "Disco SSD 2TB Crucial", "SSD M.2 2TB Kingston"])
        assert len(msgs) == 2, msgs
        nvme = next(m for m in msgs if "990 PRO" in m)
        assert "🎯 Sotto target (150 €) · <b>SSD M.2 NVMe 2TB</b> · Subito" in nvme
        assert "💰 <b>120,99€</b>" in nvme and "🤖 Verificato dall'IA: Samsung 990 Pro · usato" in nvme
        assert any("SSD SATA 2,5\" 2TB" in m and "870 EVO" in m for m in msgs)
        assert stato.visto("Subito:2") and not stato.visto("Subito:5")
        assert stato.verifica("Subito:7") == (None, "M.2 SATA, non NVMe")
        assert stato.d["settimana"]["avvisi"] == 2 and stato.d["settimana"]["verifiche"] == 4

        # secondo giro: niente di nuovo, nessuna verifica ripetuta
        f2 = IAFinta(risposte)
        _, _, msgs = giro(tmp, f2)
        assert msgs == [] and f2.chiamate == 0

        # ribasso >= 5%: nuovo avviso, senza pagare di nuovo l'IA
        items = [dict(x) for x in SUBITO_PAGINA]
        items[0] = sub_item(1, "SSD NVMe Samsung 990 PRO 2TB", 100)
        f3 = IAFinta(risposte)
        _, _, msgs = giro(tmp, f3, subito_items=items)
        assert len(msgs) == 1 and "📉 Ribassato: prima 120,99 €" in msgs[0] and f3.chiamate == 0

        # l'SSD sopra target che scende sotto: ora passa dall'IA
        items[1] = sub_item(2, "WD Black SN850X 2TB", 140)
        f4 = IAFinta()
        _, _, msgs = giro(tmp, f4, subito_items=items)
        assert f4.viste == ["WD Black SN850X 2TB"] and len(msgs) == 1


def test_giro_idealo_e_vinted():
    with tempfile.TemporaryDirectory() as tmp:
        f = IAFinta({"P310": dict(condizione="nuovo", marca_modello="Crucial P310")})
        _, stato, msgs = giro(tmp, f, subito_items=[],
                              idealo_items=[idealo_item(1, "Crucial P310 2TB 2280", 139, "esseshop.it", sped="€ 5,90"),
                                            idealo_item(2, "Samsung 990 Pro 2TB", 290, "esseshop.it")],
                              vinted_items=[("WD SN770 2TB NVMe", 140.0)])
        assert sorted(f.viste) == ["Crucial P310 2TB 2280", "WD SN770 2TB NVMe"]
        assert len(msgs) == 2
        ide = next(m for m in msgs if "Idealo" in m)
        assert "💰 <b>144,90€</b>" in ide and "esseshop.it (più economico tra 5 offerte)" in ide
        vin = next(m for m in msgs if "Vinted" in m)
        assert "142,99€" in vin and "commissione Vinted e sped. 2,99 € incluse" in vin
        assert stato.get_meta("nuovo_ts")

        # Idealo si rilegge solo dopo "nuovo_ogni_ore"
        f2 = IAFinta()
        run, _, _ = giro(tmp, f2, subito_items=[], idealo_items=[idealo_item(9, "Kingston NV3 2TB", 99, "x.it")])
        assert "Idealo" not in run.esiti and f2.chiamate == 0


def test_vinted_spedizione_sopra_target():
    """Su Vinted il target si confronta col costo finale: commissione + spedizione."""
    with tempfile.TemporaryDirectory() as tmp:
        _, stato, msgs = giro(tmp, IAFinta(), subito_items=[], vinted_items=[("WD SN770 2TB NVMe", 149.0)])
        assert msgs == [] and stato.visto("Vinted:100")


def test_giro_senza_ia():
    """Senza IA nessun avviso: gli annunci restano da verificare e dopo 3 giri arriva l'allarme."""
    with tempfile.TemporaryDirectory() as tmp:
        for n in range(3):
            run, stato, msgs = giro(tmp, None)
            assert not any("Sotto target" in m for m in msgs)
            assert not stato.visto("Subito:1") and run.rinviati == 4
        assert len(msgs) == 1 and "IA (Claude) non risponde" in msgs[0] and "ANTHROPIC_API_KEY" in msgs[0]
        # torna la chiave: gli annunci rinviati vengono verificati e segnalati
        _, _, msgs = giro(tmp, IAFinta())
        assert any("IA (Claude) è tornato a funzionare" in m for m in msgs)
        assert sum("Sotto target" in m for m in msgs) == 4   # per l'IA finta sono tutti NVMe 2TB


def test_fonti_senza_avvisi():
    """Wallapop (in fonti_senza_avvisi) non manda "non risponde" né "tornato a funzionare"."""
    assert "Wallapop" in CFG["fonti_senza_avvisi"]
    with tempfile.TemporaryDirectory() as tmp:
        stato = Stato(Path(tmp) / "stato.json")
        msgs = []
        for esito in [False] * 4 + [True]:
            tg = Telegram(dry_run=True)
            tg.invia = lambda t: msgs.append(t)
            run = M.Esecuzione(CFG, stato, tg)
            run.esiti = {"Wallapop": [esito], "Vinted": [False]}
            run.controlla_fonti()
        assert len(msgs) == 1 and "Vinted non risponde" in msgs[0], msgs


# ---------------------------------------------------------------- filtro anti-truffa
AT = CFG["antitruffa"]
TRUFFA_SN850X = [("1", "Robe pour petite fille", "18-24 mesi / 86 cm · Ottime", 8.05),
                 ("2", "WD_BLACK sn850x nvme SSD. 2tb heatseek", "Ottime", 126.70),
                 ("3", "Robe hiver", "24-36 mesi / 92 cm · Buone", 5.95)]


def test_parser_profilo_vinted():
    p = vinted.parse_profilo(vinted_profilo_html(articoli=TRUFFA_SN850X,
                                                 categorie=[("CHILDREN_NEW", 2), ("GIRLS_NEW", 2), ("ELECTRONICS", 1)]), "7")
    assert (p.recensioni, p.valutazione, p.verifiche, p.foto, p.paese, p.n_articoli) == (0, None, ["email"], False, "Francia", 3)
    assert [a.taglia for a in p.articoli] == ["18-24 mesi / 86 cm", "", "24-36 mesi / 92 cm"]
    assert p.articoli[1].prezzo == 126.70 and p.categorie["GIRLS_NEW"] == 2
    q = vinted.parse_profilo(vinted_profilo_html(recensioni=419, reputazione=0.98, verifiche=("email", "google"), foto=True), "7")
    assert (q.recensioni, q.valutazione, q.verifiche, q.foto) == (419, 4.9, ["email", "google"], True)
    try:
        vinted.parse_profilo("<html>accesso negato</html>", "7")
        assert False, "doveva fallire"
    except RuntimeError:
        pass


def test_modelli_falsi():
    for t in ["Samsung 980 EVO 2TB", "SSD 980EVO 1TB", "samsung 980-evo", "Samsung 990 EVO 4TB",
              "990EVO 4 TB nvme", "Samsung 1080 PRO 2TB", "ssd 1080pro"]:
        assert A.modello_falso(t, AT), t
    for t in ["Samsung 970 EVO Plus 2TB", "Samsung 870 EVO 1TB", "Samsung 990 EVO 2TB", "Samsung 990 EVO 1TB",
              "Samsung 990 EVO Plus 4TB", "Samsung 990EVOPlus 2TB", "Samsung 980 PRO 2TB", "Samsung 980 1TB"]:
        assert not A.modello_falso(t, AT), t


def test_vestiti_bambini():
    si = [A.Articolo("1", "Robe", taglia="18-24 mesi / 86 cm"), A.Articolo("2", "Felpa", taglia="10 anni / 140 cm"),
          A.Articolo("3", "Giacca", taglia="128 cm"), A.Articolo("4", "Body neonato"), A.Articolo("5", "Pull fille"),
          A.Articolo("6", "Jacke Mädchen"), A.Articolo("7", "Vestido niña"), A.Articolo("8", "Baby romper")]
    no = [A.Articolo("9", "Robe longue", taglia="M"), A.Articolo("10", "Maglia anni 80", taglia="L"),
          A.Articolo("11", "Cappotto", taglia="170 cm"), A.Articolo("12", "Jeans boyfriend", taglia="40")]
    assert all(A.vestito_bambini(a, AT) for a in si), [a.titolo for a in si if not A.vestito_bambini(a, AT)]
    assert not any(A.vestito_bambini(a, AT) for a in no), [a.titolo for a in no if A.vestito_bambini(a, AT)]
    # categoria del guardaroba prima del testo
    assert A.vestiti_bambini(A.Profilo("1", categorie={"GIRLS_NEW": 2, "ELECTRONICS": 1}), AT) == 2


def test_antitruffa_casi():
    # 1. 0 recensioni, 2 vestiti da bambina (18-24 e 24-36 mesi), SN850X 2TB a 126,70 €, nuovo 647,60 € -> scartato
    p1 = vinted.parse_profilo(vinted_profilo_html(articoli=TRUFFA_SN850X), "7")
    e = A.valuta("WD_BLACK sn850x nvme SSD. 2tb heatseek", 126.70, 647.60, AT, vinted=True, profilo=p1, escludi="2")
    assert e.scarta and e.tipo == "profilo_sospetto", e
    # 2. 0 recensioni, 2 vestiti da 10 anni / 140 cm, Crucial P3 Plus 2TB a 110,95 €, nuovo 366,80 € -> scartato
    p2 = A.Profilo("8", recensioni=0, verifiche=["email"], n_articoli=3, articoli=[
        A.Articolo("1", "Pantaloni", taglia="10 anni / 140 cm"), A.Articolo("2", "Felpa", taglia="10 anni / 140 cm"),
        A.Articolo("3", "Crucial P3 Plus 2TB")])
    e = A.valuta("Crucial P3 Plus 2TB", 110.95, 366.80, AT, vinted=True, profilo=p2, escludi="3")
    assert e.scarta and e.tipo == "profilo_sospetto", e
    # 3. 419 recensioni, 4,9, "980EVO" 4TB a 184,45 € -> scartato per modello falso, non per il profilo
    p3 = A.Profilo("9", recensioni=419, valutazione=4.9, verifiche=["email", "google"], foto=True, n_articoli=80)
    e = A.valuta("Samsung 980EVO 4TB NVMe", 184.45, 370, AT, vinted=True, profilo=p3)
    assert e.scarta and e.tipo == "modello_falso" and "980 EVO" in e.motivo, e
    # 4. 50 recensioni, 4,9, vestiti per bambini, SSD al 60% del nuovo -> non scartato
    p4 = A.Profilo("10", recensioni=50, valutazione=4.9, verifiche=["email"], n_articoli=4,
                   articoli=[A.Articolo("1", "Robe fille", taglia="8 anni / 128 cm")], categorie={"GIRLS_NEW": 3})
    e = A.valuta("WD SN850X 2TB", 222.0, 370, AT, vinted=True, profilo=p4)
    assert not e.scarta and e.righe == [], e
    # 5. 0 recensioni, nessun vestito, prezzo al 65% del nuovo, foto presente -> non scartato
    p5 = A.Profilo("11", recensioni=0, verifiche=["email"], foto=True, n_articoli=2,
                   articoli=[A.Articolo("1", "Libro di cucina")])
    e = A.valuta("WD SN850X 2TB", 240.5, 370, AT, vinted=True, profilo=p5)
    assert not e.scarta and e.righe == [], e
    # 6. profilo non leggibile -> avviso "Venditore non verificato"
    e = A.valuta("WD SN850X 2TB", 120, 370, AT, vinted=True, profilo=None)
    assert not e.scarta and "Venditore non verificato" in e.righe[0], e


def test_antitruffa_regole_2_3():
    # 0 recensioni + solo e-mail + nessuna foto (+ prezzo < 50%): si avvisa con i motivi
    p = A.Profilo("1", recensioni=0, verifiche=["email"], foto=False, n_articoli=1)
    e = A.valuta("WD SN850X 2TB", 120, 370, AT, vinted=True, profilo=p)
    assert not e.scarta and e.righe[0].startswith("🔴 <b>Profilo sospetto</b>")
    assert "solo e-mail verificata" in e.righe[0] and "nessuna foto profilo" in e.righe[0] and "prezzo al 32% del nuovo" in e.righe[0]
    # un solo segnale: niente
    p = A.Profilo("1", recensioni=0, verifiche=["email", "google"], foto=False, n_articoli=1)
    assert A.valuta("WD SN850X 2TB", 300, 370, AT, vinted=True, profilo=p).righe == []
    # vestiti per bambini, 0 recensioni ma 6 articoli: non si scarta, ma è sospetto
    p = A.Profilo("1", recensioni=0, verifiche=["email"], n_articoli=6, categorie={"BOYS_NEW": 2})
    e = A.valuta("WD SN850X 2TB", 120, 370, AT, vinted=True, profilo=p)
    assert not e.scarta and "vestiti per bambini tra gli altri articoli (2)" in e.righe[0]
    # regola 3: con 10+ recensioni e 4,5+ i vestiti per bambini non contano
    p = A.Profilo("1", recensioni=12, valutazione=4.6, n_articoli=3, categorie={"GIRLS_NEW": 2})
    assert A.vestiti_bambini(p, AT) == 2 and A.valuta("x", 100, 370, AT, vinted=True, profilo=p) == A.Esito()
    # le altre fonti: solo il controllo del modello
    assert A.valuta("WD SN850X 2TB", 50, 370, AT, vinted=False) == A.Esito()


def test_giro_vinted_antitruffa():
    import contextlib
    import io
    truffa = vinted.parse_profilo(vinted_profilo_html(articoli=TRUFFA_SN850X), "7")
    with tempfile.TemporaryDirectory() as tmp:
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            run, stato, msgs = giro(tmp, IAFinta(), subito_items=[], vinted_items=[("WD SN770 2TB NVMe", 120.0)],
                                    profilo=truffa)
        assert msgs == [] and run.profili_letti == ["7"]
        assert "SCARTO profilo_sospetto · https://www.vinted.it/items/100-x · venditore 7 · profilo sospetto" in log.getvalue()
        assert stato.d["settimana"]["scartati_profilo_sospetto"] == 1 and stato.visto("Vinted:100")
        # profilo in cache (24 ore): un altro annuncio dello stesso venditore non rilegge la pagina
        run, stato, msgs = giro(tmp, IAFinta(), subito_items=[], profilo=truffa,
                                vinted_items=[("WD SN770 2TB NVMe", 120.0), ("Samsung 980 EVO 2TB", 90.0)])
        assert run.profili_letti == [] and msgs == []
        assert stato.d["settimana"]["scartati_modello_falso"] == 1
        # riepilogo del lunedì: quanti scartati e perché
        tg_msgs = []
        run.tg.invia = tg_msgs.append
        run.riepilogo()
        assert "🚫 Scartati: 2 (1 profilo Vinted sospetto · 1 modello inesistente)" in tg_msgs[0], tg_msgs[0]

    with tempfile.TemporaryDirectory() as tmp:
        _, _, msgs = giro(tmp, IAFinta(), subito_items=[], vinted_items=[("WD SN770 2TB NVMe", 120.0)], profilo=None)
        assert len(msgs) == 1 and "⚠️ <b>Venditore non verificato</b>" in msgs[0]
    with tempfile.TemporaryDirectory() as tmp:
        _, _, msgs = giro(tmp, IAFinta({"SN770": dict(marca_modello="WD")}), subito_items=[],
                          vinted_items=[("WD SN770 2TB NVMe", 120.0)])
        assert len(msgs) == 1 and "🤖 Verificato dall'IA: WD · usato\n" + ia.AVVISO_MODELLO in msgs[0], msgs[0]


def test_giro_errore_ia():
    with tempfile.TemporaryDirectory() as tmp:
        f = IAFinta(errore="API 400: credito esaurito")
        run, stato, msgs = giro(tmp, f)
        assert msgs == [] and f.chiamate == 2 and run.rinviati == 4   # dopo 2 errori di fila smette
        assert stato.d["verifiche"] == {}


def test_limite_ia_per_giro():
    with tempfile.TemporaryDirectory() as tmp:
        cfg_orig = CFG["ia"]["max_per_giro"]
        CFG["ia"]["max_per_giro"] = 1
        try:
            f = IAFinta()
            run, stato, msgs = giro(tmp, f)
            assert f.chiamate == 1 and run.rinviati == 3 and len(msgs) == 1
        finally:
            CFG["ia"]["max_per_giro"] = cfg_orig


def test_primo_giro_limite_avvisi():
    items = [sub_item(i, f"SSD NVMe 2TB modello {i}", 100 + i) for i in range(1, 7)]
    with tempfile.TemporaryDirectory() as tmp:
        _, _, msgs = giro(tmp, IAFinta(), subito_items=items)
        assert len(msgs) == 4 and "altri 3 annunci" in msgs[-1]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
