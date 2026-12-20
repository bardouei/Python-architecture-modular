import numpy as np
import pytest
from data_core import Dataset, Standardizer


def test_pipeline(tmp_path):
    csv = tmp_path / "set.csv"
    csv.write_text("a,b,target\n1,4,low\n3,,low\n5,4,high\n7,4,high\n")
    dataset = Dataset.read(csv, columns=["a", "b"], target="target")
    train, held = dataset.split(seed=14)
    assert set(train.features[:, 0]).isdisjoint(held.features[:, 0])
    np.testing.assert_equal(held.features, dataset.split(seed=14)[1].features)
    assert set(held.labels) == set(train.labels) == {"low", "high"}
    scaler = Standardizer.fit(train.features)
    np.testing.assert_allclose(scaler.apply(train).features.mean(axis=0), [0, 0])
    assert np.isfinite(scaler.apply(held).features).all()
    assert [len(batch) for batch in dataset.batches(3, shuffle_seed=2)] == [3, 1]
    path = tmp_path / "sample.jsonl"
    path.write_text('{"a":1,"b":null,"label":"ok"}\n')
    assert Dataset.read(path, columns=["a", "b"], target="label").labels == ("ok",)
    with pytest.raises(ValueError):
        dataset.features[0, 0] = 4


def test_validation(tmp_path):
    data = Dataset([[1]], ["ok"])
    for fail in (
        lambda: data.split(),
        lambda: data.split(0),
        lambda: list(data.batches(0)),
        lambda: data.subset([-1]),
        lambda: Dataset([], []),
        lambda: Dataset([[1]], []),
        lambda: Dataset([[1]], ["a"], []),
        lambda: Dataset([[np.inf]], ["b"]),
        lambda: Dataset.from_records([], columns=["x"], target="x"),
        lambda: Dataset.from_records([{"x": True, "y": "ok"}], columns=["x"], target="y"),
        lambda: Dataset.from_records([{"x": 1}], columns=["x"], target="y"),
        lambda: Standardizer.fit([[np.nan]]),
        lambda: Standardizer.fit([[1]]).transform([[2, 1]]),
        lambda: Standardizer(np.ones(1), np.zeros(1)),
    ):
        with pytest.raises((ValueError, IndexError)):
            fail()
    for name in ("bad.csv", "bad.txt"):
        path = tmp_path / name
        path.write_text("a,a,b\n1,2,x")
        with pytest.raises(ValueError):
            Dataset.read(path, columns=["a"], target="b")


def test_invalid_labels_and_extremes():
    with pytest.raises(ValueError):
        Dataset.from_records([{"n": 1, "label": None}], columns=["n"], target="label")
    with np.errstate(over="ignore"), pytest.raises(ValueError):
        Standardizer(np.array([-1e308]), np.array([0.5])).transform([[1e308]])
