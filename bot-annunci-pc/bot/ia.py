"""Verifica degli annunci di iPhone con Claude: legge titolo, descrizione e foto.

Il modello estrae i fatti (modello, salute della batteria, batteria sostituita, difetti gravi);
la decisione la prende `decidi()`, con le regole decise con Alessio (07/12/2026):
batteria al 100% (dal testo, dalle foto o perché il telefono è nuovo sigillato), batteria
mai sostituita, modello giusto, nessun difetto grave. Senza batteria indicata: scartato.

Chiave: ANTHROPIC_API_KEY nel file .env. Se manca, il bot usa solo le regole sul testo.
"""
from __future__ import annotations

import base64
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import BaseModel, Field

from .common import Annuncio, fmt_euro

MODELLO = "claude-haiku-5-5"   # scelto da Alessio: veloce ed economico
MAX_FOTO = 8
MAX_BYTE_FOTO = 4_500_000      # il limite dell'API è 5 MB per immagine
FORMATI = {"image/jpeg", "image/png", "image/webp", "image/gif"}

SISTEMA = """Controlli annunci di iPhone usati e nuovi (Subito, Vinted, Wallapop, eBay) per un acquirente in Italia.
Ricevi il modello cercato, titolo, condizione dichiarata, prezzo, descrizione (anche in francese, spagnolo, tedesco, inglese) e le foto dell'annuncio.
Estrai solo fatti che vedi nel testo o nelle foto, senza indovinare.

- modello_letto: il modello indicato dal testo e dalle foto (es. "iPhone 15 Pro"). modello_diverso: true SOLO se il testo o le foto mostrano chiaramente un modello diverso da quello cercato (es. la descrizione parla di un 14, o le foto mostrano tre fotocamere su un annuncio di un 15 base). Se non si può distinguere a vista (es. 15 e 15 Plus, colori, nessuna foto utile) è false: il titolo dell'annuncio fa fede.
- batteria: la percentuale di "Capacità massima" / salute della batteria, se scritta nel testo o visibile in uno screenshot di Impostazioni > Batteria. Se il telefono è nuovo e sigillato (scatola con pellicola, mai attivato) e nulla lo smentisce, la batteria è 100 con batteria_da = "sigillato". Se non c'è nessuna indicazione: null e batteria_da = "nessuna". Non dedurre la percentuale da frasi vaghe come "batteria ottima".
- batteria_sostituita: true se il testo o le foto dicono che la batteria è stata cambiata o non è originale (es. "batteria sostituita", "batteria nuova" su un usato, messaggio iOS "Pezzo sconosciuto" o "Ricambio" nella sezione Batteria). false se non risulta.
- problemi: solo difetti gravi, in italiano e brevi: schermo o vetro rotto/incrinato, iCloud o blocco operatore, Face ID non funzionante, schermo o altri pezzi non originali, venduto senza telefono (solo scatola, solo foto), richiesta di scambio o "cerco", ricambi, non è un iPhone, segnali chiari di truffa (es. pagamento solo fuori piattaforma). Graffi leggeri e segni d'uso NON sono problemi. Lista vuota se non ce ne sono.
- motivo: una frase breve in italiano che riassume cosa hai visto."""


class Verifica(BaseModel):
    modello_letto: str = Field(description="Modello di iPhone indicato dall'annuncio")
    modello_diverso: bool = Field(description="True solo se è chiaramente un altro modello")
    batteria: int | None = Field(description="Salute batteria in %, null se non indicata")
    batteria_da: Literal["testo", "foto", "sigillato", "nessuna"]
    batteria_sostituita: bool
    problemi: list[str]
    motivo: str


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


def decidi(v: Verifica) -> tuple[bool, str]:
    """Regole finali. Ritorna (avvisa, nota): la nota è la batteria se si avvisa, il motivo se no."""
    if v.modello_diverso:
        return False, f"modello diverso ({v.modello_letto})"
    if v.problemi:
        return False, "; ".join(v.problemi)
    if v.batteria_sostituita:
        return False, "batteria sostituita"
    if v.batteria is None:
        return False, "batteria non indicata"
    if v.batteria < 100:
        return False, f"batteria al {v.batteria}%"
    fonte = {"testo": "dal testo", "foto": "dalle foto", "sigillato": "sigillato"}.get(v.batteria_da, "")
    return True, f"100%, {fonte}, originale" if fonte else "100%, originale"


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
        return [b for b in ex.map(_scarica, urls[:MAX_FOTO]) if b]


class Verificatore:
    def __init__(self, modello: str = MODELLO, max_foto: int = MAX_FOTO):
        import anthropic
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(timeout=90, max_retries=2)
        self.modello = modello
        self.max_foto = max_foto
        self.chiamate = 0

    def verifica(self, a: Annuncio, nome_modello: str) -> Verifica:
        immagini = foto(a.immagini[: self.max_foto])
        testo = (f"Modello cercato: {nome_modello}\n"
                 f"Fonte: {a.fonte}\n"
                 f"Titolo: {a.titolo}\n"
                 f"Condizione dichiarata: {a.condizione or 'non indicata'}\n"
                 f"Prezzo: {fmt_euro(a.totale)}\n"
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
        if r.stop_reason == "refusal" or r.parsed_output is None:
            raise ErroreIA(f"risposta non utilizzabile (stop_reason={r.stop_reason})")
        return r.parsed_output
