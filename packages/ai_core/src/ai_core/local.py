"""Small offline latent semantic index using TF-IDF and truncated SVD."""

import asyncio
import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Self

import numpy as np
from numpy.typing import NDArray

from .providers import UnknownTerms

type Array = NDArray[np.float64]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())


def _counts(texts: Sequence[str], vocabulary: dict[str, int]) -> Array:
    matrix = np.zeros((len(texts), len(vocabulary)))
    for i, text in enumerate(texts):
        for word, count in Counter(_words(text)).items():
            if word in vocabulary:
                matrix[i, vocabulary[word]] = 1 + np.log(count)
    return matrix


class LatentEmbeddings:
    """Fit once per trusted corpus, then reuse the model for documents and queries."""

    def __init__(self, words: Sequence[str], idf: Array, basis: Array):
        self._vocabulary = {term: i for i, term in enumerate(words)}
        if (
            len(self._vocabulary) != len(words)
            or idf.shape != (len(words),)
            or basis.ndim != 2
            or basis.shape[1] != len(words)
            or not basis.size
            or not np.isfinite(basis).all()
            or not np.isfinite(idf).all()
            or (idf <= 0).any()
        ):
            raise ValueError("Invalid latent embedding model")
        self._idf = idf.copy()
        self._basis = basis.copy()
        self.dimension = basis.shape[0]
        fingerprint = hashlib.sha256(json.dumps(list(words)).encode())
        fingerprint.update(self._idf.tobytes())
        fingerprint.update(self._basis.tobytes())
        self.model = "lsa-v1-" + fingerprint.hexdigest()

    @classmethod
    def fit(cls, texts: Sequence[str], *, components: int = 64) -> Self:
        if isinstance(texts, str) or not texts or not 1 <= components <= 1024:
            raise ValueError("Invalid training corpus or component count")
        words = sorted({word for text in texts for word in _words(text)})
        if not words or len(texts) * len(words) > 2_000_000:
            raise ValueError("Expected a small nonempty document-term matrix")
        counts = _counts(texts, {word: i for i, word in enumerate(words)})
        idf = np.log((len(texts) + 1) / (1 + (counts > 0).sum(axis=0))) + 1
        weighted = counts * idf
        lengths = np.linalg.norm(weighted, axis=1, keepdims=True)
        if (lengths == 0).any():
            raise ValueError("Training documents must contain words")
        _, singular, vt = np.linalg.svd(weighted / lengths, full_matrices=False)
        rank = int(np.count_nonzero(singular > singular[0] * 1e-10))
        return cls(words, idf, vt[: min(components, rank)])

    def _encode(self, texts: Sequence[str]) -> list[list[float]]:
        results: list[list[float]] = []
        batch = max(1, min(64, 2_000_000 // len(self._vocabulary)))
        for start in range(0, len(texts), batch):
            projected = (
                _counts(texts[start : start + batch], self._vocabulary) * self._idf
            ) @ self._basis.T
            lengths = np.linalg.norm(projected, axis=1, keepdims=True)
            if (lengths < 1e-10).any():
                raise UnknownTerms("Text has no representation in the fitted space")
            results.extend((projected / lengths).tolist())
        return results

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if isinstance(texts, str) or not texts:
            raise ValueError("Expected a nonempty sequence")
        return await asyncio.to_thread(self._encode, tuple(texts))

    def save(self, path: Path) -> None:
        with path.open("wb") as stream:
            np.savez_compressed(
                stream, version=1, words=list(self._vocabulary), idf=self._idf, basis=self._basis
            )

    @classmethod
    def load(cls, path: Path) -> Self:
        with np.load(path, allow_pickle=False) as archive:
            if archive["version"].item() != 1:
                raise ValueError("Unsupported embedding version")
            return cls(
                tuple(map(str, archive["words"])),
                archive["idf"].astype(float),
                archive["basis"].astype(float),
            )
