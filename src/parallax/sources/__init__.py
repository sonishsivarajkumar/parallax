"""Evidence connectors and a registry for building them by name.

Add your own by subclassing :class:`Source` (or :class:`HttpSource`) and calling
:func:`register`. See ``docs/connectors.md``.
"""

from __future__ import annotations

from collections.abc import Callable

from parallax.sources.base import HttpSource, Source
from parallax.sources.clinicaltrials import ClinicalTrials
from parallax.sources.genetics import GnomADConstraint, OpenTargets
from parallax.sources.internal import InternalData
from parallax.sources.literature import EuropePMC, PubMed

__all__ = [
    "ClinicalTrials",
    "EuropePMC",
    "GnomADConstraint",
    "HttpSource",
    "InternalData",
    "OpenTargets",
    "PubMed",
    "Source",
    "build_sources",
    "register",
]

_REGISTRY: dict[str, Callable[[], Source]] = {
    "europepmc": EuropePMC,
    "pubmed": PubMed,
    "clinicaltrials": ClinicalTrials,
    "opentargets": OpenTargets,
    "gnomad": GnomADConstraint,
}


def register(name: str, factory: Callable[[], Source]) -> None:
    _REGISTRY[name] = factory


def available() -> list[str]:
    return sorted(_REGISTRY)


def build_sources(names: list[str]) -> dict[str, Source]:
    unknown = [n for n in names if n not in _REGISTRY]
    if unknown:
        raise ValueError(f"unknown sources {unknown}; available: {available()}")
    return {n: _REGISTRY[n]() for n in names}
