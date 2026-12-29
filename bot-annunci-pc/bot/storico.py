"""Stato persistente (data/stato.json): annunci visti, verifiche IA, contatori errori e settimana.

Su GitHub Actions il file viaggia nella cache di Actions (non nel repository, che è pubblico).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROMA = ZoneInfo("Europe/Rome")
VERSIONE_DATI = 3  # v3 (21/12/2026): solo SSD, si riparte da zero


def oggi() -> str:
    return datetime.now(ROMA).date().isoformat()


def ora_iso() -> str:
    return datetime.now(ROMA).isoformat(timespec="minutes")


class Stato:
    def __init__(self, path: Path):
        self.path = path
        self.d = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if self.d.get("meta", {}).get("versione_dati", 1) < VERSIONE_DATI:
            self.d = {}  # dati di iPhone/GPU: non servono più
        for k in ("visti", "verifiche", "errori", "meta", "settimana", "venditori"):
            self.d.setdefault(k, {})
        self.d["meta"]["versione_dati"] = VERSIONE_DATI

    # ---------- annunci già visti ----------
    def visto(self, chiave: str) -> bool:
        return chiave in self.d["visti"]

    def segna_visto(self, chiave: str, prezzo: float):
        self.d["visti"][chiave] = [oggi(), prezzo]

    def rivisto(self, chiave: str):
        """Annuncio ancora online: rinnova la data (il prezzo ricordato resta quello)."""
        v = self.d["visti"].get(chiave)
        if v:
            v[0] = oggi()

    def prezzo_visto(self, chiave: str) -> float | None:
        v = self.d["visti"].get(chiave)
        return v[1] if v else None

    # ---------- verifiche IA (per non pagarle due volte) ----------
    def verifica(self, chiave: str) -> tuple[str | None, str] | None:
        """(id prodotto o None se scartato, nota) oppure None se mai verificato."""
        v = self.d["verifiche"].get(chiave)
        return (v[1], v[2]) if v else None

    def segna_verifica(self, chiave: str, pid: str | None, nota: str):
        self.d["verifiche"][chiave] = [oggi(), pid, nota]

    # ---------- profili dei venditori Vinted (cache, filtro anti-truffa) ----------
    def profilo(self, uid: str, ore: float = 24) -> dict | None:
        """Profilo letto meno di `ore` fa, altrimenti None."""
        v = self.d["venditori"].get(uid)
        if not v:
            return None
        eta = (datetime.now(ROMA) - datetime.fromisoformat(v["ts"])).total_seconds() / 3600
        return v["profilo"] if eta < ore else None

    def segna_profilo(self, uid: str, profilo: dict):
        self.d["venditori"][uid] = {"ts": datetime.now(ROMA).isoformat(timespec="seconds"), "profilo": profilo}

    # ---------- contatori della settimana (per il riepilogo) ----------
    def conta(self, voce: str, n: int = 1):
        self.d["settimana"][voce] = self.d["settimana"].get(voce, 0) + n

    def azzera_settimana(self):
        self.d["settimana"] = {}

    # ---------- errori delle fonti ----------
    def errore(self, fonte: str) -> int:
        e = self.d["errori"].setdefault(fonte, {"consecutivi": 0, "avvisato": False})
        e["consecutivi"] += 1
        return e["consecutivi"]

    def ok(self, fonte: str) -> bool:
        """Azzera il contatore. Ritorna True se la fonte era in errore segnalato."""
        e = self.d["errori"].get(fonte)
        era_avvisato = bool(e and e.get("avvisato"))
        self.d["errori"][fonte] = {"consecutivi": 0, "avvisato": False}
        return era_avvisato

    # ---------- meta ----------
    def get_meta(self, k, default=None):
        return self.d["meta"].get(k, default)

    def set_meta(self, k, v):
        self.d["meta"][k] = v

    # ---------- salvataggio ----------
    def pulisci(self, giorni: int = 60):
        lim = (date.fromisoformat(oggi()) - timedelta(days=giorni)).isoformat()
        self.d["visti"] = {k: v for k, v in self.d["visti"].items() if v[0] >= lim}
        # una verifica vale finché l'annuncio è tra i visti
        self.d["verifiche"] = {k: v for k, v in self.d["verifiche"].items() if k in self.d["visti"]}
        # profili dei venditori: la cache vale 24 ore, dopo 2 giorni non servono più
        lim_p = (datetime.now(ROMA) - timedelta(days=2)).isoformat(timespec="seconds")
        self.d["venditori"] = {k: v for k, v in self.d["venditori"].items() if v["ts"] >= lim_p}

    def salva(self):
        self.pulisci()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.d, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
