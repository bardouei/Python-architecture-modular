# DataCore

Build a labeled numeric table from Python records, CSV or JSONL. The target column stays out of the features.

```python
from data_core import Dataset, Standardizer

samples = Dataset([[1, 2], [2, 4], [8, 8], [9, 10]], ["a", "a", "b", "b"])
train, test = samples.split(0.25, seed=3)
scale = Standardizer.fit(train.features)
assert len(scale.apply(test)) == 2
assert sum(len(batch) for batch in train.batches(2, shuffle_seed=7)) == len(train)
```

Use `Dataset.read(path, columns=["length", "width"], target="category")` with a pathlib path. Empty cells and null values become missing features. Fit the standardizer only on training data. Each class must have two or more examples for a stratified split. The requested fraction is rounded per class. For ordered or grouped data, use explicit row indices with `subset` to prevent leakage.
