"""Offline image classification and retrieval over a small local reference library."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from ai_core import KnowledgeBase, LatentEmbeddings
from data_core import Dataset
from ml_core import Classifier
from storage_core import Database
from vector_core import Index, create_vector_schema
from vision_core import Image, detect, segment


def features(image: Image) -> list[float]:
    mask = segment(image, (45, 80, 80), (85, 255, 255))
    regions = detect(mask, label="marker", min_pixels=12)
    if len(regions) != 1:
        raise ValueError("Expected one green marker")
    box = regions[0]
    return [box.width / box.height, box.width * box.height / mask.size]


def sample(width: int, height: int) -> Image:
    image = np.zeros((64, 64, 3), dtype=np.uint8)
    image[4 : 4 + height, 5 : 5 + width, 1] = 220
    return image


def train(path: Path) -> str:
    rows = []
    labels = []
    for size in range(8, 26):
        for label, width, height in (("tall", size, size * 2), ("wide", size * 2, size)):
            rows.append(features(sample(width, height)))
            labels.append(label)
    dataset = Dataset(rows, labels, ["aspect", "area"])
    development, test = dataset.split(seed=6)
    train, validation = development.split(seed=12)
    model, history = Classifier.train(train, validation=validation, seed=5, epochs=80)
    model.save(path)
    restored = Classifier.load(path)
    report = restored.evaluate(test)
    print(
        f"Generated shapes | {len(history)} epochs | {len(test)} held out | macro F1 {report.macro_f1:.2f}"
    )
    return restored.predict([features(sample(29, 12))])[0]


async def main() -> None:
    with TemporaryDirectory() as tmp:
        label = await asyncio.to_thread(train, Path(tmp) / "classifier.npz")
        notes = {
            "landscape": "Wide markers fit a horizontal layout.",
            "portrait": "Tall markers fit a vertical layout.",
            "color": "Green is the accepted marker color.",
        }
        encoder = LatentEmbeddings.fit(list(notes.values()))
        async with Database(f"sqlite:///{Path(tmp) / 'reference.sqlite'}") as db:
            await create_vector_schema(db)
            index = Index(
                db,
                tenant="example",
                collection="guides",
                model=encoder.model,
                dimension=encoder.dimension,
            )
            library = KnowledgeBase(index, encoder)
            for key, body in notes.items():
                await library.ingest(key, body)
            answer = await library.ask(f"{label} markers", limit=1)
            if label != "wide" or not answer.sources or answer.sources[0].source != "landscape":
                raise RuntimeError("Unexpected classification or retrieval result")
            print(f"Prediction {label} | {answer.text} | Source {answer.sources[0].source}")


if __name__ == "__main__":
    asyncio.run(main())
