"""Generate straight-through paired approaches with a downstream metering signal."""

import itertools
import json
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from queuesense.core.config import load_config
from queuesense.shadow.passport import PassportAuditor


def add(root, tag, **attrs):
    return ET.SubElement(root, tag, {k: str(v) for k, v in attrs.items()})


def write(root, path):
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8")


def generate():
    cfg = load_config()
    net = Path(cfg.simulation.network)
    routes = Path(cfg.simulation.routes_dir)
    for folder in (net.parent, routes, Path("results/v2_verified")):
        folder.mkdir(parents=True, exist_ok=True)
    nodes, edges, connections, extra = map(
        ET.Element, ("nodes", "edges", "connections", "additional")
    )

    def edge(name, u, v):
        add(edges, "edge", id=name, **{"from": u}, to=v, numLanes=2, speed=13.89)

    def join(a, b):
        for i in range(2):
            add(connections, "connection", **{"from": a}, to=b, fromLane=i, toLane=i)

    paths = {}
    for i, x in enumerate((0, 200), 1):
        j = f"J{i}"
        add(nodes, "node", id=j, x=x, y=0, type="traffic_light")
        for d, y, opp in [("north", 300, "south"), ("south", -300, "north")]:
            n = f"{d}_{i}"
            add(nodes, "node", id=n, x=x, y=y)
            edge("in_" + n, n, j)
            edge("out_" + n, j, n)
            paths[n] = ["in_" + n, f"out_{opp}_{i}"]
    for n, x in [("W", -400), ("E", 300), ("End", 500)]:
        add(
            nodes,
            "node",
            id=n,
            x=x,
            y=0,
            type="traffic_light" if n == "E" else "priority",
        )
    paths["west"] = ["in_west", "art_east_1", "art_east_out", "tail"]
    paths["east"] = ["in_east", "art_west_1", "out_west"]
    for d, seq in [
        ("west", ["W", "J1", "J2", "E", "End"]),
        ("east", ["E", "J2", "J1", "W"]),
    ]:
        for name, u, v in zip(paths[d], seq, seq[1:]):
            edge(name, u, v)
    for path in paths.values():
        for a, b in itertools.pairwise(path):
            join(a, b)
    with tempfile.TemporaryDirectory() as tmp:
        args = [
            "netconvert",
            "--offset.disable-normalization",
            "--no-turnarounds",
            "--lefthand",
        ]
        for flag, root in zip(("-n", "-e", "-x"), (nodes, edges, connections)):
            file = Path(tmp) / f"{root.tag}.xml"
            write(root, file)
            args.extend([flag, str(file)])
        subprocess.run([*args, "-o", str(net)], check=True)
    root = ET.parse(net).getroot()
    meter = root.find("tlLogic[@id='E']")
    for phase in list(meter):
        meter.remove(phase)
    for duration, state in [(30, "GG"), (5, "yy"), (55, "rr")]:
        add(meter, "phase", duration=duration, state=state)
    write(root, net)
    for links in cfg.simulation.receiving_links.values():
        for link in links.values():
            for i in range(2):
                lane = f"{link}_{i}"
                add(
                    extra,
                    "laneAreaDetector",
                    id="exit_box_" + lane,
                    lane=lane,
                    pos=0,
                    length=45,
                    file="NUL",
                    period=3600,
                )
    write(extra, net.parent / "detectors.add.xml")
    for name, (west, east, ns) in {
        "light": (240, 240, 180),
        "balanced": (680, 680, 680),
        "uneven": (970, 1150, 250),
        "bottleneck": (1750, 650, 550),
        "surge": (760, 490, 350),
    }.items():
        doc = ET.Element("routes")
        for kind, length, accel, speed, gap in [
            ("two_wheeler", 2, 3.2, 14, 1),
            ("three_wheeler", 2.8, 1.9, 11, 1.3),
            ("car", 4.3, 2.6, 15, 2),
            ("bus", 11, 1.3, 12, 2),
            ("ambulance", 5, 3, 18, 1.5),
        ]:
            add(
                doc,
                "vType",
                id=kind,
                length=length,
                accel=accel,
                maxSpeed=speed,
                minGap=gap,
                decel=4.5,
            )
        add(
            doc,
            "vTypeDistribution",
            id="mix",
            vTypes="two_wheeler three_wheeler car bus",
            probabilities="0.42 0.15 0.38 0.05",
        )
        for key, path in paths.items():
            add(doc, "route", id=key, edges=" ".join(path))
        end = cfg.simulation.duration_s
        for start, stop, mult in (
            [(0, end // 3, 1), (end // 3, 2 * end // 3, 2.5), (2 * end // 3, end, 1)]
            if name == "surge"
            else [(0, end, 1)]
        ):
            for key in paths:
                rate = {"west": west, "east": east}.get(key, ns)
                add(
                    doc,
                    "flow",
                    id=f"{key}_{start}",
                    type="mix",
                    route=key,
                    begin=start,
                    end=stop,
                    probability=rate * mult / 3600,
                    departLane="best",
                    departSpeed="max",
                )
        write(doc, routes / f"{name}.rou.xml")
    auditor = PassportAuditor(cfg)
    checks = auditor.run()
    assert len(checks) == 8 and all(checks.values())
    Path("results/v2_verified/passport_sumo_v3.json").write_text(
        json.dumps(
            {
                "network": str(net.as_posix()),
                "checks": checks,
                "approaches": auditor.links,
                "missing": auditor.missing_network_links(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    generate()
