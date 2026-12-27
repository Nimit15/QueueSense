"""Movement IDs identify controlled heads. Conflict rows list forbidden peers."""

from pathlib import Path
from xml.etree import ElementTree as ET

import yaml
from pydantic import Field, PositiveFloat, model_validator

from .state import Record


class Arm(Record):
    lanes: int | None = Field(default=None, ge=1, strict=True)
    width_m: PositiveFloat | None = None

    @model_validator(mode="after")
    def geometry(self):
        if (self.lanes is None) == (self.width_m is None):
            raise ValueError("Specify lanes or an undivided width")
        return self


class JunctionTopology(Record):
    junction_id: str = Field(min_length=1)
    arms: dict[str, Arm] = Field(min_length=1)
    phase_groups: dict[str, frozenset[str]] = Field(min_length=1)
    conflict_matrix: dict[str, frozenset[str]]

    @model_validator(mode="after")
    def check_groups(self):
        matrix = self.conflict_matrix
        if set().union(*self.phase_groups.values()) != matrix.keys():
            raise ValueError("Every movement needs a group and a conflict row")
        for m, foes in matrix.items():
            if m in foes or any(m not in matrix.get(other, ()) for other in foes):
                raise ValueError(
                    "Conflicts must be symmetric and between distinct heads"
                )
        for group in self.phase_groups.values():
            if not group or any(group & matrix[m] for m in group):
                raise ValueError("Empty or conflicting phase")
        return self

    @classmethod
    def load(cls, path):
        return cls.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf8")))

    @classmethod
    def preset(cls, name="4-way", junction_id="J1"):
        # Conservative single-arm service on non-orthogonal approaches.
        name = {"3-way T-junction": "3-way", "5-arm chowk": "5-arm"}.get(name, name)
        names = {
            "4-way": ("north", "south", "east", "west"),
            "3-way": ("stem", "left", "right"),
            "5-arm": tuple("ABCDE"),
        }[name]
        groups = (
            {"NS": names[:2], "EW": names[2:]}
            if name == "4-way"
            else {m: [m] for m in names}
        )
        return cls(
            junction_id=junction_id,
            arms={m: Arm(lanes=2) for m in names},
            phase_groups=groups,
            conflict_matrix={
                m: set(names) - set(g) for g in groups.values() for m in g
            },
        )

    @classmethod
    def from_sumo(cls, path, junction_id):
        """Map TLS indices through via lanes to junction request indices (LSB first).
        Unknown right-of-way data implies conflict. Split permissive greens.
        """
        root = ET.parse(path)
        edges = {e.get("id"): e for e in root.findall("edge")}
        nodes = {j.get("id"): j for j in root.findall("junction")}
        arms, links = {}, {}
        for c in root.findall("connection"):
            if c.get("tl") != junction_id:
                continue
            arm = c.attrib["from"]
            edge = edges[arm]
            arms[arm] = Arm(lanes=len(edge.findall("lane")))
            node = nodes[edge.get("to")]
            lanes = node.get("intLanes", "").split()
            via = c.get("via")
            index = lanes.index(via) if via in lanes else None
            row = node.find(f"request[@index='{index}']")
            bits = row.get("foes", "")[::-1] if row is not None else ""
            links.setdefault(c.attrib["linkIndex"], []).append((node, index, bits))

        def conflict(a, b):
            return any(
                n is k and (i is None or j is None or j >= len(bits) or bits[j] != "0")
                for n, i, bits in links[a]
                for k, j, _ in links[b]
            )

        matrix = {
            a: {b for b in links if a != b and (conflict(a, b) or conflict(b, a))}
            for a in links
        }
        groups = []
        for logic in root.findall("tlLogic"):
            if logic.get("id") != junction_id:
                continue
            for phase in logic.findall("phase"):
                green = {
                    str(i) for i, s in enumerate(phase.attrib["state"]) if s in "gG"
                } & links.keys()
                while green:
                    group = set()
                    for m in sorted(green, key=int):
                        if not matrix[m] & group:
                            group.add(m)
                    if group not in groups:
                        groups.append(group)
                    green -= group
        groups.extend({m} for m in sorted(links) if not any(m in g for g in groups))
        return cls(
            junction_id=junction_id,
            arms=arms,
            conflict_matrix=matrix,
            phase_groups={str(i): g for i, g in enumerate(groups)},
        )
