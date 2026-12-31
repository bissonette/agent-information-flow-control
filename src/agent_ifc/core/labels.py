"""Immutable confidentiality labels and source evidence."""

from __future__ import annotations

from dataclasses import dataclass


def _identifier(value: str, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be nonempty without surrounding whitespace")


@dataclass(frozen=True, slots=True)
class Readers:
    """A finite set of exact principal IDs, or the symbolic universal set.

    IDs are opaque and case sensitive. No string acts as a wildcard.
    The universal set includes future and anonymous recipients.
    """

    members: frozenset[str]
    is_all: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.members, frozenset):
            raise TypeError("members must be a frozenset")
        if type(self.is_all) is not bool:
            raise TypeError("is_all must be a boolean")
        if self.is_all and self.members:
            raise ValueError("the universal set has no enumerated members")
        for principal in self.members:
            _identifier(principal, "principal")

    @classmethod
    def all(cls) -> Readers:
        return cls(frozenset(), is_all=True)

    @classmethod
    def of(cls, *ids: str) -> Readers:
        return cls(frozenset(ids))

    @property
    def is_empty(self) -> bool:
        return not self.is_all and not self.members

    def intersect(self, other: Readers) -> Readers:
        """Combine two confidentiality restrictions."""
        if not isinstance(other, Readers):
            raise TypeError("other must be Readers")
        if self.is_all:
            return other
        if other.is_all:
            return self
        return Readers(self.members & other.members)

    def is_subset_of(self, other: Readers) -> bool:
        """Return whether every principal here is included in other."""
        if not isinstance(other, Readers):
            raise TypeError("other must be Readers")
        return other.is_all or (not self.is_all and self.members <= other.members)


@dataclass(frozen=True, slots=True)
class SourceRef:
    """Versioned source paired with its access snapshot at read time."""

    source_id: str
    version: str
    at_read: Readers | None

    def __post_init__(self) -> None:
        _identifier(self.source_id, "source_id")
        _identifier(self.version, "version")
        if self.at_read is not None and not isinstance(self.at_read, Readers):
            raise TypeError("at_read must be Readers or None")


@dataclass(frozen=True, slots=True)
class Evidence:
    """Transitive source dependencies and the completeness of their provenance.

    A source with unknown read permissions is still an identified root.
    An input with no roots is a gap and remains one after any join.
    """

    roots: frozenset[SourceRef]
    complete: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.roots, frozenset) or not all(
            isinstance(root, SourceRef) for root in self.roots
        ):
            raise TypeError("roots must be a frozenset of SourceRef")
        if type(self.complete) is not bool:
            raise TypeError("complete must be a boolean")
        if not self.roots:
            object.__setattr__(self, "complete", False)

    def join(self, other: Evidence) -> Evidence:
        """Preserve all known roots and any gaps in either input."""
        if not isinstance(other, Evidence):
            raise TypeError("other must be Evidence")
        return Evidence(self.roots | other.roots, self.complete and other.complete)
