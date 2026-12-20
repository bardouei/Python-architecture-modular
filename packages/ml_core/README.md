# MLCore

Train a small neural network with one tanh hidden layer and a softmax output. Training standardizes numeric columns and imputes missing values using the training partition.

```python
from data_core import Dataset
from ml_core import Classifier

data = Dataset([[-3], [-2], [-1], [1], [2], [3]], ["left"] * 3 + ["right"] * 3)
train, test = data.split(seed=5)
model, history = Classifier.train(train, epochs=60, seed=2)
print(model.evaluate(test))
print(model.classes, model.probabilities([[2.5]]), model.predict([[2.5]]))
```

Pass a separate validation dataset and patience for early stopping. The model retains the lowest loss checkpoint. `evaluate` reports accuracy, macro F1 across the trained classes, log loss and a confusion matrix with true classes as rows. `save(path)` and `Classifier.load(path)` use NumPy arrays without pickle. Load trusted artifacts only. Keep the same feature order at inference. The implementation is intended for small in-memory CPU datasets.
