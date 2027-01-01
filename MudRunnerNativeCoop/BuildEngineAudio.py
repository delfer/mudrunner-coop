"""Build the spatial audio overlay with the installed trucks' stock samples."""

import argparse
from pathlib import Path
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile


PACKAGES = ("Media.zip", "_dlc_valley.zip", "_dlc_ridge.zip", "_dlc_usa.zip", "_dlc_oldtimers.zip")
CLASS_PATH = re.compile(r"classes/trucks/([a-z0-9_]{1,48})\.xml")
SOUNDS_TAG = re.compile(rb"<Sounds(?=[\s/>])[^>]*>")
SAMPLE_PATH = re.compile(r"(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+")
LAYERS = ("EngineIdle", "EngineLow", "EngineHigh")


def fragment(content):
    text = content.decode("utf-8-sig").strip()
    if text.startswith("<?xml"):
        text = text.split("?>", 1)[1]
    return ET.fromstring("<ArchiveEntry>" + text + "</ArchiveEntry>")


def sound_layers(node):
    return {entry.tag: entry.get("Sound") for entry in node if entry.tag in LAYERS}


def truck_sounds(content):
    # Several installed trucks have duplicate attributes outside their sound data.
    # Parse just the Sounds and parent elements, and preserve the original bytes.
    truck = re.search(rb"(?m)^\s*<Truck(?=[\s>])[^>]*>", content)
    if truck is None:
        return None
    parent = re.search(rb"(?m)^\s*<_parent\b[^>]*/>", content[:truck.start()])
    parent_name = ET.fromstring(parent[0]).get("File", "").lower() if parent else ""
    end = content.index(b"</Truck>", truck.end())
    tag = SOUNDS_TAG.search(content, truck.end(), end)
    if tag is None:
        return parent_name, None, None
    sound_end = tag.end() if tag[0].endswith(b"/>") else content.index(b"</Sounds>", tag.end(), end) + len(b"</Sounds>")
    return parent_name, ET.fromstring(content[tag.start():sound_end]), tag


def gather_trucks(game):
    files, samples = {}, set()
    for package in PACKAGES:
        path = game / package
        if not path.is_file():
            continue
        with zipfile.ZipFile(path) as archive:
            for entry in archive.namelist():
                match = CLASS_PATH.fullmatch(entry)
                if match and match[1] not in files:
                    content = archive.read(entry)
                    definition = truck_sounds(content)
                    if definition is not None:
                        files[match[1]] = (entry, content, *definition)
                elif entry.startswith("sounds/") and entry.lower().endswith(".wav"):
                    samples.add(entry[7:-4].lower())
    return files, samples


def engine_profiles(game, templates):
    trucks, installed_samples = gather_trucks(game)

    def profile(name, parents=()):
        if name not in trucks:
            return {}, 0
        if name in parents:
            raise ValueError(f"Cyclic truck XML inheritance for {name}.")
        _, _, parent, sounds, _ = trucks[name]
        base, rank = profile(parent, parents + (name,))
        if sounds is None:
            return base, rank + 1
        template = sounds.get("_template")
        return base | templates.get(template, {}) | sound_layers(sounds), rank + 1

    result = {}
    for name in sorted(trucks):
        layers, rank = profile(name)
        samples = tuple(layers.get(layer) for layer in LAYERS)
        if all(sample and SAMPLE_PATH.fullmatch(sample) and sample.lower() in installed_samples
               for sample in samples):
            result[name] = (rank, samples)
    return trucks, result


def installed_engine_profiles(game):
    with zipfile.ZipFile(game / "Media.zip") as media:
        templates = fragment(media.read("_templates/trucks.xml")).find("_templates/Sounds")
    _, profiles = engine_profiles(game, {node.tag: sound_layers(node) for node in templates})
    return {name: samples for name, (_, samples) in profiles.items()}


def marked_classes(game, templates):
    trucks, profiles = engine_profiles(game, templates)
    definitions = []
    overlays = {}
    for name, (rank, samples) in profiles.items():
        entry, content, _, sounds, tag = trucks[name]
        if sounds is None:
            continue
        marker = f'\n\t\t<CoopBank_{name} Sound="truck/headlight" />\n'.encode("ascii")
        opening = tag[0]
        if opening.endswith(b"/>"):
            opening = opening[:-2] + b">"
            marker += b"\t</Sounds>"
        overlays[entry] = content[:tag.start()] + opening + marker + content[tag.end():]
        sample_table = ", ".join(f'"{sample}"' for sample in samples)
        definitions.append(f'    ["{name}"] = {{rank = {rank}, samples = {{{sample_table}}}}},')
    return overlays, "local CoopEngineProfiles = {\n" + "\n".join(definitions) + "\n}\n"


def build(game, output):
    source_dir = Path(__file__).resolve().parent
    spatial = (source_dir / "SpatialEngine.lua").read_bytes()
    telemetry = (source_dir / "CoopTelemetry.lua").read_bytes()
    with zipfile.ZipFile(game / "Media.zip") as media:
        templates = fragment(media.read("_templates/trucks.xml")).find("_templates/Sounds")
        overlays, profiles = marked_classes(game, {node.tag: sound_layers(node) for node in templates})
        if not overlays:
            raise ValueError("No engine sample profiles were found in the installed assets.")
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix=output.name + ".", delete=False) as handle:
            staging = Path(handle.name)
        try:
            with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED) as archive:
                for target in ("game", "truck"):
                    path = f"scripts/{target}.lua"
                    tag = f"\nlocal mudRunnerCoopTelemetryTarget = '{target}'\n".encode("ascii")
                    content = media.read(path) + tag + profiles.encode("ascii")
                    archive.writestr(path, content + (spatial + b"\n" if target == "game" else b"") + telemetry)
                for entry, content in overlays.items():
                    archive.writestr(entry, content)
            os.replace(staging, output)
        finally:
            staging.unlink(missing_ok=True)
    print(f"Engine profile markers: {len(overlays)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    build(options.game, options.output)
