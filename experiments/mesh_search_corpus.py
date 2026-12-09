"""Generate a deterministic corpus of geometry-only triangular OBJ files."""

import argparse
from hashlib import sha256
import json
from math import cos, pi, radians, sin, tau
import os
from pathlib import Path
import random


SEED = 724081
MTIME = 946684800
VARIANTS = 3


def box(rng, subdivisions):
    lengths = (1.0, rng.uniform(0.73, 0.9), rng.uniform(0.57, 0.7))
    vertices, faces, indices = [], [], {}

    def vertex(axis, side, u, v):
        point = [0, 0, 0]
        point[axis] = side
        point[(axis + 1) % 3] = u
        point[(axis + 2) % 3] = v
        key = tuple(point)
        if key not in indices:
            indices[key] = len(vertices)
            vertices.append(tuple((k / subdivisions - 0.5) * length
                                  for k, length in zip(point, lengths, strict=True)))
        return indices[key]

    for axis in range(3):
        for side in (0, subdivisions):
            for u in range(subdivisions):
                for v in range(subdivisions):
                    corners = [vertex(axis, side, i, j) for i, j in (
                        (u, v), (u + 1, v), (u + 1, v + 1), (u, v + 1),
                    )]
                    a, b, c, d = corners if side else reversed(corners)
                    faces.extend(((a, b, c), (a, c, d)))
    return vertices, faces


def revolve(profile, sectors, *, closed=False):
    vertices, faces, rings = [], [], []
    for radius, z in profile:
        offset = len(vertices)
        if radius == 0:
            vertices.append((0.0, 0.0, z))
        else:
            vertices.extend((radius * cos(tau * step / sectors),
                             radius * sin(tau * step / sectors), z)
                            for step in range(sectors))
        rings.append(tuple(range(offset, len(vertices))))
    lowers = rings if closed else rings[:-1]
    uppers = rings[1:] + rings[:1] if closed else rings[1:]
    for lower, upper in zip(lowers, uppers, strict=True):
        for j in range(sectors):
            nxt = (j + 1) % sectors
            if len(lower) == 1:
                faces.append((lower[0], upper[nxt], upper[j]))
            elif len(upper) == 1:
                faces.append((lower[j], lower[nxt], upper[0]))
            else:
                faces.extend(((lower[j], lower[nxt], upper[nxt]),
                              (lower[j], upper[nxt], upper[j])))
    return vertices, faces


def sphere(rng, detail):
    height = rng.uniform(0.94, 1.06)
    rows = detail + 5
    interior = [(sin(pi * n / rows), -height * cos(pi * n / rows)) for n in range(1, rows)]
    return revolve([(0, -height), *interior, (0, height)], 2 * rows)


def cone(rng, detail):
    height = rng.uniform(1.75, 2.1)
    ring = [(1 - k / detail, height * (k / detail - 0.5)) for k in range(detail)]
    return revolve([(0, -height / 2), *ring, (0, height / 2)], 12 + 2 * detail)


def cylinder(rng, detail):
    height = rng.uniform(1.55, 1.9)
    wall = [(1, height * (k / detail - 0.5)) for k in range(detail + 1)]
    return revolve([(0, -height / 2), *wall, (0, height / 2)], 12 + 2 * detail)


def torus(rng, detail):
    tube = rng.uniform(0.26, 0.34)
    steps = detail + 8
    profile = [(1 + tube * cos(tau * k / steps), tube * sin(tau * k / steps))
               for k in range(steps)]
    return revolve(profile, 2 * steps, closed=True)


FAMILIES = {"box": box, "sphere": sphere, "cone": cone, "cylinder": cylinder, "torus": torus}


def reposition(vertices, scale, translation, angles):
    """Apply rotations around X, Y, then Z before scaling and translating."""
    (sx, cx), (sy, cy), (sz, cz) = ((sin(radians(a)), cos(radians(a))) for a in angles)
    for x, y, z in vertices:
        y, z = cx * y - sx * z, sx * y + cx * z
        x, z = cy * x + sy * z, -sy * x + cy * z
        x, y = cz * x - sz * y, sz * x + cz * y
        yield tuple(scale * value + offset
                    for value, offset in zip((x, y, z), translation, strict=True))


def obj(vertices, faces):
    positions = (f"v {x:.8f} {y:.8f} {z:.8f}\n" for x, y, z in vertices)
    triangles = (f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in faces)
    return ("".join(positions) + "".join(triangles)).encode("ascii")


def save(directory, name, data):
    path = directory / name
    with path.open("xb") as output:
        output.write(data)
    return {"path": name, "sha256": sha256(data).hexdigest()}


def generate(root):
    root.mkdir(mode=0o700)
    source = root / "source"
    queries = root / "queries"
    source.mkdir()
    queries.mkdir()
    rng = random.Random(SEED)
    names = iter(rng.sample(range(100000, 1000000), 2 * len(FAMILIES) * VARIANTS + 1))
    manifest = {"schema_version": 1, "seed": SEED, "references": [], "queries": []}
    for family, shape in FAMILIES.items():
        for detail in range(1, VARIANTS + 1):
            vertices, faces = shape(rng, detail)
            sample = save(source, f"{next(names):06d}.obj", obj(vertices, faces))
            manifest["references"].append({**sample, "family": family})
        for detail in range(VARIANTS + 1, 2 * VARIANTS + 1):
            vertices, faces = shape(rng, detail)
            scale = round(rng.uniform(0.4, 2.7), 3)
            translation = [round(rng.uniform(-5, 5), 3) for _ in range(3)]
            angles = [rng.randint(25, 155) for _ in range(3)]
            moved = reposition(vertices, scale, translation, angles)
            sample = save(queries, f"{next(names):06d}.obj", obj(moved, faces))
            transform = {
                "scale": scale, "translation": translation, "rotation_xyz_degrees": angles,
            }
            manifest["queries"].append({**sample, "family": family, "transform": transform})
    control = save(source, f"{next(names):06d}.txt", b"Non-mesh control for geometry retrieval.\n")
    manifest["non_mesh"] = [control]
    with (root / "manifest.json").open("x", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(manifest, indent=2) + "\n")
    # The archive records source timestamps, so pin them along with the content.
    for path in sorted(root.rglob("*"), reverse=True):
        os.utime(path, (MTIME, MTIME))
    os.utime(root, (MTIME, MTIME))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new corpus directory")
    generate(parser.parse_args().output)


if __name__ == "__main__":
    main()
