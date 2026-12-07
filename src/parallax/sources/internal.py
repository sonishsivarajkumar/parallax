"""Internal (proprietary) data source.

Reads local files - CSV/TSV tables (e.g. differential-expression results), Markdown or
plain-text notes - and serves them through the same ``search`` interface as public
sources, using a small BM25 ranker. Nothing is uploaded anywhere: only the snippets the
engine selects are placed in prompts, and with the offline or a self-hosted provider
nothing leaves the machine at all.
"""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from pathlib import Path

from parallax.models import Document, InternalDataset
from parallax.sources.base import Source

_TOKEN = re.compile(r"[A-Za-z0-9\-]+")


def _tok(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text) if len(t) > 1]


class InternalData(Source):
    name = "internal"
    description = "Your team's own files (tables, DE results, notes). Stays local."

    def __init__(self, datasets: list[InternalDataset], base_dir: Path | None = None) -> None:
        self.records: list[Document] = []
        for ds in datasets:
            path = Path(ds.path)
            if not path.is_absolute() and base_dir is not None:
                path = base_dir / path
            self.records.extend(self._load(ds, path))
        self._tf = [Counter(_tok(f"{d.title} {d.text}")) for d in self.records]
        self._df: Counter[str] = Counter()
        for tf in self._tf:
            self._df.update(tf.keys())
        self._avg = sum(sum(tf.values()) for tf in self._tf) / max(len(self._tf), 1)

    def _load(self, ds: InternalDataset, path: Path) -> list[Document]:
        if not path.exists():
            raise FileNotFoundError(f"internal dataset {ds.name!r} not found at {path}")
        if path.suffix.lower() in (".csv", ".tsv"):
            delim = "\t" if path.suffix.lower() == ".tsv" else ","
            with path.open(newline="") as fh:
                rows = list(csv.DictReader(fh, delimiter=delim))
            docs = []
            for i, row in enumerate(rows):
                key = next(iter(row.values()), str(i))
                body = "; ".join(f"{k}={v}" for k, v in row.items())
                docs.append(
                    Document(
                        source=self.name,
                        identifier=f"{ds.name}#{i + 1}",
                        title=f"{ds.name}: {key}",
                        text=f"{ds.description} {body}".strip(),
                        url="",  # never leak local paths into shareable memos
                        metadata={"dataset": ds.name, "row": row},
                    )
                )
            return docs
        text = path.read_text()
        chunks = [c.strip() for c in re.split(r"\n\s*\n", text) if c.strip()]
        return [
            Document(
                source=self.name,
                identifier=f"{ds.name}#p{i + 1}",
                title=f"{ds.name} (section {i + 1})",
                text=chunk,
                url="",  # never leak local paths into shareable memos
                metadata={"dataset": ds.name},
            )
            for i, chunk in enumerate(chunks)
        ]

    def search(self, query: str, limit: int = 5) -> list[Document]:
        q = _tok(query)
        n = len(self.records)
        scored = []
        for doc, tf in zip(self.records, self._tf, strict=True):
            length = sum(tf.values())
            s = 0.0
            for term in q:
                if term not in tf:
                    continue
                idf = math.log(1 + (n - self._df[term] + 0.5) / (self._df[term] + 0.5))
                f = tf[term]
                s += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * length / max(self._avg, 1)))
            if s > 0:
                scored.append((s, doc))
        scored.sort(key=lambda x: -x[0])
        return [d for _, d in scored[:limit]]
