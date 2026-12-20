"""Numeric datasets and training-only preprocessing for supervised classification."""

import csv
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import numpy as np
from numpy.typing import ArrayLike, NDArray

type Matrix = NDArray[np.float64]


def matrix(values: ArrayLike, width: int | None = None) -> Matrix:
    result = np.array(values, dtype=np.float64, copy=True)
    if result.ndim != 2 or not result.size or (width is not None and result.shape[1] != width):
        raise ValueError("Expected a non-empty matrix with the configured feature count")
    if np.isinf(result).any():
        raise ValueError("Infinite features are unsupported")
    return result


@dataclass(frozen=True, init=False, eq=False)
class Dataset:
    features: Matrix
    labels: tuple[str, ...]
    columns: tuple[str, ...]

    def __init__(
        self, features: ArrayLike, labels: Sequence[str], columns: Sequence[str] | None = None
    ):
        x = matrix(features)
        names = tuple(columns) if columns is not None else tuple(f"x{i}" for i in range(x.shape[1]))
        if len(set(names)) != len(names) or len(names) != x.shape[1]:
            raise ValueError("Expected a distinct name per column")
        if (
            isinstance(labels, str)
            or len(labels) != len(x)
            or any(not isinstance(s, str) or not s.strip() for s in (*names, *labels))
        ):
            raise ValueError("Nonempty feature names and one string label per row are required")
        x.setflags(write=False)
        object.__setattr__(self, "features", x)
        object.__setattr__(self, "labels", tuple(labels))
        object.__setattr__(self, "columns", names)

    def __len__(self) -> int:
        return len(self.labels)

    @classmethod
    def from_records(
        cls, records: Iterable[Mapping[str, object]], *, columns: Sequence[str], target: str
    ) -> Self:
        if target in columns:
            raise ValueError("The target cannot be an input feature")
        rows: list[list[float]] = []
        labels: list[str] = []
        for number, row in enumerate(records, 1):
            try:
                if not isinstance(row, Mapping) or not isinstance(row[target], str):
                    raise ValueError
                labels.append(str(row[target]).strip())
                values: list[float] = []
                for key in columns:
                    value = row[key]
                    if value is None or value == "":
                        values.append(float("nan"))
                    elif isinstance(value, str | int | float) and not isinstance(value, bool):
                        values.append(float(value))
                    else:
                        raise ValueError
                rows.append(values)
            except (KeyError, ValueError, OverflowError):
                raise ValueError(f"Invalid record {number}") from None
        return cls(rows, labels, columns)

    @classmethod
    def read(cls, path: Path, *, columns: Sequence[str], target: str) -> Self:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            if path.suffix == ".csv":
                reader = csv.DictReader(stream)
                if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                    raise ValueError("Invalid CSV header")
                return cls.from_records(reader, columns=columns, target=target)
            if path.suffix == ".jsonl":
                return cls.from_records(
                    (json.loads(s) for s in stream if s.strip()), columns=columns, target=target
                )
            raise ValueError("Use CSV or JSONL")

    def subset(self, indices: Sequence[int]) -> Self:
        if any(i < 0 or i >= len(self) for i in indices):
            raise IndexError("Row index out of bounds")
        return type(self)(
            self.features[list(indices)], [self.labels[i] for i in indices], self.columns
        )

    def split(self, fraction: float = 0.2, *, seed: int = 0) -> tuple[Self, Self]:
        """Stratify by label and put at least one row per class in each partition."""
        if not 0 < fraction < 1:
            raise ValueError("Expected a held-out fraction between zero and one")
        rng = np.random.default_rng(seed)
        groups: dict[str, list[int]] = {}
        for index, label in enumerate(self.labels):
            groups.setdefault(label, []).append(index)
        train: list[int] = []
        test: list[int] = []
        for group in groups.values():
            if len(group) < 2:
                raise ValueError("Each class needs at least two rows")
            rng.shuffle(group)
            n = min(len(group) - 1, max(1, round(len(group) * fraction)))
            train.extend(group[n:])
            test.extend(group[:n])
        rng.shuffle(train)
        rng.shuffle(test)
        return self.subset(train), self.subset(test)

    def batches(self, size: int, *, shuffle_seed: int | None = None) -> Iterator[Self]:
        if size < 1:
            raise ValueError("Expected a positive batch size")
        order = list(range(len(self)))
        if shuffle_seed is not None:
            np.random.default_rng(shuffle_seed).shuffle(order)
        for start in range(0, len(self), size):
            yield self.subset(order[start : start + size])


@dataclass(frozen=True, eq=False)
class Standardizer:
    """Fill missing values using training means and scale using training deviations."""

    mean: Matrix
    scale: Matrix

    def __post_init__(self) -> None:
        if (
            self.mean.ndim != 1
            or not self.mean.size
            or self.scale.shape != self.mean.shape
            or not np.isfinite(self.mean).all()
            or not np.isfinite(self.scale).all()
            or np.any(self.scale <= 0)
        ):
            raise ValueError("Invalid standardizer")
        self.mean.setflags(write=False)
        self.scale.setflags(write=False)

    @classmethod
    def fit(cls, values: ArrayLike) -> Self:
        x = matrix(values)
        if np.isnan(x).all(axis=0).any():
            raise ValueError("Cannot fit an entirely missing column")
        std = np.nanstd(x, axis=0)
        return cls(np.nanmean(x, axis=0), np.where(std == 0, 1.0, std))

    def transform(self, values: ArrayLike) -> Matrix:
        x = matrix(values, len(self.mean))
        result: Matrix = (np.where(np.isnan(x), self.mean, x) - self.mean) / self.scale
        if not np.isfinite(result).all():
            raise ValueError("Scaling overflow")
        return result

    def apply(self, dataset: Dataset) -> Dataset:
        return Dataset(self.transform(dataset.features), dataset.labels, dataset.columns)
