"""Verifica degli annunci di SSD con Claude: legge titolo, descrizione e foto.

Il modello estrae i fatti (tipo, formato, capienza, salute, difetti); la decisione la prende
`classifica()` con le regole decise con Alessio (21/12/2026): solo M.2 NVMe 2280 o SATA 2,5",
1 o 2 TB, un solo disco, nessun difetto o segnale di falso, salute indicata >= 90%.
L'IA si usa SEMPRE prima di avvisare: senza chiave (ANTHROPIC_API_KEY) non parte nessun avviso.
"""
from __future__ import annotations

import base64
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import BaseModel, Field

from .common import Annuncio, fmt_euro

MODELLO = "claude-haiku-5-5"   # scelto da Alessio: veloce ed economico
MAX_FOTO = 6
MAX_BYTE_FOTO = 4_500_000      # il limite dell'API è 5 MB per immagine
FORMATI = {"image/jpeg", "image/png", "image/webp", "image/gif"}
AVVISO_MODELLO = "⚠️ Modello non indicato: chiedi foto dell'etichetta"

SISTEMA = """Controlli annunci di SSD (usati e nuovi: Subito, Vinted, Wallapop, eBay, negozi su Idealo) per un acquirente in Italia che vuole un SSD INTERNO per il PC.
Ricevi titolo, condizione dichiarata, prezzo, descrizione (anche in francese, spagnolo, tedesco, inglese) e le foto.
Estrai solo fatti che vedi nel testo o nelle foto, senza indovinare. Compila i campi NELL'ORDINE: prima osserva, poi decidi; i campi devono essere coerenti con quello che hai scritto in "osservazioni".

- osservazioni: 1-3 frasi in italiano su cosa vedi davvero (oggetto venduto, marca, etichette, scatola, screenshot) e su cosa non torna.
- ssd_singolo: true SOLO se l'annuncio vende un singolo SSD interno (con o senza scatola/dissipatore). false se vende altro: adattatore, scheda PCIe porta-SSD, box/case, cavo, computer, console, più dischi, solo scatola.
- tipo: "nvme" = SSD M.2 NVMe/PCIe; "m2_sata" = SSD M.2 con interfaccia SATA (es. WD Blue SA510 M.2, Crucial MX500 M.2, chiavetta B+M); "sata" = SSD SATA da 2,5 pollici; "esterno" = SSD esterno/portatile USB (es. Samsung T7, SanDisk Extreme) o SSD dentro un box USB; "altro" = tutto il resto (hard disk meccanico, mSATA, computer o console interi, accessori, adattatori, solo scatola); "non_chiaro" = è un SSD interno ma né testo né foto dicono se è NVMe o SATA (es. "SSD Crucial 2TB" senza foto). Molti modelli si riconoscono dal nome: Samsung 970/980/990, WD SN5xx/SN7xx/SN8xx, Crucial P3/P5/P310/T500/T700, Kingston NV2/NV3/KC3000 = nvme; Samsung 860/870 EVO/QVO, Crucial MX500/BX500, Kingston A400 = sata (se non è scritto M.2).
- formato: lunghezza della scheda M.2 se indicata o visibile ("2280", "2230", "2242", "22110"); "2,5" per i SATA da 2,5"; "non indicato" se non si capisce (per un M.2 desktop normale di solito è 2280: in quel caso "non indicato" va bene).
- capacita_gb: capienza del disco venduto in GB (1 TB = 1000, 2 TB = 2000; 960/1024/1920/2048 restano così). null se non si capisce.
- piu_dischi: true se l'annuncio vende più dischi insieme a un prezzo unico o lascia scegliere tra capienze/modelli diversi (es. "disponibili 512GB, 1TB, 2TB").
- condizione: "nuovo" (sigillato o mai usato), "usato", oppure "non indicata".
- salute: percentuale di salute/vita residua del disco se scritta nel testo o visibile in uno screenshot (CrystalDiskInfo "Salute/Health", Samsung Magician, ecc.). null se non indicata. Non dedurla da frasi vaghe come "perfetto".
- marca_modello: marca e modello (es. "Samsung 990 Pro"); se manca il modello solo la marca (es. "Kingston"); "non indicato" se manca anche la marca.
- probabile_falso: true se è probabilmente un falso o ha una capienza gonfiata: marca sconosciuta o generica (nomi mai sentiti, "Portable SSD" senza marca, etichette con refusi) insieme a capienza grande, oppure prezzo irreale per la capienza (a fine 2026 un SSD vero costa almeno ~45 € per 1 TB e ~90 € per 2 TB, anche usato). Le marche note (Samsung, WD, Crucial, Kingston, SK hynix, Solidigm, Sabrent, Lexar, Corsair, Seagate, Teamgroup, Patriot, PNY, Silicon Power, Netac, Fanxiang, KIOXIA, ADATA/XPG, MSI, Gigabyte, Intenso, Verbatim, Transcend, Hikvision, Biwin, Ediloca, Acer/Predator) non sono falsi solo per il prezzo basso, salvo foto o testo sospetti.
- problemi: solo problemi gravi, brevi e in italiano: guasto, errori SMART o settori danneggiati, disco non riconosciuto, venduto senza disco (solo scatola/foto), richiesta di scambio o "cerco", dati del venditore da contattare fuori piattaforma o pagamento solo fuori piattaforma. Usura normale, graffi sull'etichetta, prezzo alto, descrizione breve, foto assenti, "non provato" NON sono problemi. Lista vuota se non ce ne sono."""


class Verifica(BaseModel):
    # l'ordine conta: il modello scrive prima cosa vede, poi decide
    osservazioni: str
    ssd_singolo: bool
    tipo: Literal["nvme", "m2_sata", "sata", "non_chiaro", "esterno", "altro"]
    formato: Literal["2280", "2230", "2242", "22110", "2,5", "non indicato"]
    capacita_gb: int | None = Field(description="Capienza in GB, null se non si capisce")
    piu_dischi: bool
    condizione: Literal["nuovo", "usato", "non indicata"]
    salute: int | None = Field(description="Salute del disco in %, null se non indicata")
    marca_modello: str
    probabile_falso: bool
    problemi: list[str]


class ErroreIA(Exception):
    """L'API non ha dato una risposta utilizzabile (rete, credito, rifiuto...)."""


def configurata() -> bool:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def terabyte(gb: int | None) -> int | None:
    """1 TB: 900-1100 GB (960, 1000, 1024) · 2 TB: 1800-2100 GB (1920, 2000, 2048)."""
    if gb is None:
        return None
    if 900 <= gb <= 1100:
        return 1
    if 1800 <= gb <= 2100:
        return 2
    return None


def classifica(v: Verifica, prodotti: list[dict], salute_minima: int = 90) -> tuple[str | None, str]:
    """Regole finali, indipendenti dal prezzo (il target lo controlla main).
    Ritorna (id del prodotto, nota): id None = scartato e la nota dice perché."""
    if v.problemi:
        return None, "; ".join(v.problemi)
    if not v.ssd_singolo:
        return None, "non vende un singolo SSD"
    if v.probabile_falso:
        return None, "probabile falso o capienza gonfiata"
    if v.tipo == "m2_sata":
        return None, "M.2 SATA, non NVMe"
    if v.tipo not in ("nvme", "sata", "non_chiaro"):
        return None, f"non è un SSD interno ({v.tipo})"
    if v.tipo == "nvme" and v.formato in ("2230", "2242", "22110"):
        return None, f"formato {v.formato}, non 2280"
    if v.piu_dischi:
        return None, "più dischi o capienze nello stesso annuncio"
    tb = terabyte(v.capacita_gb)
    if tb is None:
        return None, f"capienza {v.capacita_gb or 'non indicata'} GB"
    if v.salute is not None and v.salute < salute_minima:
        return None, f"salute al {v.salute}%"
    if v.tipo == "non_chiaro":
        # NVMe o SATA? Vale il target più basso tra i due: a quel prezzo è un affare in ogni caso
        stessi = [p for p in prodotti if p["tb"] == tb]
        p = min(stessi, key=lambda p: p["target"]) if stessi else None
    else:
        p = next((p for p in prodotti if p["tipo"] == v.tipo and p["tb"] == tb), None)
    if p is None:
        return None, f"{v.tipo} {tb}TB non cercato"
    nota = v.marca_modello if v.marca_modello and v.marca_modello != "non indicato" else ""
    if v.tipo == "non_chiaro":
        nota += f"{' · ' if nota else ''}tipo non indicato (NVMe o SATA?): chiedi al venditore"
    if v.salute is not None:
        nota += f"{' · ' if nota else ''}salute {v.salute}%"
    if v.condizione != "non indicata":
        nota += f"{' · ' if nota else ''}{v.condizione}"
    if modello_mancante(v.marca_modello):
        nota += f"{' · ' if nota else ''}{AVVISO_MODELLO}"
    return p["id"], nota or "verificato"


def modello_mancante(marca_modello: str) -> bool:
    """Manca la marca o il modello: "non indicato", "" oppure solo la marca ("Kingston")."""
    m = (marca_modello or "").strip()
    return not m or m.lower() == "non indicato" or len(m.split()) < 2


def _scarica(url: str) -> dict | None:
    """Scarica una foto e la prepara per l'API (base64): niente pausa, sono immagini da CDN."""
    try:
        from curl_cffi import requests as cr
        r = cr.get(url, impersonate="chrome", timeout=20)
    except Exception:  # noqa: BLE001
        return None
    tipo = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
    if r.status_code != 200 or tipo not in FORMATI or not r.content or len(r.content) > MAX_BYTE_FOTO:
        return None
    return {"type": "image",
            "source": {"type": "base64", "media_type": tipo, "data": base64.standard_b64encode(r.content).decode()}}


def foto(urls: list[str]) -> list[dict]:
    with ThreadPoolExecutor(max_workers=4) as ex:
        return [b for b in ex.map(_scarica, urls) if b]


class Verificatore:
    def __init__(self, modello: str = MODELLO, max_foto: int = MAX_FOTO):
        import anthropic
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(timeout=90, max_retries=2)
        self.modello = modello
        self.max_foto = max_foto
        self.chiamate = 0
        self.token_in = 0   # token di input (testo + foto) del giro, per le statistiche
        self.token_out = 0

    def verifica(self, a: Annuncio, costo: float) -> Verifica:
        immagini = foto(a.immagini[: self.max_foto])
        testo = (f"Fonte: {a.fonte}{' (negozio)' if a.negozio else ''}\n"
                 f"Titolo: {a.titolo}\n"
                 f"Condizione dichiarata: {a.condizione or 'non indicata'}\n"
                 f"Prezzo: {fmt_euro(costo)}\n"
                 f"Foto allegate: {len(immagini)}\n"
                 f"Descrizione:\n{a.descrizione or '(nessuna descrizione)'}")
        self.chiamate += 1
        try:
            r = self.client.messages.parse(
                model=self.modello,
                max_tokens=4000,
                system=SISTEMA,
                output_config={"effort": "low"},
                output_format=Verifica,
                messages=[{"role": "user", "content": [*immagini, {"type": "text", "text": testo}]}],
            )
        except self._anthropic.AuthenticationError as e:
            raise ErroreIA("chiave ANTHROPIC_API_KEY non valida") from e
        except self._anthropic.APIStatusError as e:
            raise ErroreIA(f"API {e.status_code}: {e.message[:200]}") from e
        except self._anthropic.APIConnectionError as e:
            raise ErroreIA(f"errore di rete: {e}") from e
        self.token_in += r.usage.input_tokens + (r.usage.cache_read_input_tokens or 0) \
            + (r.usage.cache_creation_input_tokens or 0)
        self.token_out += r.usage.output_tokens
        if r.stop_reason == "refusal" or r.parsed_output is None:
            raise ErroreIA(f"risposta non utilizzabile (stop_reason={r.stop_reason})")
        return r.parsed_output
