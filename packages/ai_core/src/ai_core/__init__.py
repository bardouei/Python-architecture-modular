"""Text embeddings, chat and retrieval-augmented generation."""

from .local import LatentEmbeddings
from .providers import (
    Chat,
    Embedder,
    Message,
    ProviderError,
    RemoteChat,
    RemoteEmbeddings,
    UnknownTerms,
)
from .retrieval import Answer, KnowledgeBase, split_text

__all__ = [
    "Answer",
    "Chat",
    "Embedder",
    "KnowledgeBase",
    "LatentEmbeddings",
    "Message",
    "ProviderError",
    "RemoteChat",
    "RemoteEmbeddings",
    "UnknownTerms",
    "split_text",
]
