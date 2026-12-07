"""The workspace's own memory as an evidence source.

Every completed run is indexed into the knowledge base (see :meth:`Store.index_run`).
Adding ``knowledge`` to a run's sources lets new questions start from what earlier
questions already established about the same entities: knowledge compounds across
questions and programs instead of being re-discovered. Citations keep pointing at the
*original* source (PMID, NCT id, ...), and synthetic demo evidence is never reused.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from parallax.models import Document
from parallax.sources.base import Source

if TYPE_CHECKING:
    from parallax.store import Store


class KnowledgeBase(Source):
    name = "knowledge"
    description = (
        "Evidence established by earlier runs in this workspace (with original citations)."
    )

    def __init__(self, store: Store, include_illustrative: bool = False) -> None:
        self.store = store
        self.include_illustrative = include_illustrative

    def search(self, query: str, limit: int = 5) -> list[Document]:
        q = " ".join(query.casefold().split())
        keys = sorted((k for k in self.store.kb_keys() if k and k in q), key=len, reverse=True)
        docs: list[Document] = []
        seen: set[tuple[str, str]] = set()
        for key in keys:
            for row in self.store.kb_evidence(key):
                if row["illustrative"] and not self.include_illustrative:
                    continue
                ident = (row["source"], row["identifier"])
                if ident in seen:
                    continue
                seen.add(ident)
                docs.append(
                    Document(
                        source=row["source"],
                        identifier=row["identifier"],
                        title=row["title"] or row["claim"][:120],
                        text=f"{row['claim']} {row['snippet'] or ''}".strip(),
                        url=row["url"] or "",
                        year=row["year"],
                        metadata={
                            "via": "knowledge",
                            "prior_run": row["run_id"],
                            "prior_stance": row["stance"],
                        },
                    )
                )
                if len(docs) >= limit:
                    return docs
        return docs
