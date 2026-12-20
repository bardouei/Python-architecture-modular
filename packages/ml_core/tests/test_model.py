import numpy as np
import pytest
from data_core import Dataset
from ml_core import Classifier


def test_nonlinear_fit_metrics_and_reload(tmp_path):
    data = Dataset(
        [[-1, -1], [-1, 1], [1, -1], [1, 1]] * 30, ["same", "different", "different", "same"] * 30
    )
    train, test = data.split(seed=24)
    train, valid = train.split(seed=7)
    model, history = Classifier.train(train, validation=valid, epochs=90, seed=3, batch_size=12)
    report = model.evaluate(test)
    assert history[-1].validation_loss < history[0].validation_loss
    assert report.accuracy == report.macro_f1 == 1
    assert report.confusion == ((12, 0), (0, 12)) and report.log_loss < 0.1
    path = tmp_path / "model.npz"
    model.save(path)
    restored = Classifier.load(path)
    np.testing.assert_equal(
        restored.probabilities(data.features), model.probabilities(data.features)
    )
    assert restored.predict(test.features) == list(test.labels)
    assert np.isclose(restored.probabilities([[np.nan, 1]]).sum(), 1)
    np.savez(path, version=2)
    with pytest.raises(ValueError):
        Classifier.load(path)


def test_deterministic_training_and_invalid_inputs():
    data = Dataset([[1], [2]], ["a", "b"])
    original, _ = Classifier.train(data, epochs=3)
    copy, _ = Classifier.train(data, epochs=3)
    np.testing.assert_equal(original.probabilities([[2]]), copy.probabilities([[2]]))
    _, short = Classifier.train(data, validation=Dataset([[1], [2]], ["b", "a"]), patience=1)
    assert len(short) < 100
    with pytest.raises(ValueError):
        Classifier.train(data, hidden=0)
    with pytest.raises(ValueError):
        Classifier.train(Dataset([[0]], ["a"]))
    with pytest.raises(ValueError):
        original.evaluate(Dataset([[1]], ["unknown"]))
    with pytest.raises(ValueError):
        Classifier(("x",), ("a",), original.scaler, [np.zeros(1)] * 4)
