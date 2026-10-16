"""Who the generated compliance documents are about.

A leaf module on purpose. ``mesh_silos.compliance.generators`` needs these, and
so does :mod:`mesh_silos.outputs.artefact_set`; if the generators imported them
from ``mesh_silos.outputs`` they would pull in that package's ``__init__``,
which drags in pyarrow for a two-string constant. So the shared definition sits
here, imports nothing, and both sides read it.

## The placeholders are the point

A DPA names a Controller. When the operator has not supplied one, the two
possible outputs are a plausible-looking company name or a marker. The first is
a forged document: it asserts a processing relationship between parties that
nobody named, in the document whose entire function is to record who they are.
So the default is a marker, and since v0.8.66 there is a flag (``--controller``)
to replace it.

The DPIA and the ENS readiness report name the *project*. That field shipped as
the literal ``"default"``, which is the same defect wearing a friendlier face —
a reader cannot tell "a project called default" from "no project name was
supplied", and the second is what happened. It is now the same kind of marker.

Both are deliberate, both are covered by a flag, and both are asserted to
disappear when the flag is given: see
``tests/unit/test_artefact_set.py::TestPlaceholdersAreClearable``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "CONTROLLER_PLACEHOLDER",
    "PROJECT_PLACEHOLDER",
    "DocumentIdentity",
    "named_project",
    "project_name",
]

#: Rendered by the DPA when no Controller was supplied.
CONTROLLER_PLACEHOLDER = "__TODO__: controller name"

#: Rendered by the DPIA and the ENS readiness report when no project name was
#: supplied. This used to be the literal string ``"default"``.
PROJECT_PLACEHOLDER = "__TODO__: project name"


@dataclass(frozen=True)
class DocumentIdentity:
    """Who the generated compliance documents are about.

    ``None`` for any field means "not supplied", which renders the matching
    placeholder rather than guessing. ``--controller`` / ``--processor`` /
    ``--project-name`` on `weave`, `export` or `verify` fill them in.
    """

    project_name: str | None = None
    controller: str | None = None
    processor: str | None = None
    knowledge_framework: dict | None = None

    def generator_kwargs(self) -> dict[str, Any]:
        """Only the keys the caller actually supplied.

        Unset fields are omitted, so ``write_compliance_bundle``'s own defaults
        stay in charge of them: one place decides each fallback, not two.
        """
        out: dict[str, Any] = {}
        if self.controller:
            out["controller"] = self.controller
        if self.processor:
            out["processor"] = self.processor
        if self.knowledge_framework is not None:
            out["knowledge_framework"] = self.knowledge_framework
        return out


@dataclass(frozen=True)
class _NamedProject:
    """The stand-in the generators duck-type as ``project``.

    The generators read exactly one attribute off it — ``project.name``, for the
    ``**Project**`` line — so this carries the name and nothing else. Passing
    the real `EvidenceGraph` also worked, and silently produced
    ``Project: default`` on every document, because the graph has no ``name``.
    """

    name: str


def project_name(project: Any) -> str:
    """The name to print for ``project``, falling back to the marker.

    The single place the fallback is decided. Both call sites used to spell out
    ``getattr(project, "name", "default")`` separately, which is how the value
    drifted into looking like a real name.
    """
    return str(getattr(project, "name", "") or PROJECT_PLACEHOLDER)


def named_project(identity: DocumentIdentity) -> _NamedProject:
    """Adapt a :class:`DocumentIdentity` to what the generators expect."""
    return _NamedProject(name=identity.project_name or PROJECT_PLACEHOLDER)
