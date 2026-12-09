"""Generate tiny, deterministic PSDs with known layer names and visibility."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack


WIDTH, HEIGHT = 40, 32
MTIME = 946684800


@dataclass(frozen=True)
class Pixel:
    name: str
    bounds: tuple[int, int, int, int]
    color: tuple[int, int, int]
    visible: bool = True


@dataclass(frozen=True)
class Group:
    name: str
    layers: tuple
    visible: bool = True


# Back to front, matching the PSD record order. Names are original fixture text.
DOCUMENTS = {
    "1052.psd": (
        Pixel("Base Slate 台紙", (0, 0, 40, 32), (21, 40, 67)),
        Pixel("Secret Draft 非公開", (5, 5, 35, 29), (229, 24, 100), False),
        Group("Foreground 合成", (
            Pixel("Paper Grain 紙目", (2, 2, 16, 21), (190, 161, 121)),
            Pixel("Lamp Glow 照明", (10, 8, 30, 25), (250, 223, 113)),
        )),
    ),
    "1274.psd": (
        Pixel("Paper Grain 紙目", (0, 0, 40, 32), (186, 132, 85)),
        Group("Archive Notes メモ", (
            Group("旧メモ", (
                Pixel("注釈マーカー", (2, 20, 9, 29), (226, 30, 84)),
            )),
        ), False),
        Pixel("River Contour 河川", (16, 0, 23, 32), (43, 172, 191)),
    ),
    "1635.psd": (
        Pixel("砂丘🌙", (0, 0, 40, 32), (156, 97, 48)),
        Pixel("潮騒波形", (0, 19, 40, 32), (20, 117, 148)),
        Pixel("Grid Overlay 配置", (1, 3, 10, 17), (198, 211, 198)),
        Pixel("Cloud Outline 雲形", (13, 2, 35, 13), (225, 240, 244)),
    ),
}


def match(path, *names):
    return {"path": path, "names": list(names)}


QUERIES = (
    ("Lamp Glow", "en", (match("1052.psd", "Foreground 合成", "Lamp Glow 照明"),), "visible"),
    ("Paper Grain", "en", (match("1052.psd", "Foreground 合成", "Paper Grain 紙目"),
                           match("1274.psd", "Paper Grain 紙目")), "duplicate"),
    ("Cloud Outline", "en", (match("1635.psd", "Cloud Outline 雲形"),), "visible"),
    ("潮騒波形", "ja", (match("1635.psd", "潮騒波形"),), "visible"),
    ("潮騒波", "ja", (match("1635.psd", "潮騒波形"),), "substring"),
    ("潮騒", "ja", (match("1635.psd", "潮騒波形"),), "substring"),
    ("河川", "ja", (match("1274.psd", "River Contour 河川"),), "visible"),
    ("雲形", "ja", (match("1635.psd", "Cloud Outline 雲形"),), "visible"),
    ("Grid Overlay 配置", "mixed", (match("1635.psd", "Grid Overlay 配置"),), "visible"),
    ("Secret Draft", "en", (), "hidden"),
    ("注釈マーカー", "ja", (), "hidden-ancestor"),
    ("control marker", "en", (), "non-psd"),
    ("quasar", "en", (), "absent"),
)


def aligned(data, boundary):
    return data + b"\0" * (-len(data) % boundary)


def counted(data):
    return pack(">I", len(data)) + data


def tagged(key, data):
    return b"8BIM" + key + counted(data) + b"\0" * (len(data) % 2)


def layer_record(name, visible, bounds, layer_id, *, color=None, divider=None):
    # RGB and transparency are uncompressed, with a two-byte compression word.
    left, top, right, bottom = bounds
    channels = () if color is None else tuple(zip((0, 1, 2, -1), (*color, 255), strict=True))
    pixel_count = (right - left) * (bottom - top)
    header = pack(">iiiiH", top, left, bottom, right, len(channels))
    channel_headers = b"".join(pack(">hI", channel, pixel_count + 2) for channel, _ in channels)
    planes = b"".join(pack(">H", 0) + bytes([value]) * pixel_count for _, value in channels)

    legacy_name = name.encode("ascii", "replace")[:31]
    unicode_name = name.encode("utf-16-be")
    extra = (
        pack(">II", 0, 0)  # no layer mask or blending ranges
        + aligned(bytes([len(legacy_name)]) + legacy_name, 4)
        + tagged(b"luni", pack(">I", len(unicode_name) // 2) + unicode_name)
        + tagged(b"lyid", pack(">I", layer_id))
    )
    if divider is not None:
        extra += tagged(b"lsct", pack(">I", divider))
    flags = 0 if visible else 2
    record = header + channel_headers + b"8BIMnorm" + bytes((255, 0, flags, 0)) + counted(extra)
    return record, planes


def encode_document(layers):
    records, channel_data, metadata = [], [], []
    pixels = [bytearray(WIDTH * HEIGHT) for _ in range(3)]
    no_bounds = (0, 0, 0, 0)

    def add_record(name, visible, bounds, **kwargs):
        layer_id = len(records) + 1
        record, planes = layer_record(name, visible, bounds, layer_id, **kwargs)
        records.append(record)
        channel_data.append(planes)

    def add_layers(stack, *, parents=(), parent_visible=True):
        for layer in stack:
            names = (*parents, layer.name)
            visible = parent_visible and layer.visible
            if isinstance(layer, Group):
                # Section-divider records run from the bottom boundary to the folder.
                add_record("</Layer group>", True, no_bounds, divider=3)
                add_layers(layer.layers, parents=names, parent_visible=visible)
                add_record(layer.name, layer.visible, no_bounds, divider=1)
                continue
            metadata.append({"name": layer.name, "names": names, "visible": visible,
                             "locally_visible": layer.visible,
                             "kind": "pixel", "bounds": layer.bounds})
            add_record(layer.name, layer.visible, layer.bounds, color=layer.color)
            if visible:
                left, top, right, bottom = layer.bounds
                for plane, value in zip(pixels, layer.color, strict=True):
                    for row in range(top, bottom):
                        start = row * WIDTH
                        plane[start + left:start + right] = bytes([value]) * (right - left)

    add_layers(layers)
    layer_info = pack(">h", len(records)) + b"".join(records) + b"".join(channel_data)
    layer_and_mask = counted(aligned(layer_info, 2)) + pack(">I", 0)
    header = b"8BPS" + pack(">H6xHIIHH", 1, 3, HEIGHT, WIDTH, 8, 3)
    composite = pack(">H", 0) + b"".join(pixels)
    # Color mode data and the image resources section are empty for these synthetic RGB files.
    panel_order = [{"index": index, **layer} for index, layer in enumerate(reversed(metadata))]
    return header + pack(">II", 0, 0) + counted(layer_and_mask) + composite, panel_order


def save(parent, filename, data):
    path = parent / filename
    with path.open("xb") as output:
        output.write(data)
    os.utime(path, (MTIME, MTIME))
    return {"path": filename, "sha256": sha256(data).hexdigest()}


def generate(root):
    root.mkdir(mode=0o700)
    source = root / "source"
    source.mkdir()
    documents = []
    for filename, layers in DOCUMENTS.items():
        document, metadata = encode_document(layers)
        documents.append({**save(source, filename, document), "width": WIDTH,
                          "height": HEIGHT, "layers": metadata})
    non_psd = [save(source, "1832.txt", b"A control marker outside the PSD layer catalogue.\n")]
    manifest = {"schema_version": 1, "documents": documents, "non_psd": non_psd,
                "queries": [{"query": query, "language": language, "control": control,
                             "matches": matches} for query, language, matches, control in QUERIES]}
    save(root, "manifest.json", (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode())
    os.utime(source, (MTIME, MTIME))
    os.utime(root, (MTIME, MTIME))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new corpus directory")
    generate(parser.parse_args().output)


if __name__ == "__main__":
    main()
