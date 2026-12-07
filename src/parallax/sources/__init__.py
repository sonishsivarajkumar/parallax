"""Evidence connectors and a registry for building them by name.

Add your own by subclassing :class:`Source` (or :class:`HttpSource`) and calling
:func:`register`. See ``docs/connectors.md``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from parallax.sources.base import HttpSource, Source
from parallax.sources.clinicaltrials import ClinicalTrials
from parallax.sources.drugs import ChEMBL, OpenFDA
from parallax.sources.genetics import GnomADConstraint, OpenTargets
from parallax.sources.internal import InternalData
from parallax.sources.knowledge import KnowledgeBase
from parallax.sources.literature import EuropePMC, PubMed
from parallax.sources.targets import GTEx, TargetProfile, UniProt

if TYPE_CHECKING:
    from parallax.store import Store

__all__ = [
    "ChEMBL",
    "ClinicalTrials",
    "EuropePMC",
    "GTEx",
    "GnomADConstraint",
    "HttpSource",
    "InternalData",
    "KnowledgeBase",
    "OpenFDA",
    "OpenTargets",
    "PubMed",
    "Source",
    "TargetProfile",
    "UniProt",
    "build_sources",
    "register",
]

_REGISTRY: dict[str, Callable[[], Source]] = {
    "europepmc": EuropePMC,
    "pubmed": PubMed,
    "clinicaltrials": ClinicalTrials,
    "opentargets": OpenTargets,
    "gnomad": GnomADConstraint,
    "targetprofile": TargetProfile,
    "uniprot": UniProt,
    "gtex": GTEx,
    "openfda": OpenFDA,
    "chembl": ChEMBL,
}


def register(name: str, factory: Callable[[], Source]) -> None:
    _REGISTRY[name] = factory


def available() -> list[str]:
    return sorted([*_REGISTRY, "knowledge"])


def build_sources(names: list[str], store: Store | None = None) -> dict[str, Source]:
    """Instantiate sources by name. ``knowledge`` needs the workspace ``store``."""
    unknown = [n for n in names if n not in _REGISTRY and n != "knowledge"]
    if unknown:
        raise ValueError(f"unknown sources {unknown}; available: {available()}")
    out: dict[str, Source] = {}
    for n in names:
        if n == "knowledge":
            if store is None:
                raise ValueError("the 'knowledge' source needs a workspace store")
            out[n] = KnowledgeBase(store)
        else:
            out[n] = _REGISTRY[n]()
    return out
