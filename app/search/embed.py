"""Text in Vektoren übersetzen: bge-m3 (quantisiert, ONNX int8) auf der CPU.

Entscheidung in docs/bewertung.md (Abschnitt 4): strata bietet keine Embeddings und belegt die GPU. bge-m3 war schon
in chroma-knowha das Modell und kann Deutsch. Die quantisierte Fassung (≈ 570 MB statt ≈ 2,3 GB) passt in den
knappen Arbeitsspeicher. Gerechnet wird mit onnxruntime, zerlegt mit tokenizers; keine weitere Bibliothek.

Das Modell wird beim ersten Gebrauch aus einer festen Revision bei Hugging Face geladen und per SHA-256 geprüft.
Wer den Server ohne Internet betreibt, legt die beiden Dateien selbst in das Modellverzeichnis.
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import numpy as np

MODEL_NAME = "bge-m3-int8"  # steht in chunk.embedding_model; ändert es sich, wird neu eingebettet
DIMENSIONS = 1024
MAX_TOKENS = 512  # Stücke sind kürzer (story ≤ 1.500 Zeichen); die Grenze schützt nur vor Ausreißern
_REVISION = "4de13258303883538bd53b696b452bf8099f0858"
_BASE = f"https://huggingface.co/Xenova/bge-m3/resolve/{_REVISION}/"
FILES = {  # Datei im Modellverzeichnis: (Pfad im Repo, Größe, SHA-256)
    "model_quantized.onnx": ("onnx/model_quantized.onnx", 569_694_530,
                             "0826f8c1ab9edf1801db86c61919d4d108e8bfc0b809ec823ad366882ff0b77d"),
    "tokenizer.json": ("tokenizer.json", 17_082_821,
                       "6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790"),
}
TOTAL_BYTES = sum(size for _, size, _ in FILES.values())


class EmbedError(Exception):
    """Modell fehlt, Download gescheitert oder Datei beschädigt."""


class Embedder(Protocol):
    name: str

    def encode(self, texts: list[str]) -> np.ndarray:
        """Normierte Vektoren, eine Zeile je Text (float32)."""
        ...


def model_present(model_dir: Path) -> bool:
    return all((model_dir / f).is_file() and (model_dir / f).stat().st_size == size
               for f, (_, size, _) in FILES.items())


def download_model(model_dir: Path, progress: Callable[[int], None] | None = None,
                   stop: Callable[[], bool] | None = None) -> None:
    """Lädt fehlende Dateien. progress bekommt die bisher geladenen Bytes (über alle Dateien). Erst nach geprüfter
    Prüfsumme wird die Datei unter ihrem Namen abgelegt; ein abgebrochener Download hinterlässt nur eine .part-Datei."""
    model_dir.mkdir(parents=True, exist_ok=True)
    done = 0
    for name, (path, size, sha) in FILES.items():
        target = model_dir / name
        if target.is_file() and target.stat().st_size == size:
            done += size
            if progress:
                progress(done)
            continue
        part = target.with_suffix(target.suffix + ".part")
        digest = hashlib.sha256()
        try:
            with urllib.request.urlopen(_BASE + path, timeout=60) as response, open(part, "wb") as out:
                while chunk := response.read(1 << 20):
                    if stop and stop():
                        raise EmbedError("Download angehalten")
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done)
        except OSError as exc:
            raise EmbedError(f"Download von {name} gescheitert ({exc.__class__.__name__})") from None
        if digest.hexdigest() != sha:
            part.unlink(missing_ok=True)
            raise EmbedError(f"Prüfsumme von {name} stimmt nicht")
        os.replace(part, target)


class BgeM3:
    """bge-m3, dichte Vektoren: CLS-Token der letzten Schicht, auf Länge 1 normiert (wie im Modell vorgesehen)."""

    name = MODEL_NAME

    def __init__(self, model_dir: Path, threads: int = 2) -> None:
        if not model_present(model_dir):
            raise EmbedError(f"Modell fehlt in {model_dir}")
        import onnxruntime as ort
        from tokenizers import Padding, Tokenizer, Truncation

        tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        tokenizer.truncation = Truncation(MAX_TOKENS)
        tokenizer.padding = Padding(pad_id=1, pad_token="<pad>")  # <pad> hat bei XLM-RoBERTa (bge-m3) die Nummer 1
        self._tokenizer = tokenizer.compile()  # tokenizers ≥ 1.0: Einstellungen gelten erst nach compile()
        if self._tokenizer.token_to_id("<pad>") != 1:
            raise EmbedError("Unerwarteter Tokenizer: <pad> ist nicht 1")
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, threads)
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(str(model_dir / "model_quantized.onnx"), options,
                                             providers=["CPUExecutionProvider"])
        self._inputs = {i.name for i in self._session.get_inputs()}

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, DIMENSIONS), dtype=np.float32)
        batch = self._tokenizer.encode_batch(texts)
        feed = {"input_ids": np.array([e.ids for e in batch], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in batch], dtype=np.int64)}
        if "token_type_ids" in self._inputs:
            feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
        hidden = self._session.run(None, {k: v for k, v in feed.items() if k in self._inputs})[0]
        cls = hidden[:, 0, :].astype(np.float32)
        return cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)
