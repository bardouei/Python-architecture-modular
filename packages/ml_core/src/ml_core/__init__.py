"""A small, reproducible feed-forward classifier for numeric feature tables."""

from dataclasses import dataclass
from pathlib import Path
from typing import Self

import numpy as np
from data_core import Dataset, Matrix, Standardizer
from numpy.typing import ArrayLike, NDArray


@dataclass(frozen=True)
class Report:
    classes: tuple[str, ...]
    accuracy: float
    macro_f1: float
    confusion: tuple[tuple[int, ...], ...]
    log_loss: float


@dataclass(frozen=True)
class Epoch:
    number: int
    train_loss: float
    validation_loss: float | None


def _loss(p: Matrix, y: NDArray[np.int64]) -> float:
    return float(-np.log(np.clip(p[np.arange(len(y)), y], 1e-15, 1)).mean())


def _forward(x: Matrix, weights: list[Matrix]) -> tuple[Matrix, Matrix]:
    w1, b1, w2, b2 = weights
    hidden = np.tanh(x @ w1 + b1)
    scores = hidden @ w2 + b2
    exps = np.exp(scores - scores.max(axis=1, keepdims=True))
    probs = exps / exps.sum(axis=1, keepdims=True)
    if not np.isfinite(probs).all():
        raise ValueError("Non-finite model output")
    return hidden, probs


def _targets(
    data: Dataset, columns: tuple[str, ...], classes: tuple[str, ...]
) -> NDArray[np.int64]:
    if data.columns != columns or not set(data.labels).issubset(classes):
        raise ValueError("Unknown class or mismatched feature order")
    indexes = {label: n for n, label in enumerate(classes)}
    return np.array([indexes[name] for name in data.labels], dtype=np.int64)


class Classifier:
    """One tanh hidden layer, softmax output, mini-batch gradient descent."""

    def __init__(
        self,
        columns: tuple[str, ...],
        classes: tuple[str, ...],
        scaler: Standardizer,
        weights: list[Matrix],
    ) -> None:
        w1, b1, w2, b2 = weights
        if (
            len(classes) < 2
            or len(set(classes)) != len(classes)
            or len(columns) != len(scaler.mean)
            or len(set(columns)) != len(columns)
            or any(not item.strip() for item in columns + classes)
            or b1.ndim != 1
            or not b1.size
            or b2.shape != (len(classes),)
            or w1.shape != (len(columns), b1.size)
            or w2.shape != (b1.size, len(classes))
            or not all(np.isfinite(w).all() for w in weights)
        ):
            raise ValueError("Invalid classifier parameters")
        self.columns = columns
        self.classes = classes
        self.scaler = scaler
        self._weights = [w.copy() for w in weights]

    @classmethod
    def train(
        cls,
        training: Dataset,
        *,
        validation: Dataset | None = None,
        epochs: int = 100,
        hidden: int = 16,
        learning_rate: float = 0.1,
        batch_size: int = 32,
        seed: int = 0,
        patience: int = 12,
    ) -> tuple[Self, list[Epoch]]:
        if min(epochs, hidden, batch_size, patience) < 1 or not 0 < learning_rate <= 1:
            raise ValueError("Invalid training parameters")
        classes = tuple(sorted(set(training.labels)))
        if len(classes) < 2:
            raise ValueError("Training requires at least two classes")
        scaler = Standardizer.fit(training.features)
        x = scaler.transform(training.features)
        y = _targets(training, training.columns, classes)
        valid = None
        if validation is not None:
            valid = (
                scaler.transform(validation.features),
                _targets(validation, training.columns, classes),
            )
        rng = np.random.default_rng(seed)
        weights: list[Matrix] = [
            rng.normal(0, 1 / np.sqrt(x.shape[1]), (x.shape[1], hidden)),
            np.zeros(hidden),
            rng.normal(0, 1 / np.sqrt(hidden), (hidden, len(classes))),
            np.zeros(len(classes)),
        ]
        best: list[Matrix] = []
        best_loss = float("inf")
        stale = 0
        history: list[Epoch] = []
        for epoch in range(1, epochs + 1):
            order = rng.permutation(len(x))
            for start in range(0, len(order), batch_size):
                idx = order[start : start + batch_size]
                batch = x[idx]
                activations, delta = _forward(batch, weights)
                delta[np.arange(len(idx)), y[idx]] -= 1
                delta /= len(idx)
                gradient = (delta @ weights[2].T) * (1 - activations**2)
                weights[0] -= learning_rate * (batch.T @ gradient)
                weights[1] -= learning_rate * gradient.sum(axis=0)
                weights[2] -= learning_rate * (activations.T @ delta)
                weights[3] -= learning_rate * delta.sum(axis=0)
            train_loss = _loss(_forward(x, weights)[1], y)
            val_loss = (
                _loss(_forward(valid[0], weights)[1], valid[1]) if valid is not None else None
            )
            history.append(Epoch(epoch, train_loss, val_loss))
            score = val_loss if val_loss is not None else train_loss
            if score < best_loss:
                best = [w.copy() for w in weights]
                best_loss = score
                stale = 0
            elif valid is not None:
                stale += 1
                if stale >= patience:
                    break
        return cls(training.columns, classes, scaler, best), history

    def probabilities(self, values: ArrayLike) -> Matrix:
        return _forward(self.scaler.transform(values), self._weights)[1]

    def predict(self, values: ArrayLike) -> list[str]:
        return [self.classes[i] for i in self.probabilities(values).argmax(axis=1)]

    def evaluate(self, data: Dataset) -> Report:
        y = _targets(data, self.columns, self.classes)
        probs = self.probabilities(data.features)
        pred = probs.argmax(axis=1)
        confusion = np.zeros((len(self.classes), len(self.classes)), dtype=np.int64)
        np.add.at(confusion, (y, pred), 1)
        denom = confusion.sum(axis=0) + confusion.sum(axis=1)
        f1 = 2 * np.diag(confusion) / np.maximum(denom, 1)
        return Report(
            self.classes,
            float((pred == y).mean()),
            float(f1.mean()),
            tuple(tuple(int(n) for n in row) for row in confusion),
            _loss(probs, y),
        )

    def save(self, path: Path) -> None:
        with path.open("wb") as stream:
            np.savez_compressed(
                stream,
                version=1,
                columns=self.columns,
                classes=self.classes,
                mean=self.scaler.mean,
                scale=self.scaler.scale,
                w0=self._weights[0],
                w1=self._weights[1],
                w2=self._weights[2],
                w3=self._weights[3],
            )

    @classmethod
    def load(cls, path: Path) -> Self:
        with np.load(path, allow_pickle=False) as archive:
            if archive["version"].item() != 1:
                raise ValueError("Unsupported model version")
            return cls(
                tuple(map(str, archive["columns"])),
                tuple(map(str, archive["classes"])),
                Standardizer(archive["mean"].astype(float), archive["scale"].astype(float)),
                [archive[f"w{i}"].astype(float) for i in range(4)],
            )
