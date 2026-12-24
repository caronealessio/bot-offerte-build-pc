"""Statistiche del bot SSD per la dashboard, ricavate dai log dei giri su GitHub Actions.

Uso (da bot-annunci-pc/):  python statistiche.py
Serve GitHub CLI autenticata. Scarica solo i log dei giri nuovi (cache in data/log_giri/)
e scrive in data/dashboard/ i file JSON da caricare nella dashboard:
  giri.json      un giro per riga (annunci raccolti, verifiche IA, esiti, token, errori)
  giorni.json    totali per giorno (giri, verifiche, avvisi, token e costo IA)
  verifiche.json ogni verifica dell'IA con il suo esito
  fonti.json     per fonte: giri riusciti e falliti
Si contano solo i giri dell'epoca "solo SSD" (dal 21/12/2026, commit deda768) in modalità normale.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from curl_cffi import requests as http

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "log_giri"
OUT = ROOT / "data" / "dashboard"
ROMA = ZoneInfo("Europe/Rome")
INIZIO_SSD = "2026-12-21T12:22:48Z"  # commit deda768: da qui il bot cerca solo SSD
# Claude Haiku 5.5, dollari per milione di token
PREZZO_IN, PREZZO_OUT = 0.10, 0.50
FONTI = ("Subito", "Vinted", "Wallapop", "Idealo", "eBay", "IA (Claude)")
# righe del log che servono (il resto del log di Actions si butta)
UTILI = re.compile(r"^(MODALITA: |Annunci raccolti|Verifiche IA|Fatto\. Messaggi|STAT |  IA |  link |\[[A-Za-z]+:|"
                   r"Annunci rinviati|Traceback|(" + "|".join(re.escape(f) for f in FONTI) + r") (errore|blocca))")
PREFISSO = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ")


def gh() -> str:
    return shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def esegui(*args: str) -> str:
    return subprocess.run([gh(), *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def scarica(run_id: int) -> None:
    f = CACHE / f"{run_id}.txt"
    if f.exists():
        return
    testo = esegui("run", "view", str(run_id), "--log")
    righe = []
    for r in testo.splitlines():
        parti = r.split("\t", 2)
        r = PREFISSO.sub("", parti[-1]).strip("\r")
        if UTILI.match(r.lstrip() if r.lstrip().startswith("MODALITA") else r):
            righe.append(r.lstrip() if r.lstrip().startswith("MODALITA") else r)
    f.write_text("\n".join(righe), encoding="utf-8")


def ora_roma(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ROMA)


def analizza(run: dict, nomi: dict[str, str]) -> tuple[dict, list[dict]] | None:
    righe = (CACHE / f"{run['databaseId']}.txt").read_text(encoding="utf-8").splitlines()
    modalita = next((r.split(": ", 1)[1] for r in righe if r.startswith("MODALITA: ")), "normale")
    if modalita != "normale":
        return None
    inizio = ora_roma(run["createdAt"])
    g = {
        "run_id": str(run["databaseId"]), "ora": inizio.isoformat(timespec="minutes"),
        "giorno": inizio.date().isoformat(), "esito": run["conclusion"],
        "durata_s": round((ora_roma(run["updatedAt"]) - inizio).total_seconds()),
        "raccolti": None, "verifiche": 0, "confermati": 0, "scartati": 0, "sopra_target": 0,
        "avvisati": 0, "messaggi": 0, "rinviati": 0, "token_in": None, "token_out": None, "fonti_ko": "",
    }
    verifiche, sopra, ko = [], set(), []
    for r in righe:
        if r.startswith("Annunci raccolti: "):
            g["raccolti"] = int(r.split(": ")[1])
        elif r.startswith("Fatto. Messaggi inviati: "):
            g["messaggi"] = int(r.split(": ")[1])
        elif r.startswith("Annunci rinviati"):
            g["rinviati"] = int(r.rsplit(": ", 1)[1])
        elif r.startswith("STAT "):
            s = json.loads(r[5:])
            g["token_in"], g["token_out"] = s.get("token_in", 0), s.get("token_out", 0)
            g["avvisati"] = s.get("avvisi", 0)
        elif r.startswith("  IA "):
            chiave, resto = r[5:].split(": ", 1)
            parti = resto.split(" · ")
            pid = parti[0]
            verifiche.append({
                "ora": g["ora"], "giorno": g["giorno"], "annuncio": chiave, "fonte": chiave.split(":")[0],
                "prodotto": nomi.get(pid, "—"), "esito": "scartato" if pid == "scartato" else "confermato",
                "nota": " · ".join(parti[1:-1]) if len(parti) > 2 else "",
                "osservazioni": parti[-1] if len(parti) > 1 else "", "link": "",
            })
        elif r.startswith("  link "):
            chiave, url = r[7:].split(": ", 1)
            for v in verifiche:
                if v["annuncio"] == chiave:
                    v["link"] = url
        elif r.startswith("[") and "sopra il target" in r:
            sopra.add(r[1:r.index("]")])
        else:
            m = re.match(r"^(.+?) errore: ", r)
            if m and m.group(1) in FONTI:
                ko.append(m.group(1))
    for v in verifiche:
        if v["esito"] == "confermato":
            v["esito"] = "sopra target" if v["annuncio"] in sopra else "sotto target"
    g["verifiche"] = len(verifiche)
    g["scartati"] = sum(v["esito"] == "scartato" for v in verifiche)
    g["sopra_target"] = sum(v["esito"] == "sopra target" for v in verifiche)
    g["confermati"] = g["verifiche"] - g["scartati"]
    if not any(r.startswith("STAT ") for r in righe):  # giri prima della riga STAT: avvisi stimati
        g["avvisati"] = sum(v["esito"] == "sotto target" for v in verifiche)
    g["fonti_ko"] = ", ".join(sorted(set(ko)))
    return g, verifiche


def link_mancanti(verifiche: list[dict]) -> None:
    """Giri prima del 24/12: il log non ha il link, lo ricostruisco dal codice dell'annuncio."""
    cache_f = CACHE / "link_wallapop.json"
    cache = json.loads(cache_f.read_text(encoding="utf-8")) if cache_f.exists() else {}
    for v in verifiche:
        if v["link"]:
            continue
        fonte, iid = v["annuncio"].split(":", 1)
        if fonte == "Vinted":
            v["link"] = f"https://www.vinted.it/items/{iid}"
        elif fonte == "Subito":
            v["link"] = f"https://www.subito.it/vi/{iid}.htm"
        elif fonte == "Wallapop":
            if iid not in cache:  # l'API pubblica dà lo slug dell'annuncio; vuoto se non esiste più
                try:
                    r = http.get(f"https://api.wallapop.com/api/v3/items/{iid}", impersonate="chrome", timeout=20)
                    cache[iid] = r.json().get("slug", "") if r.status_code == 200 else ""
                except Exception:  # noqa: BLE001
                    cache[iid] = ""
                time.sleep(1.5)
            if cache[iid]:
                v["link"] = f"https://it.wallapop.com/item/{cache[iid]}"
    cache_f.write_text(json.dumps(cache), encoding="utf-8")


def main() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    nomi = {p["id"]: p["nome"] for p in cfg["prodotti"]}
    runs = json.loads(esegui("run", "list", "-w", "bot.yml", "-L", "5000",
                             "--json", "databaseId,createdAt,updatedAt,conclusion,status"))
    runs = [r for r in runs if r["status"] == "completed" and r["createdAt"] >= INIZIO_SSD]
    nuovi = [r["databaseId"] for r in runs if not (CACHE / f"{r['databaseId']}.txt").exists()]
    print(f"Giri: {len(runs)} (log da scaricare: {len(nuovi)})")
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(scarica, nuovi))

    giri, verifiche = [], []
    for r in sorted(runs, key=lambda r: r["createdAt"]):
        out = analizza(r, nomi)
        if out:
            giri.append(out[0])
            verifiche += out[1]

    link_mancanti(verifiche)
    giorni: dict[str, dict] = {}
    for g in giri:
        d = giorni.setdefault(g["giorno"], {
            "giorno": g["giorno"], "giri": 0, "giri_falliti": 0, "raccolti_medi": 0, "verifiche": 0,
            "scartati": 0, "sopra_target": 0, "avvisati": 0, "messaggi": 0,
            "token_in": None, "token_out": None, "token_totali": None, "costo_usd": None, "giri_con_token": 0})
        d["giri"] += 1
        d["giri_falliti"] += g["esito"] != "success"
        d["raccolti_medi"] += g["raccolti"] or 0
        for k in ("verifiche", "scartati", "sopra_target", "avvisati", "messaggi"):
            d[k] += g[k]
        if g["token_in"] is not None:
            d["giri_con_token"] += 1
            d["token_in"] = (d["token_in"] or 0) + g["token_in"]
            d["token_out"] = (d["token_out"] or 0) + g["token_out"]
    for d in giorni.values():
        d["raccolti_medi"] = round(d["raccolti_medi"] / d["giri"])
        if d["token_in"] is not None:
            d["token_totali"] = d["token_in"] + d["token_out"]
            d["costo_usd"] = round(d["token_in"] * PREZZO_IN / 1e6 + d["token_out"] * PREZZO_OUT / 1e6, 4)

    esiti: dict[str, Counter] = defaultdict(Counter)
    for g in giri:
        ko = set(g["fonti_ko"].split(", ")) if g["fonti_ko"] else set()
        for f in FONTI:
            if f in ko:
                esiti[f]["ko"] += 1
            elif f != "eBay":  # eBay non è configurato: mai letto
                esiti[f]["ok"] += 1
    fonti = [{"fonte": f, "giri_ok": esiti[f]["ok"], "giri_ko": esiti[f]["ko"],
              "verifiche": sum(v["fonte"] == f for v in verifiche) if f in FONTI[:5] else None,
              "sotto_target": sum(v["fonte"] == f and v["esito"] == "sotto target" for v in verifiche)
              if f in FONTI[:5] else None}
             for f in FONTI if esiti[f]["ok"] + esiti[f]["ko"]]

    codice = Path(__file__).read_text(encoding="utf-8")
    meta = [{"label": "statistiche.py", "value": codice, "type": "code", "lang": "python"},
            {"label": "Input", "value": "log dei giri del workflow bot.yml su GitHub Actions (modalità normale, dal 21/12/2026)"},
            {"label": "Generato", "value": datetime.now(ROMA).isoformat(timespec="minutes")}]
    for nome, righe in (("giri", giri), ("giorni", list(giorni.values())), ("verifiche", verifiche), ("fonti", fonti)):
        (OUT / f"{nome}.json").write_text(json.dumps({"rows": righe, "meta": meta}, ensure_ascii=False), encoding="utf-8")
    print(f"Giri analizzati: {len(giri)}, verifiche IA: {len(verifiche)}, giorni: {len(giorni)} -> {OUT}")


if __name__ == "__main__":
    main()
