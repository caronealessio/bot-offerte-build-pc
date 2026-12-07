"""Test offline: parser, matching, soglie e un giro completo simulato.
Esegui con:  python -m pytest -q   (oppure  python tests/test_bot.py)
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

from bot import main as M  # noqa: E402
from bot.common import Annuncio, euro  # noqa: E402
from bot.matching import corrisponde, da_scartare  # noqa: E402
from bot.prezzi import (calcola_riferimenti, descrizione_italiana, segnali_venditore,  # noqa: E402
                        segnali_vinted, totale_vinted, valuta_usato)
from bot.sources import ebay, idealo, subito, trovaprezzi, vinted, wallapop  # noqa: E402
from bot.storico import Stato  # noqa: E402
from bot.telegram import Telegram  # noqa: E402

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text(encoding="utf-8"))
PROD = {p["id"]: p for p in CFG["prodotti"]}
os.environ.pop("ANTHROPIC_API_KEY", None)  # i test non chiamano mai l'IA vera
WALLAPOP_CERCA = wallapop.cerca
wallapop.cerca = lambda http, q, **kw: []  # i test non vanno in rete: chi serve lo sostituisce


def wp_item(i, titolo, prezzo, paese="IT", spedibile=True, riservato=False, citta="Torino"):
    return {"id": f"w{i}", "user_id": "u1", "title": titolo, "description": "",
            "price": {"amount": prezzo, "currency": "EUR"}, "reserved": {"flag": riservato},
            "location": {"city": citta, "country_code": paese},
            "shipping": {"item_is_shippable": spedibile, "user_allows_shipping": spedibile},
            "web_slug": f"annuncio-{i}", "is_refurbished": {"flag": False}, "is_top_profile": {"flag": False}}


def wp_json(items):
    return {"data": {"section": {"payload": {"items": items}}}, "meta": {}}


def subito_html(items):
    data = {"props": {"pageProps": {"initialState": {"items": {"originalList": items}}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def sub_item(i, titolo, prezzo, sped="0,99", body=""):
    feats = {"/price": {"values": [{"key": str(prezzo)}]}}
    if sped is not None:
        feats["/item_shippable"] = {"values": [{"key": "1"}]}
        feats["/item_shipping_cost_tuttosubito"] = {"values": [{"key": sped}]}
    feats["/item_condition"] = {"values": [{"key": "20", "value": "Come nuovo"}]}
    return {"kind": "AdItem", "urn": f"id:ad:x:list:{i}", "subject": titolo, "body": body,
            "features": feats, "advertiser": {"userId": "1", "company": False},
            "geo": {"town": {"value": "Roma"}, "city": {"shortName": "RM"}},
            "urls": {"default": f"https://www.subito.it/informatica/x-{i}.htm"}}


def tp_li(nome, negozio, tot, rate="rate45", rec="1.234"):
    return f'''<li class="listing_item clearfix"><div class="item_name_desc"><a class="item_name" href="/goto/1">{nome}</a></div>
    <span class="merchant_name">{negozio}</span>
    <a class="merchant_reviews rating_image {rate}" href="#"></a><a class="merchant_reviews" href="#">({rec})</a>
    <div class="item_price"><div class="item_basic_price">{tot}</div><div class="item_total_price"><span>Tot.</span> {tot}</div>
    <div class="item_availability">Disponibilità<span class="available"></span></div></div></li>'''


def test_euro():
    assert euro("1.234,56 €") == 1234.56
    assert euro("Tot. 700,88 €") == 700.88
    assert euro("750") == 750
    assert euro("1000") == 1000          # Subito: niente punto delle migliaia
    assert euro("1999 €") == 1999
    assert euro("1.008,99 €") == 1008.99
    assert euro("12.50") == 12.5
    assert euro("0,99") == 0.99
    assert euro("1.000") == 1000


def test_matching():
    g = PROD["rx9060xt16"]
    assert corrisponde(g, "Gigabyte Radeon RX 9060 XT GAMING Ice OC 16G")
    assert not corrisponde(g, "Sapphire Pulse RX 9060 XT 8GB")
    assert not corrisponde(g, "PC Gaming Ryzen 5 7600 RX 9060 XT")
    assert corrisponde(PROD["rx9070"], "PowerColor Reaper RX 9070 16GB")
    assert not corrisponde(PROD["rx9070"], "Sapphire RX 9070 XT Nitro+")
    assert not corrisponde(PROD["rx7900xt"], "RX 7900 XTX Merc")
    assert corrisponde(PROD["rtx4070tis"], "RTX 4070 Ti Super Asus TUF")
    assert not corrisponde(PROD["rtx4070tis"], "RTX 4070 Ti Asus TUF")
    r = PROD["ddr4_32_3600"]
    assert corrisponde(r, "Corsair Vengeance LPX 32GB (2x16) DDR4 3600 CL18")
    assert not corrisponde(r, "Kingston DDR4 32GB 2x16 3600 CL20")
    assert not corrisponde(r, "Sodimm DDR4 32GB 2x16 3600 portatile")
    c = PROD["r7_5700x3d"]
    assert corrisponde(c, "CPU AMD Ryzen 7 5700X3D")
    assert not corrisponde(c, "Bundle Ryzen 5700X3D + ASUS TUF Gaming B550M-Plus")
    assert not corrisponde(c, "AMD Ryzen 7 5700X processore 3,4 GHz")
    # casi reali (dry-run 20/11/2026): accessori e PC completi
    assert not corrisponde(PROD["rx7900xt"], "OEM Cavo riser PCIe 4.0 x16, flessibile a 180°, per schede grafiche RTX 4090, RX 7900 XT")
    assert not corrisponde(PROD["rtx5060ti16"], "ULTRA 7 270 PLUS - RTX 5060 TI - 32 GB - 1TB+256GB")
    assert not corrisponde(PROD["rtx5060ti16"], "Workstation compatta Ultra 7 265K RTX 5060 Ti 16GB")
    assert corrisponde(PROD["rtx5060ti16"], "ASUS Dual NVIDIA GeForce RTX 5060 Ti 16GB GDDR7 OC Edition")
    assert corrisponde(PROD["rtx5070ti"], "PNY VGA PNY GeForce RTX 5070TI 16GB Gaming Triple Fan ARGB")
    assert corrisponde(PROD["rx7900xt"], "XFX Radeon RX 7900XT - Scheda grafica da gioco con GDDR6 da 20 GB")
    # Vinted (internazionale): scatole, accessori, "Go" francese
    for t in ["Boîte MSI GeForce RTX 5070 Ti Ventus 3X OC – Boîte seule",
              "OVP Asus Tuf Gaming GeForce RTX 5070 Ti OC Edition • Nur Karton &amp; Zubehör",
              "Caja vacia tarjeta gráfica 5070 ti geforce rtx",
              "Cable adaptador 16 pines 2 8-pin a 12V 2 8 RTX 5070 5070 Ti 4070"]:
        assert not corrisponde(PROD["rtx5070ti"], t), t
    assert not corrisponde(PROD["rx7800xt"], "NEU* Sapphire rx7800xt original card holder White")
    assert not corrisponde(PROD["rtx5060ti16"], "5060ti 8go quasi neuve")
    assert corrisponde(PROD["rtx5060ti16"], "RTX 5060 Ti 16 Go Gigabyte")
    assert corrisponde(PROD["rtx5070ti"], "MSI GeForce RTX 5070 Ti Gaming Trio OC 16GB con scatola")
    # 9060 XT / 5060 Ti: "16GB" obbligatorio in titolo o descrizione
    from bot.matching import richiesti_ok
    g = PROD["rx9060xt16"]
    assert not richiesti_ok(g, "RX 9060 XT")
    assert richiesti_ok(g, "RX 9060 XT Sapphire Pulse — scheda da 16 GB GDDR6, perfetta")
    assert richiesti_ok(g, "RX 9060 XT 16 Go")
    assert richiesti_ok(PROD["rx9070xt"], "RX 9070 XT")              # nessun vincolo per gli altri
    assert da_scartare("RX 9060 XT guasta", CFG["scarta_se_contiene"])
    assert da_scartare("Cerco RX 9060 XT", CFG["scarta_se_contiene"])


def test_parser_subito():
    html = subito_html([sub_item(1, "RX 9060 XT 16G", 750), sub_item(2, "RX 9060 XT", 300, sped=None)])
    ads = subito.parse(html)
    assert len(ads) == 2 and ads[0].totale == 750.99 and ads[1].spedizione is None


def test_parser_trovaprezzi():
    html = "<ul>" + tp_li("ASUS Dual RX 9060 XT 16GB", "Eprice", "716,39 €") + \
           tp_li("XFX RX 9060XT 16GB", "Shop", "600,00 €", rate="rate20") + "</ul>"
    off = trovaprezzi.parse(html)
    assert off[0].totale == 716.39 and off[0].stelle == 4.5 and off[0].recensioni == 1234
    assert off[1].stelle == 2.0


def vinted_html(items):
    righe = []
    for i, (titolo, totale, business) in enumerate(items):
        righe.append({"id": i, "productItem": {
            "id": 100 + i, "title": titolo, "url": f"/items/{100 + i}-x",
            "price": {"amount": f"{totale - 5:.2f}", "currencyCode": "EUR"},
            "totalItemPrice": {"amount": f"{totale:.2f}", "currencyCode": "EUR"},
            "user": {"id": 7, "isBusiness": business},
            "itemBox": {"firstLine": "Asus", "secondLine": "Ottime condizioni"}}})
    flight = '1:["$","div",null,' + json.dumps({"items": righe}) + "]"
    meta = len(flight) // 2  # i dati arrivano spezzati in più push
    pezzi = [flight[:meta], flight[meta:]]
    return "".join(f"<script>self.__next_f.push({json.dumps([1, p])})</script>" for p in pezzi)


def idealo_html(items):
    import base64
    data = base64.b64encode(json.dumps({"items": items}).encode()).decode()
    return f"<script>window.csr.initialData['searchResult'] = \"{data}\";</script>"


def idealo_item(titolo, prezzo, negozio, sped="€ 0,00", tipo="PRODUCT", usato=False):
    return {"id": titolo[:8], "type": tipo, "title": titolo, "rawPrice": prezzo,
            "href": "https://www.idealo.it/confronta-prezzi/1.html",
            "offerInfo": {"usedOnly": usato, "offerCount": 3, "leadoutHref": "https://www.idealo.it/relocator/x"},
            "shopInfo": {"shopName": negozio, "shippingCosts": sped}}


def test_parser_vinted():
    ads = vinted.parse(vinted_html([("AMD Rx 9060xT 16gb", 683.20, False), ("RX 9060 XT 16GB", 420.0, True)]))
    assert len(ads) == 2
    assert ads[0].totale == 683.2 and ads[0].fonte == "Vinted" and ads[0].spedizione == 0
    assert ads[0].url == "https://www.vinted.it/items/100-x" and ads[1].negozio is True


def test_parser_idealo():
    items = idealo.parse(idealo_html([
        idealo_item("Sapphire Radeon RX 9060 XT Pulse 16G", 562.08, "Amazon.it"),
        idealo_item("AMD Ryzen 7 5700X3D", 399, "ebay.it", usato=True),
        idealo_item("Ventola RX 9060 XT", 18.0, "amazon-marketplace.it", tipo="OFFER"),
        idealo_item("AMD Ryzen 7 5700X3D", 180.5, "it.aliexpress.com", sped="€ 2,50"),
        idealo_item("AMD Radeon RX 7900 GRE", 2174.95, "amazon-marketplace.it"),
        idealo_item("AMD Radeon RX 7900 GRE", 2100, "mediaworld.it (MKP)"),
    ]))
    off = idealo.offerte(items)
    assert [o.totale for o in off] == [562.08, 183.0]          # niente usato, annunci sciolti, marketplace
    ali = idealo.aliexpress(items)
    assert len(ali) == 1 and ali[0].totale == 183.0 and ali[0].fonte == "AliExpress"
    from bot.prezzi import migliore_offerta
    p = PROD["r7_5700x3d"]
    assert migliore_offerta(p, off, CFG["negozi"]) is None      # AliExpress non fa da riferimento


def test_parser_ebay():
    data = {"itemSummaries": [{"itemId": "v1|1|0", "title": "RX 9060 XT 16GB", "price": {"value": "400.00", "currency": "EUR"},
                               "shippingOptions": [{"shippingCost": {"value": "9.90"}}],
                               "seller": {"username": "pippo", "feedbackScore": 3, "feedbackPercentage": "100.0"},
                               "itemWebUrl": "https://ebay.it/itm/1", "itemLocation": {"city": "Milano", "country": "IT"}}]}
    a = ebay.parse(data)[0]
    assert a.totale == 409.9 and a.feedback == 3


def test_soglie():
    R = CFG["regole"]
    rif = calcola_riferimenti(560, 550, 400, R)
    assert rif.tetto_usato == 385.0          # min(70% di 550, 400)
    rif2 = calcola_riferimenti(560, 550, 300, R)
    assert rif2.tetto_usato == 300           # mediana usato più bassa
    mk = lambda p: Annuncio("Subito", "1", "x", p, 0, "u")  # noqa: E731
    assert valuta_usato(mk(380), rif, R)[1].startswith("✅")
    assert valuta_usato(mk(390), rif, R)[0] is False
    assert valuta_usato(mk(300), rif, R)[1].startswith("🟡")   # 54%
    assert valuta_usato(mk(250), rif, R)[1].startswith("🔴")   # 45%
    solo_usato = calcola_riferimenti(None, None, 250, R)
    assert solo_usato.base == "usato" and valuta_usato(mk(240), solo_usato, R)[0]


def test_offerta_assurda_scartata():
    from bot.common import Offerta
    from bot.prezzi import migliore_offerta
    p = PROD["rx9070"]
    off = [Offerta("Kaufland", "RX 9070 16GB staffa?", 83.95, "u", 4.5, 300),
           Offerta("A", "PowerColor RX 9070 16GB", 800, "u", 4.5, 300),
           Offerta("B", "Sapphire RX 9070 16GB", 820, "u", 4.5, 300),
           Offerta("C", "ASUS RX 9070 16GB", 850, "u", 4.5, 300)]
    assert migliore_offerta(p, off, CFG["negozi"]).totale == 800


def test_mediana_usato_ignora_truffe():
    with tempfile.TemporaryDirectory() as d:
        st = Stato(Path(d) / "stato.json")
        for i, prezzo in enumerate([100, 110, 125, 140, 145, 410, 900, 950, 1000, 1050]):
            st.registra_usato("x", f"s:{i}", prezzo)
        assert st.mediana_usato("x", 30, 5) < 400                    # senza filtro: falsata
        assert st.mediana_usato("x", 30, 5, prezzo_min=725) is None   # 4 campioni validi < 5
        st.registra_usato("x", "s:99", 880)
        assert st.mediana_usato("x", 30, 5, prezzo_min=725) == 950


def test_giro_completo(monkeypatch=None):
    """Simula due esecuzioni: la prima avvisa, la seconda non ripete."""
    sub_page = subito_html([
        sub_item(10, "Sapphire Pulse RX 9060 XT 16GB", 380),
        sub_item(11, "RX 9060 XT 16GB come nuova", 250, body="pagamento con bonifico, scrivimi su whatsapp"),
        sub_item(12, "RX 9060 XT 16GB", 520),
        sub_item(13, "RX 9060 XT 8GB", 200),
        sub_item(14, "Cerco RX 9060 XT", 300),
    ])
    tp_page = "<ul>" + tp_li("ASUS Dual RX 9060 XT 16GB", "Eprice", "550,00 €") + \
              tp_li("RX 9060 XT 16GB", "eBay", "450,00 €") + "</ul>"
    subito.cerca = lambda http, q, cat="informatica": subito.parse(sub_page)
    trovaprezzi.cerca = lambda http, url: trovaprezzi.parse(tp_page)
    vinted.cerca = lambda http, q, **kw: []
    idealo.cerca = lambda http, q: []
    cfg = dict(CFG)
    cfg["prodotti"] = [PROD["rx9060xt16"]]
    with tempfile.TemporaryDirectory() as d:
        stato = Stato(Path(d) / "stato.json")
        tg = Telegram(dry_run=True)
        run = M.Esecuzione(cfg, stato, tg)
        run.nuovo(cfg["prodotti"][0])
        run.usato(cfg["prodotti"][0])
        assert stato.nuovo_oggi("rx9060xt16") == 550.0     # eBay escluso
        assert tg.inviati == 2                              # 380 (✅) e 250 (🔴)
        stato.salva()
        stato2 = Stato(Path(d) / "stato.json")
        tg2 = Telegram(dry_run=True)
        run2 = M.Esecuzione(cfg, stato2, tg2)
        run2.usato(cfg["prodotti"][0])
        assert tg2.inviati == 0                             # già visti
        # visto 80 giorni fa ma ancora online: la data si rinnova e non viene dimenticato
        stato2.d["visti"]["Subito:10"][0] = "2000-01-01"
        run3 = M.Esecuzione(cfg, stato2, Telegram(dry_run=True))
        run3.usato(cfg["prodotti"][0])
        assert run3.tg.inviati == 0 and stato2.d["visti"]["Subito:10"][0] != "2000-01-01"
        # ribasso di almeno il 5%: nuovo avviso
        stato2.d["visti"]["Subito:10"][1] = 420.0
        run4 = M.Esecuzione(cfg, stato2, Telegram(dry_run=True))
        run4.usato(cfg["prodotti"][0])
        assert run4.tg.inviati == 1

    # budget: con tetto GPU a 300 € passa solo l'annuncio da 250 €
    cfg_b = dict(cfg, budget={"gpu": 300})
    with tempfile.TemporaryDirectory() as d:
        stato = Stato(Path(d) / "stato.json")
        tg = Telegram(dry_run=True)
        run = M.Esecuzione(cfg_b, stato, tg)
        assert run.budget(cfg["prodotti"][0]) == 300
        run.nuovo(cfg["prodotti"][0])
        run.usato(cfg["prodotti"][0])
        assert tg.inviati == 1
    assert M.Esecuzione(CFG, None, None).budget(PROD["r7_5800x3d"]) == 250
    assert M.Esecuzione(CFG, None, None).budget(PROD["ddr4_32_3200"]) == 180


def test_trovaprezzi_diradato_e_403():
    """Trovaprezzi ha una frequenza sua; dopo un 403 non si insiste nello stesso giro."""
    chiamate = []

    def tp_403(http, url):
        chiamate.append(url)
        raise RuntimeError(f"HTTP 403 per {url}")

    orig_tp, orig_id = trovaprezzi.cerca, idealo.cerca
    trovaprezzi.cerca = tp_403
    idealo.cerca = lambda http, q: []
    try:
        cfg = dict(CFG)
        prodotti = [PROD["rx9060xt16"], PROD["r7_5800x3d"]]
        with tempfile.TemporaryDirectory() as d:
            stato = Stato(Path(d) / "stato.json")
            run = M.Esecuzione(cfg, stato, Telegram(dry_run=True))
            for p in prodotti:
                run.nuovo(p)
            assert len(chiamate) == 1                       # il secondo prodotto non chiama Trovaprezzi
            # giro successivo dopo 2 ore: Idealo sì, Trovaprezzi no (ogni 8 ore)
            due_ore_fa = (datetime.now(M.ROMA) - timedelta(hours=2)).isoformat()
            stato.set_meta("nuovo_ts_rx9060xt16", due_ore_fa)
            stato.set_meta("trovaprezzi_ts_rx9060xt16", due_ore_fa)
            M.Esecuzione(cfg, stato, Telegram(dry_run=True)).nuovo(PROD["rx9060xt16"])
            assert len(chiamate) == 1
            # dopo 8 ore si riprova
            otto_ore_fa = (datetime.now(M.ROMA) - timedelta(hours=8)).isoformat()
            stato.set_meta("nuovo_ts_rx9060xt16", otto_ore_fa)
            stato.set_meta("trovaprezzi_ts_rx9060xt16", otto_ore_fa)
            M.Esecuzione(cfg, stato, Telegram(dry_run=True)).nuovo(PROD["rx9060xt16"])
            assert len(chiamate) == 2
    finally:
        trovaprezzi.cerca, idealo.cerca = orig_tp, orig_id


def vinted_item_html(iid="555", feedback=0, foto=1, descrizione="Vendo scheda", sped="2.99"):
    """Pagina finta di un annuncio Vinted (dati Next.js come nella pagina reale)."""
    dati = [
        {"jsonLd": {"@type": "Product", "name": "RX", "description": descrizione}},
        {"data": {"business": False, "feedback_count": feedback, "feedback_reputation": 1,
                  "item_id": iid, "name": "pippo"}},
        {"data": {"accessibility_label": "RX", "is_closed": False, "item_id": iid,
                  "photos": [{"id": f"f{i}", "is_main": i == 0, "url": f"https://img/{i}.webp"}
                             for i in range(foto)]}},
    ]
    if sped is not None:
        dati.append({"shipping": {"type": "shipping", "originalPrice": {"amount": "4.35"},
                                  "finalPrice": {"amount": sped}}})
    flight = "1:" + json.dumps(dati, separators=(",", ":"))
    return f"<script>self.__next_f.push({json.dumps([1, flight])})</script>"


def vinted_ad(prezzo=300.0, condizione="Ottime", feedback=None, foto=None, descrizione="", sped_min=None):
    return Annuncio(fonte="Vinted", id="555", titolo="RX 9060 XT 16GB", prezzo=prezzo, spedizione=0.0,
                    url="https://www.vinted.it/items/555-rx", condizione=condizione, feedback=feedback,
                    foto=foto, descrizione=descrizione, spedizione_min=sped_min)


FR = "Je vend ma carte graphique en parfait état, rien à dire, me contacter pour plus d'informations"
DE = "Verkaufe meine Grafikkarte in sehr gutem Zustand, funktioniert einwandfrei, mit Originalverpackung"
IT = "Vendo scheda video usata pochi mesi, perfettamente funzionante con scatola originale e garanzia"


def test_parser_vinted_dettagli_e_commissione():
    a = vinted.parse_dettagli(vinted_item_html(feedback=3, foto=4, descrizione="Ciao", sped="0"), vinted_ad())
    assert a.feedback == 3 and a.foto == 4 and a.descrizione == "Ciao" and a.spedizione_min == 0
    assert a.immagini == [f"https://img/{i}.webp" for i in range(4)]
    a = vinted.parse_dettagli(vinted_item_html(sped=None), vinted_ad())
    assert a.spedizione_min is None and a.feedback == 0 and a.foto == 1
    # commissione stimata quando manca totalItemPrice: 5% + 0,70 €
    assert vinted.commissione_stimata(600) == 30.70
    flight = "1:" + json.dumps([{"productItem": {"id": 9, "title": "RX 9060 XT", "url": "/items/9",
                                                  "price": {"amount": "200.00"}, "user": {"id": 1}}}])
    ads = vinted.parse(f"<script>self.__next_f.push({json.dumps([1, flight])})</script>")
    assert ads[0].totale == 210.70
    assert totale_vinted(vinted_ad(prezzo=210.7, sped_min=2.99)) == 213.69
    assert totale_vinted(vinted_ad(prezzo=210.7)) == 214.20   # spedizione stimata 3,50 €


def test_segnale_vinted_recensioni():
    assert "venditore senza recensioni (0)" in segnali_vinted(vinted_ad(feedback=0), 550)
    assert not any("recensioni" in x for x in segnali_vinted(vinted_ad(feedback=5), 550))
    assert not any("recensioni" in x for x in segnali_vinted(vinted_ad(feedback=None), 550))
    assert segnali_venditore(vinted_ad(feedback=5)) == []   # la regola eBay "<10 feedback" non vale per Vinted
    assert segnali_vinted(Annuncio("Subito", "1", "x", 100, 5, "u", feedback=0, foto=1), 550) == []


def test_segnale_vinted_nuovo_a_prezzo_da_usato():
    nuovo = "nuovo a prezzo da usato"
    # 370 + 3 di spedizione = 373 < 70% di 550 (385)
    assert nuovo in segnali_vinted(vinted_ad(370, "Nuovo con cartellino", sped_min=3), 550)
    assert nuovo in segnali_vinted(vinted_ad(370, "Nuovo senza cartellino", sped_min=3), 550)
    # la spedizione conta: 383 + 3,50 stimati = 386,50 > 385
    assert nuovo not in segnali_vinted(vinted_ad(383, "Nuovo con cartellino"), 550)
    assert nuovo not in segnali_vinted(vinted_ad(370, "Ottime", sped_min=3), 550)       # usato
    assert nuovo not in segnali_vinted(vinted_ad(450, "Nuovo con cartellino", sped_min=3), 550)
    assert nuovo not in segnali_vinted(vinted_ad(370, "Nuovo con cartellino"), None)  # nuovo sconosciuto


def test_segnale_vinted_lingua():
    assert descrizione_italiana(FR) is False and descrizione_italiana(DE) is False
    assert descrizione_italiana(IT) is True
    assert descrizione_italiana("Sapphire Pulse RX 9060 XT 16GB") is None     # troppo corta
    assert descrizione_italiana("") is None
    assert "descrizione non in italiano" in segnali_vinted(vinted_ad(descrizione=FR), 550)
    assert "descrizione non in italiano" not in segnali_vinted(vinted_ad(descrizione=IT), 550)
    assert "descrizione non in italiano" not in segnali_vinted(vinted_ad(descrizione="RX 9060 XT come nuova"), 550)


def test_segnale_vinted_una_foto():
    assert "una sola foto" in segnali_vinted(vinted_ad(foto=1), 550)
    assert "una sola foto" not in segnali_vinted(vinted_ad(foto=5), 550)
    assert "una sola foto" not in segnali_vinted(vinted_ad(foto=None), 550)   # dato non disponibile


def test_giro_vinted_segnali_e_blocco():
    """Annuncio Vinted da segnalare: si leggono i dettagli e i ⚠️ si aggiungono all'etichetta.
    Dopo un 403 sulla pagina annuncio non si insiste per il resto del giro."""
    tp_page = "<ul>" + tp_li("ASUS Dual RX 9060 XT 16GB", "Eprice", "550,00 €") + "</ul>"
    orig = (subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca, vinted.dettagli)
    subito.cerca = lambda http, q, cat="informatica": []
    trovaprezzi.cerca = lambda http, url: trovaprezzi.parse(tp_page)
    idealo.cerca = lambda http, q: []
    vinted.cerca = lambda http, q, **kw: [vinted_ad(360.0, "Nuovo con cartellino")]
    vinted.dettagli = lambda http, a: vinted.parse_dettagli(vinted_item_html(descrizione=FR, sped="2.00"), a)
    try:
        cfg = dict(CFG, prodotti=[PROD["rx9060xt16"]])
        with tempfile.TemporaryDirectory() as d:
            run = M.Esecuzione(cfg, Stato(Path(d) / "stato.json"), Telegram(dry_run=True))
            msgs = []
            run.tg.invia = msgs.append
            run.nuovo(cfg["prodotti"][0])
            run.usato(cfg["prodotti"][0])
            assert len(msgs) == 1, msgs
            m = msgs[0]
            assert m.startswith("✅ Buon prezzo"), m                # etichetta invariata (360/550 = 65%)
            assert "0 recensioni · 1 foto" in m, m
            assert "⚠️" not in m and "📊" not in m, m       # niente segnali né riferimenti nel messaggio

        chiamate = []

        def bloccato(http, a):
            chiamate.append(a.id)
            raise RuntimeError("HTTP 403 per pagina annuncio")

        def non_cercare(http, q, **kw):
            raise AssertionError("dopo un 403 non si deve cercare su Vinted")
        vinted.dettagli = bloccato
        with tempfile.TemporaryDirectory() as d:
            run = M.Esecuzione(cfg, Stato(Path(d) / "stato.json"), Telegram(dry_run=True))
            run.tg.invia = lambda t: None
            run.nuovo(cfg["prodotti"][0])
            run.usato(cfg["prodotti"][0])
            assert run.vinted_bloccato and run.esiti["Vinted"][-1] is False
            vinted.cerca = non_cercare
            run.usato(cfg["prodotti"][0])
            assert chiamate == ["555"]
    finally:
        subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca, vinted.dettagli = orig


def test_prodotti_attivi():
    ids = [p["id"] for p in M.attivi(CFG)]
    # 07/12/2026: componenti PC tutti acquistati, solo iPhone dal 15 (niente 16e, 17e, Air)
    assert ids == ["iphone15", "iphone15plus", "iphone15pro", "iphone15promax", "iphone16", "iphone16plus",
                   "iphone16pro", "iphone16promax", "iphone17", "iphone17pro", "iphone17promax"], ids
    assert CFG["target"]["telefono"] == {"nuovo": 350, "ricondizionato": 350, "usato": 350}


def test_matching_iphone():
    casi = {
        "Apple iPhone 15 128GB nero sigillato": "iphone15", "iPhone 15 Pro Max 256gb": "iphone15promax",
        "iPhone 15 Pro 128 GB": "iphone15pro", "iphone 15 plus 256": "iphone15plus",
        "iPhone 16e 128GB": "iphone16e", "iPhone 16 128gb nuovo": "iphone16", "iPhone16 Pro": "iphone16pro",
        "iPhone Air 256GB": "iphoneair", "iPhone 17 Air": "iphoneair", "iPhone 17 256GB": "iphone17",
        "iPhone 17e": "iphone17e", "iPhone 17 Pro Max 1TB": "iphone17promax", "iPhone 15 sbloccato": "iphone15",
        "Cover iPhone 15 Pro": None, "iPhone 15 bloccato icloud": None, "iPhone 14 Pro": None,
        "Coque iPhone 16": None,
    }
    telefoni = [p for p in CFG["prodotti"] if p["tipo"] == "telefono"]
    for titolo, atteso in casi.items():
        trovati = [p["id"] for p in telefoni if corrisponde(p, titolo)]
        assert trovati == ([atteso] if atteso else []), (titolo, trovati)


def test_stato_prodotto():
    from bot.prezzi import stato_prodotto
    e = lambda cid: Annuncio("eBay", "1", "iPhone 15", 300, 0, "u", condizione_id=cid)  # noqa: E731
    assert stato_prodotto(e("1000")) == "nuovo"
    assert stato_prodotto(e("2010")) == "ricondizionato"
    assert stato_prodotto(e("2020")) is None       # ricondizionato "ottimo": escluso
    assert stato_prodotto(e("3000")) == "usato"
    assert stato_prodotto(e("7000")) is None       # per ricambi
    v = lambda cond, desc="": Annuncio("Vinted", "1", "iPhone 15", 300, 0, "u", condizione=cond, descrizione=desc)  # noqa: E731
    assert stato_prodotto(v("Nuovo con cartellino")) == "nuovo"
    assert stato_prodotto(v("Nuovo senza cartellino")) == "nuovo"
    assert stato_prodotto(v("Ottime condizioni")) == "usato"
    assert stato_prodotto(v("Ottime condizioni", "ricondizionato")) == "usato"     # ricondizionato non eccellente
    assert stato_prodotto(v("Ottime", "batteria al 100%")) == "usato"
    assert stato_prodotto(v("Ottime")) == "usato"                                   # batteria da verificare dopo
    assert stato_prodotto(v("Ottime", "batteria al 99%")) is None                  # serve il 100% (07/12/2026)
    assert stato_prodotto(v("Ottime", "batteria 100%, batteria sostituita")) is None
    assert stato_prodotto(v("Nuovo con cartellino", "sigillato, batteria nuova")) == "nuovo"
    assert stato_prodotto(v("Nuovo con cartellino", "batteria 99%")) is None      # smentito e sotto il 100%
    assert stato_prodotto(v("Nuovo con cartellino", "usato un mese, batteria 100%")) == "usato"
    assert stato_prodotto(v("Nuovo con cartellino", "batteria 100%")) == "nuovo"
    assert stato_prodotto(v("Come nuovo", "ricondizionato, batteria 90%")) is None
    assert stato_prodotto(Annuncio("AliExpress", "1", "iPhone 15", 300, 0, "u", condizione="Nuovo (via Idealo)")) is None


def test_parser_ebay_condizione():
    data = {"itemSummaries": [{"itemId": "v1|2|0", "title": "Apple iPhone 15", "conditionId": "2010",
                               "price": {"value": "340.00", "currency": "EUR"}, "itemWebUrl": "u"}]}
    assert ebay.parse(data)[0].condizione_id == "2010"


def test_giro_iphone_target():
    """Target 350 € per tutto; senza IA la batteria deve essere al 100% scritta nel testo
    (o telefono nuovo), mai sostituita."""
    def it(i, titolo, prezzo, cond, body=""):
        x = sub_item(i, titolo, prezzo, sped=None, body=body)
        x["features"]["/item_condition"] = {"values": [{"key": "1", "value": cond}]}
        return x
    sub_page = subito_html([
        it(30, "iPhone 15 128GB sigillato", 340, "Nuovo"),                                         # 🎯 nuovo
        it(31, "iPhone 15 128GB", 360, "Nuovo"),                                                   # sopra 350
        it(32, "iPhone 15 ricondizionato", 320, "Come nuovo", body="ricondizionato perfetto"),     # batteria ?
        it(33, "iPhone 15 ricondizionato", 330, "Come nuovo", body="ricondizionato, batteria 100%"),  # 🎯
        it(34, "iPhone 15 ricondizionato grado B", 300, "Come nuovo"),                             # grado B
        it(35, "iPhone 15 usato", 300, "Ottimo"),                                                  # batteria ?
        it(37, "iPhone 15 usato", 320, "Ottimo", body="batteria al 99%"),                          # < 100%
        it(38, "iPhone 15 usato", 310, "Ottimo", body="salute batteria 100%"),                     # 🎯 usato
        it(40, "iPhone 15 usato", 305, "Ottimo", body="batteria 100% sostituita a ottobre"),       # sostituita
        it(39, "iPhone 15 usato", 360, "Ottimo", body="batteria 100%"),                            # sopra 350
        it(36, "Cover iPhone 15", 25, "Nuovo"),                                                    # accessorio
    ])
    categorie = []
    orig = (subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca)
    subito.cerca = lambda http, q, cat="informatica": categorie.append(cat) or subito.parse(sub_page)
    idealo.cerca = lambda http, q: idealo.parse(idealo_html([idealo_item("Apple iPhone 15 128GB", 600, "Amazon.it")]))
    vinted.cerca = lambda http, q, **kw: []

    def no_tp(http, url):
        raise AssertionError("gli iPhone non usano Trovaprezzi")
    trovaprezzi.cerca = no_tp
    try:
        with tempfile.TemporaryDirectory() as d:
            run = M.Esecuzione(CFG, Stato(Path(d) / "stato.json"), Telegram(dry_run=True))
            assert run.ia is None
            msgs = []
            run.tg.invia = msgs.append
            run.nuovo(PROD["iphone15"])            # 600 > 350: nessun avviso
            assert msgs == []
            run.usato(PROD["iphone15"])
            assert len(msgs) == 3, msgs
            assert msgs[0].startswith("🎯 Usato sotto target (350 €)") and "x-38" in msgs[0]
            assert "🔋 Batteria 100% (dal testo)" in msgs[0]
            assert msgs[1].startswith("🎯 Ricondizionato eccellente sotto target (350 €)") and "x-33" in msgs[1]
            assert msgs[2].startswith("🎯 Nuovo sotto target (350 €)") and "🔋 Batteria 100% (nuovo)" in msgs[2]
            assert categorie == ["telefonia"]
        # nuovo sotto target su Idealo: avviso
        idealo.cerca = lambda http, q: idealo.parse(idealo_html([idealo_item("Apple iPhone 15 128GB", 349, "Amazon.it")]))
        with tempfile.TemporaryDirectory() as d:
            run = M.Esecuzione(CFG, Stato(Path(d) / "stato.json"), Telegram(dry_run=True))
            msgs = []
            run.tg.invia = msgs.append
            run.nuovo(PROD["iphone15"])
            assert len(msgs) == 1 and "sotto il tuo target" in msgs[0]
    finally:
        subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca = orig


def test_batteria_sostituita():
    from bot.prezzi import batteria_sostituita
    for t in ["batteria sostituita da poco", "Batteria cambiata a ottobre, 100%", "batteria nuova 100%",
              "ho sostituito la batteria", "batterie changée", "Akku getauscht", "battery replaced",
              "salute batteria: pezzo sconosciuto", "batería reemplazada"]:
        assert batteria_sostituita(t), t
    for t in ["batteria mai sostituita, 100%", "batteria originale 100%", "batteria non cambiata",
              "salute batteria 100%", "never replaced battery", "", "iPhone 15 nuovo"]:
        assert not batteria_sostituita(t), t


def _verifica(**kw):
    from bot.ia import Verifica
    base = dict(modello_letto="iPhone 15", modello_diverso=False, batteria=100, batteria_da="foto",
                batteria_sostituita=False, problemi=[], motivo="ok")
    return Verifica(**{**base, **kw})


def test_ia_decidi():
    from bot.ia import decidi
    assert decidi(_verifica()) == (True, "100%, dalle foto, originale")
    assert decidi(_verifica(batteria_da="sigillato")) == (True, "100%, sigillato, originale")
    assert decidi(_verifica(batteria=99)) == (False, "batteria al 99%")
    assert decidi(_verifica(batteria=None, batteria_da="nessuna")) == (False, "batteria non indicata")
    assert decidi(_verifica(batteria_sostituita=True)) == (False, "batteria sostituita")
    assert decidi(_verifica(modello_diverso=True, modello_letto="iPhone 13")) == (False, "modello diverso (iPhone 13)")
    assert decidi(_verifica(problemi=["schermo rotto"])) == (False, "schermo rotto")


def test_giro_iphone_con_ia():
    """Con l'IA: la batteria si legge anche dalle foto; verifiche salvate (non si pagano due volte);
    oltre il limite del giro l'annuncio si rimanda; se l'API fallisce si usano le regole sul testo."""
    from bot import ia
    sub_page = subito_html([sub_item(i, "iPhone 15 128GB", 300 + i, sped=None) for i in range(1, 5)])
    orig = (subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca)
    subito.cerca = lambda http, q, cat="informatica": subito.parse(sub_page)
    idealo.cerca = lambda http, q: []
    vinted.cerca = lambda http, q, **kw: []

    class FintaIA:
        modello, chiamate = "finta", 0
        risposte = {"1": _verifica(), "2": _verifica(batteria=95), "3": _verifica(batteria=None, batteria_da="nessuna")}

        def verifica(self, a, nome):
            self.chiamate += 1
            assert nome == "iPhone 15"
            if a.id not in self.risposte:
                raise ia.ErroreIA("API 529: overloaded")
            return self.risposte[a.id]
    try:
        with tempfile.TemporaryDirectory() as d:
            stato = Stato(Path(d) / "stato.json")
            run = M.Esecuzione(CFG, stato, Telegram(dry_run=True))
            run.ia, run.ia_max = FintaIA(), 3
            msgs = []
            run.tg.invia = msgs.append
            run.usato(PROD["iphone15"])
            # 1 ok (foto), 2 batteria 95%, 3 senza batteria, 4 oltre il limite: rimandato
            assert len(msgs) == 1 and "x-1" in msgs[0] and "🔋 Batteria 100%, dalle foto, originale" in msgs[0], msgs
            assert run.ia.chiamate == 3 and stato.verifica("Subito:2") == (False, "batteria al 95%")
            assert not stato.visto("Subito:4") and stato.visto("Subito:3")
            # giro dopo: il 4 viene verificato, l'API fallisce -> regole sul testo (batteria non scritta: scartato)
            run2 = M.Esecuzione(CFG, stato, Telegram(dry_run=True))
            run2.ia = FintaIA()
            run2.tg.invia = msgs.append
            run2.usato(PROD["iphone15"])
            assert run2.ia.chiamate == 1 and len(msgs) == 1 and run2.esiti["IA (Claude)"] == [False]
            assert stato.verifica("Subito:4") is None and stato.visto("Subito:4")
    finally:
        subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca = orig


def test_parser_foto():
    x = sub_item(1, "iPhone 15", 300)
    x["images"] = [{"cdnBaseUrl": "https://images.sbito.it/a"}, {"cdnBaseUrl": "https://images.sbito.it/b"}]
    assert subito.parse(subito_html([x]))[0].immagini == [
        "https://images.sbito.it/a?rule=fullscreen-1x-auto", "https://images.sbito.it/b?rule=fullscreen-1x-auto"]
    w = wp_item(1, "iPhone 15", 300)
    w["images"] = [{"urls": {"small": "s", "big": "https://cdn.wallapop.com/1.jpg"}}]
    assert wallapop.parse(wp_json([w]))[0].immagini == ["https://cdn.wallapop.com/1.jpg"]
    e = {"itemSummaries": [{"itemId": "1", "title": "iPhone 15", "price": {"value": "300", "currency": "EUR"},
                            "itemWebUrl": "u", "image": {"imageUrl": "i0"}, "additionalImages": [{"imageUrl": "i1"}]}]}
    assert ebay.parse(e)[0].immagini == ["i0", "i1"]


def test_usato_da_testo():
    from bot.prezzi import usato_da_testo
    usati = [
        "iPhone 16 nuevo 256gb 1 día y medio de uso", "iPhone 15 Pro | 256gb | 85% batterijcapaciteit",
        "iPhone 15 pro come nuovo", "Apple iPhone 16 – 128 GB – Excellent Condition",
        "iPhone 16 bleu parfait état", "iPhone 16 schwarz 128 GB – 95 % Akku",
        "Salute batteria 91%, qualche graffio sul retro", "IPHONE 16 Très bon état 128go",
        "Usato pochissimo, 2 mesi di vita", "Está mesmo como novo sem nenhum arranhão",
        "état neuf garantie 3 mois", "piccoli segni sulla cornice",
    ]
    for t in usati:
        assert usato_da_testo(t), t
    nuovi = [
        "iPhone 16 nero 128 GB – Nuovo sigillato – mai usato", "IPhone 16 neuf avec garantie, jamais ouvert",
        "iPhone 15 Pro 128GB Titanio Natural - 100% Batería", "Iphone 15 pro 512GB *NOVO* 3Anos Garantia",
        "Nuovo, nessun graffio, mai stato utilizzato", "Never used, sealed box", "Nunca usado, precintado",
        "iPhone 16 128GB blue", "",
    ]
    for t in nuovi:
        assert usato_da_testo(t) is None, (t, usato_da_testo(t))
    from bot.prezzi import stato_prodotto
    v = lambda titolo, desc="": Annuncio("Vinted", "1", titolo, 300, 0, "u",  # noqa: E731
                                         condizione="Nuovo senza cartellino", descrizione=desc)
    assert stato_prodotto(v("iPhone 16")) == "nuovo"
    assert stato_prodotto(v("iPhone 16 come nuovo")) == "usato"
    assert stato_prodotto(v("iPhone 16", "Usato un mese, batteria 100%")) == "usato"
    assert stato_prodotto(v("iPhone 16", "Usato un mese, batteria 98%")) is None
    assert stato_prodotto(v("iPhone 16", "Usato un mese, batteria 95%")) is None


def test_url_ricerca_vinted():
    u = vinted.url_ricerca("iphone 16", prezzo_min=150.7, prezzo_max=450)
    assert "search_text=iphone%2016" in u and u.endswith("&price_from=150&price_to=451")
    assert "price_to" not in vinted.url_ricerca("rx 9070", prezzo_min=100)


def test_giro_iphone_vinted_descrizione():
    """Vinted "Nuovo con cartellino" sotto target: si legge la descrizione prima di avvisare.
    Batteria sotto il 100%: niente avviso. La ricerca chiede la fascia di prezzo utile."""
    chiamate = {}
    annunci = [vinted_ad(320.0, "Nuovo con cartellino"), vinted_ad(330.0, "Nuovo con cartellino")]
    annunci[0].titolo, annunci[0].id, annunci[0].url = "iPhone 15 128GB", "701", "u701"
    annunci[1].titolo, annunci[1].id, annunci[1].url = "iPhone 15 128GB nero", "702", "u702"
    descr = {"701": "Nuovo sigillato, mai aperto", "702": "Usato due mesi, batteria 96%"}
    orig = (subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca, vinted.dettagli)
    subito.cerca = lambda http, q, cat="informatica": []
    trovaprezzi.cerca = lambda http, url: []
    idealo.cerca = lambda http, q: idealo.parse(idealo_html([idealo_item("Apple iPhone 15 128GB", 600, "Amazon.it")]))
    vinted.cerca = lambda http, q, **kw: chiamate.update(kw) or [Annuncio(**vars(a)) for a in annunci]
    vinted.dettagli = lambda http, a: vinted.parse_dettagli(vinted_item_html(a.id, 5, 6, descr[a.id]), a)
    try:
        with tempfile.TemporaryDirectory() as d:
            run = M.Esecuzione(CFG, Stato(Path(d) / "stato.json"), Telegram(dry_run=True))
            msgs = []
            run.tg.invia = msgs.append
            run.nuovo(PROD["iphone15"])
            run.usato(PROD["iphone15"])
            assert chiamate["prezzo_max"] == 350 and chiamate["prezzo_min"] >= 20
            assert len(msgs) == 1 and "🎯 Nuovo sotto target" in msgs[0] and "nero" not in msgs[0], msgs
    finally:
        subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca, vinted.dettagli = orig


def test_parser_wallapop():
    out = wallapop.parse(wp_json([
        wp_item(1, "Sapphire Pulse RX 9060 XT 16GB", 330),
        wp_item(2, "RX 9060 XT 16GB", 300, spedibile=False),                        # IT solo ritiro: tenuto
        wp_item(3, "RX 9060 XT 16GB", 320, paese="ES", citta="Madrid"),             # ES spedibile: tenuto
        wp_item(4, "RX 9060 XT 16GB", 280, paese="ES", spedibile=False),            # ES solo ritiro: scartato
        wp_item(5, "RX 9060 XT 16GB", 290, riservato=True),                         # riservato: scartato
    ]))
    assert [a.id for a in out] == ["w1", "w2", "w3"]
    assert out[0].url == "https://it.wallapop.com/item/annuncio-1" and out[0].spedizione == 0.0
    assert out[1].spedizione is None
    assert out[2].luogo == "Madrid (Spagna)" and out[2].fonte == "Wallapop"
    u = wallapop.url_ricerca("rx 9060 xt", prezzo_min=57.5, prezzo_max=450)
    assert "keywords=rx+9060+xt" in u and "min_sale_price=57" in u and "max_sale_price=450" in u
    try:
        wallapop.parse({"error": "x"})
        assert False
    except RuntimeError:
        pass


def test_giro_wallapop():
    """Un annuncio Wallapop passa dagli stessi filtri dell'usato e arriva nel nuovo formato."""
    tp_page = "<ul>" + tp_li("ASUS Dual RX 9060 XT 16GB", "Eprice", "550,00 €") + "</ul>"
    orig = (subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca, wallapop.cerca)
    subito.cerca = lambda http, q, cat="informatica": []
    trovaprezzi.cerca = lambda http, url: trovaprezzi.parse(tp_page)
    idealo.cerca = lambda http, q: []
    vinted.cerca = lambda http, q, **kw: []
    chiamate = []
    wallapop.cerca = lambda http, q, **kw: chiamate.append((q, kw)) or wallapop.parse(wp_json([
        wp_item(1, "Sapphire Pulse RX 9060 XT 16GB", 360, paese="ES", citta="Madrid"),
        wp_item(2, "PC gaming Ryzen 7 RX 9060 XT 16GB", 400),          # PC completo: escluso
        wp_item(3, "RX 9060 XT 8GB", 250),                              # manca "16GB": escluso
    ]))
    try:
        cfg = dict(CFG, prodotti=[PROD["rx9060xt16"]])
        with tempfile.TemporaryDirectory() as d:
            run = M.Esecuzione(cfg, Stato(Path(d) / "stato.json"), Telegram(dry_run=True))
            msgs = []
            run.tg.invia = msgs.append
            run.nuovo(cfg["prodotti"][0])
            run.usato(cfg["prodotti"][0])
            assert chiamate and chiamate[0][0] == "rx 9060 xt" and chiamate[0][1]["prezzo_min"] > 20
            assert len(msgs) == 1, msgs
            m = msgs[0]
            assert m.startswith("✅ Buon prezzo · <b>Wallapop</b>"), m
            assert "👉 https://it.wallapop.com/item/annuncio-1" in m and "Madrid (Spagna)" in m, m
            assert run.esiti["Wallapop"] == [True]
    finally:
        subito.cerca, trovaprezzi.cerca, vinted.cerca, idealo.cerca, wallapop.cerca = orig


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
