"""Build bounded surface descriptors from privately staged OBJ files in Blender."""

import json
from pathlib import Path
import sys

import bpy
import numpy as np


MAX_VERTICES = 50_000
MAX_TRIANGLES = 50_000
SAMPLE_COUNT = 4096
SAMPLE_SEED = 124719
QUANTILES = np.arange(1, 20) / 20


def clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)


def import_geometry(path):
    result = bpy.ops.wm.obj_import(
        filepath=str(path),
        forward_axis="Y",
        up_axis="Z",
        use_split_objects=False,
        use_split_groups=False,
        validate_meshes=True,
    )
    objects = list(bpy.context.scene.objects)
    if result != {"FINISHED"} or len(objects) != 1 or objects[0].type != "MESH":
        raise ValueError("expected one triangle mesh")
    obj = objects[0]
    mesh = obj.data
    vertices, triangles = len(mesh.vertices), len(mesh.polygons)
    if not 3 <= vertices <= MAX_VERTICES or not 1 <= triangles <= MAX_TRIANGLES:
        raise ValueError("mesh element count")
    if len(mesh.loops) != 3 * triangles:
        raise ValueError("triangle mesh is required")

    counts = np.empty(triangles, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", counts)
    if not np.all(counts == 3):
        raise ValueError("triangle mesh is required")
    starts = np.empty(triangles, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    if not np.array_equal(starts, np.arange(0, 3 * triangles, 3)):
        raise ValueError("unexpected mesh face layout")

    positions = np.empty((vertices, 3), dtype=np.float32)
    corners = np.empty((triangles, 3), dtype=np.int32)
    mesh.vertices.foreach_get("co", positions.ravel())
    mesh.loops.foreach_get("vertex_index", corners.ravel())
    if corners.min() < 0 or corners.max() >= vertices:
        raise ValueError("invalid mesh vertex index")
    transform = np.array(obj.matrix_world, dtype=np.float64)
    coordinates = positions @ transform[:3, :3].T + transform[:3, 3]
    if not np.isfinite(coordinates).all():
        raise ValueError("nonfinite mesh coordinates")
    return coordinates, corners


def surface_descriptor(vertices, triangles):
    lower = vertices.min(axis=0)
    span = max(vertices.max(axis=0) - lower)
    if not np.isfinite(span) or span <= 0:
        raise ValueError("empty mesh extent")
    faces = ((vertices - lower) / span)[triangles]
    edge_a = faces[:, 1] - faces[:, 0]
    edge_b = faces[:, 2] - faces[:, 0]
    area = np.linalg.norm(np.cross(edge_a, edge_b), axis=1)
    cumulative = np.cumsum(area)
    total_area = cumulative[-1]
    if not np.isfinite(total_area) or total_area <= 0:
        raise ValueError("mesh has no surface area")

    rng = np.random.default_rng(SAMPLE_SEED)
    levels = np.minimum(rng.random(SAMPLE_COUNT) * total_area, np.nextafter(total_area, 0))
    indices = np.searchsorted(cumulative, levels, side="right")
    u, v = rng.random((2, SAMPLE_COUNT, 1))
    root_u = np.sqrt(u)
    points = faces[indices, 0] + root_u * ((1 - v) * edge_a[indices] + v * edge_b[indices])
    points -= points.mean(axis=0)
    squared_radius = np.sum(points * points, axis=1)
    rms = np.sqrt(squared_radius.mean())
    if not np.isfinite(rms) or rms <= 0:
        raise ValueError("mesh surface samples have no extent")
    points /= rms

    radii = np.sqrt(squared_radius) / rms
    first, second = np.split(points, 2)
    pair_distances = np.linalg.norm(first - second, axis=1)
    eigenvalues = np.linalg.eigvalsh(points.T @ points / SAMPLE_COUNT)
    eigenvalues = np.maximum(eigenvalues, 0)
    return np.concatenate((
        np.quantile(radii, QUANTILES),
        np.quantile(pair_distances, QUANTILES),
        eigenvalues / eigenvalues.sum(),
    )).tolist()


def describe(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a staged regular OBJ file")
    try:
        vertices, triangles = import_geometry(path)
        return {
            "vertices": len(vertices),
            "triangles": len(triangles),
            "descriptor": surface_descriptor(vertices, triangles),
        }
    except (ValueError, RuntimeError, np.linalg.LinAlgError):
        return None
    finally:
        clear_scene()


def main():
    staging, output = map(Path, sys.argv[sys.argv.index("--") + 1:])
    clear_scene()
    models = {path.name: describe(path) for path in sorted(staging.glob("*.obj"))}
    with output.open("x", encoding="utf-8") as stream:
        json.dump({
            "schema_version": 1,
            "backend": "blender",
            "backend_version": bpy.app.version_string,
            "models": models,
        }, stream, allow_nan=False)


if __name__ == "__main__":
    main()
