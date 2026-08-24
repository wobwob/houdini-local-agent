"""Stdlib-only modeling requirement selection shared by the Houdini-side UI/state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


_REQUIREMENT_NAMES = (
    "controller_null",
    "comments",
    "cleanup",
    "network_boxes",
    "object_merges",
    "create_hda",
)


@dataclass(frozen=True)
class RequirementSelection:
    """Immutable checkbox state captured for one Local Agent proposal."""

    controller_null: bool = False
    comments: bool = False
    cleanup: bool = False
    network_boxes: bool = False
    object_merges: bool = False
    create_hda: bool = False

    def __post_init__(self) -> None:
        """Keep the finished-asset controller rule true in every UI snapshot."""
        for name in _REQUIREMENT_NAMES:
            if not isinstance(getattr(self, name), bool):
                raise TypeError("Modeling requirement %r must be a boolean." % name)
        if self.create_hda and self.controller_null:
            object.__setattr__(self, "controller_null", False)

    def to_dict(self) -> dict[str, bool]:
        """Return the exact JSON-ready shape consumed by the FastAPI service."""
        return {
            "controller_null": self.controller_null,
            "comments": self.comments,
            "cleanup": self.cleanup,
            "network_boxes": self.network_boxes,
            "object_merges": self.object_merges,
            "create_hda": self.create_hda,
        }

    @classmethod
    def from_mapping(
        cls, value: Mapping[str, bool] | "RequirementSelection" | None
    ) -> "RequirementSelection":
        """Create one validated immutable snapshot from UI-owned values."""
        if value is None:
            return cls()
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("Modeling requirements must be a mapping or RequirementSelection.")
        unexpected = set(value) - set(_REQUIREMENT_NAMES)
        if unexpected:
            raise ValueError(
                "Unknown modeling requirement(s): %s." % ", ".join(sorted(unexpected))
            )
        values: dict[str, bool] = {}
        for name in _REQUIREMENT_NAMES:
            checked = value.get(name, False)
            if not isinstance(checked, bool):
                raise TypeError("Modeling requirement %r must be a boolean." % name)
            values[name] = checked
        return cls(**values)


@dataclass(frozen=True)
class HdaEnvironment:
    """Trusted Houdini capability metadata frozen with one proposal lineage."""

    default_file_extension: str

    def __post_init__(self) -> None:
        if not isinstance(self.default_file_extension, str):
            raise TypeError("Houdini's default HDA file extension must be text.")
        extension = self.default_file_extension.strip().lstrip(".")
        if not extension:
            raise ValueError("Houdini's default HDA file extension must not be empty.")
        if not extension.replace("_", "").isalnum():
            raise ValueError("Houdini's default HDA file extension is invalid.")
        object.__setattr__(self, "default_file_extension", extension)

    def to_dict(self) -> dict[str, str]:
        return {"default_file_extension": self.default_file_extension}

    @classmethod
    def from_mapping(
        cls, value: Mapping[str, str] | "HdaEnvironment" | None
    ) -> "HdaEnvironment" | None:
        """Validate fixed trusted metadata without importing service dependencies."""
        if value is None:
            return None
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("HDA environment metadata must be a mapping or HdaEnvironment.")
        if set(value) != {"default_file_extension"}:
            raise ValueError("HDA environment must contain only default_file_extension.")
        extension = value["default_file_extension"]
        if not isinstance(extension, str):
            raise TypeError("Houdini's default HDA file extension must be text.")
        return cls(default_file_extension=extension)
