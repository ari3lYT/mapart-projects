from __future__ import annotations

import gzip
import io
import math
from collections import Counter
from dataclasses import dataclass

import nbtlib
from PIL import Image


Image.MAX_IMAGE_PIXELS = 1_048_576

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
STRUCTURE_EXTENSIONS = {".nbt", ".schem", ".litematic"}

MC_COLOURS = {
    "white": (224, 224, 224),
    "orange": (240, 118, 19),
    "magenta": (189, 68, 179),
    "light_blue": (58, 175, 217),
    "yellow": (248, 198, 39),
    "lime": (112, 185, 25),
    "pink": (237, 141, 172),
    "gray": (62, 68, 71),
    "light_gray": (142, 142, 134),
    "cyan": (21, 137, 145),
    "purple": (121, 42, 172),
    "blue": (53, 57, 157),
    "brown": (114, 71, 40),
    "green": (84, 109, 27),
    "red": (161, 39, 34),
    "black": (20, 21, 25),
}

MATERIAL_TINTS = {
    "concrete": 1.0,
    "wool": 0.9,
    "terracotta": 0.78,
    "glazed_terracotta": 0.82,
    "stained_glass": 1.08,
    "glass": 1.05,
    "planks": 0.88,
}

EXACT_BLOCK_COLOURS = {
    "minecraft:stone": (126, 126, 126),
    "minecraft:cobblestone": (117, 117, 117),
    "minecraft:sandstone": (216, 203, 155),
    "minecraft:red_sandstone": (181, 97, 29),
    "minecraft:dirt": (134, 96, 67),
    "minecraft:grass_block": (109, 153, 48),
    "minecraft:water": (44, 97, 191),
    "minecraft:lava": (207, 92, 31),
    "minecraft:ice": (125, 173, 255),
    "minecraft:packed_ice": (142, 180, 250),
    "minecraft:blue_ice": (117, 167, 255),
    "minecraft:snow_block": (240, 251, 251),
    "minecraft:quartz_block": (236, 230, 223),
    "minecraft:oak_planks": (162, 130, 79),
    "minecraft:spruce_planks": (114, 84, 48),
    "minecraft:birch_planks": (194, 176, 122),
    "minecraft:jungle_planks": (170, 119, 84),
    "minecraft:acacia_planks": (169, 91, 51),
    "minecraft:dark_oak_planks": (66, 43, 20),
    "minecraft:mangrove_planks": (117, 54, 48),
    "minecraft:slime_block": (120, 190, 93),
    "minecraft:honey_block": (235, 173, 63),
    "minecraft:target": (219, 169, 145),
    "minecraft:redstone_block": (174, 29, 29),
    "minecraft:obsidian": (35, 25, 49),
    "minecraft:bedrock": (84, 84, 84),
    "minecraft:netherrack": (111, 54, 52),
    "minecraft:end_stone": (221, 223, 165),
}

PREVIEW_BLOCKS = {
    f"minecraft:{name}_concrete": swatch for name, swatch in MC_COLOURS.items()
}


@dataclass(frozen=True)
class StructureBlock:
    x: int
    y: int
    z: int
    name: str


@dataclass(frozen=True)
class StructureSummary:
    source_format: str
    declared_size: tuple[int, int, int]
    occupied_size: tuple[int, int, int]
    palette_size: int
    non_air_blocks: int
    regions: int
    bounds_min: tuple[int, int, int]
    bounds_max: tuple[int, int, int]
    top_blocks: list[tuple[str, int]]
    block_counts: list[tuple[str, int]]
    mapartcraft_compatible: bool


@dataclass(frozen=True)
class ParsedArtifact:
    kind: str
    format_label: str
    base_name: str
    preview_image: Image.Image
    original_size: tuple[int, int]
    summary: StructureSummary | None
    source_extension: str
    model: StructureModel | None = None


@dataclass(frozen=True)
class StructureModel:
    source_format: str
    declared_size: tuple[int, int, int]
    palette_size: int
    regions: int
    blocks: list[StructureBlock]
    bounds_min: tuple[int, int, int]
    bounds_max: tuple[int, int, int]
    mapartcraft_compatible: bool


def parse_uploaded_artifact(filename: str, payload: bytes) -> ParsedArtifact:
    extension = _extension_of(filename)
    base_name = filename.rsplit(".", 1)[0] if "." in filename else filename

    if extension in IMAGE_EXTENSIONS:
        image = Image.open(io.BytesIO(payload))
        image.load()
        image = image.convert("RGBA")
        return ParsedArtifact(
            kind="image",
            format_label=f"Картинка {extension or ''}".strip(),
            base_name=base_name or "mapart",
            preview_image=image,
            original_size=image.size,
            summary=None,
            source_extension=extension or ".png",
        )

    if extension == ".schematic":
        raise ValueError("Старый формат .schematic пока не поддерживается. Используй .schem, .litematic или структурный .nbt.")

    if extension not in STRUCTURE_EXTENSIONS:
        try:
            image = Image.open(io.BytesIO(payload))
            image.load()
            image = image.convert("RGBA")
            return ParsedArtifact(
                kind="image",
                format_label="Картинка",
                base_name=base_name or "mapart",
                preview_image=image,
                original_size=image.size,
                summary=None,
                source_extension=extension or ".png",
            )
        except Exception:
            pass

    model = parse_structure_bytes(payload, extension)
    preview = render_structure_preview(model)
    summary = build_structure_summary(model)
    return ParsedArtifact(
        kind="structure",
        format_label=summary.source_format,
        base_name=base_name or "structure",
        preview_image=preview,
        original_size=preview.size,
        summary=summary,
        source_extension=extension or ".nbt",
        model=model,
    )


def parse_structure_bytes(payload: bytes, extension: str) -> StructureModel:
    root = _load_nbt_root(payload)
    extension = extension.lower()
    if extension == ".litematic" or "Regions" in root:
        return _parse_litematic(root)
    if extension == ".schem" or {"Width", "Height", "Length", "Palette", "BlockData"} <= set(root.keys()):
        return _parse_sponge_schematic(root)
    if {"size", "palette", "blocks"} <= set(root.keys()):
        return _parse_structure_nbt(root)
    raise ValueError("Неподдерживаемый формат структуры. Нужен .nbt, .schem или .litematic.")


def render_structure_preview(model: StructureModel) -> Image.Image:
    if not model.blocks:
        width = max(model.declared_size[0], 1)
        depth = max(model.declared_size[2], 1)
        return Image.new("RGBA", (width, depth), (16, 18, 22, 255))

    min_x, _, min_z = model.bounds_min
    max_x, _, max_z = model.bounds_max
    width = max_x - min_x + 1
    depth = max_z - min_z + 1
    if width*depth>1_048_576:raise ValueError("Площадь одной схемы больше 1 048 576 клеток.")
    preview = Image.new("RGBA", (width, depth), (16, 18, 22, 255))
    columns: dict[tuple[int, int], tuple[int, str]] = {}
    for block in model.blocks:
        key = (block.x, block.z)
        existing = columns.get(key)
        if existing is None or block.y >= existing[0]:
            columns[key] = (block.y, block.name)

    for (x, z), (y, name) in columns.items():
        colour = colour_for_block(name)
        shaded = _shade_colour(colour, y - model.bounds_min[1], model.bounds_max[1] - model.bounds_min[1] + 1)
        preview.putpixel((x - min_x, z - min_z), (*shaded, 255))
    return preview


def build_structure_summary(model: StructureModel) -> StructureSummary:
    if model.blocks:
        occupied = (
            model.bounds_max[0] - model.bounds_min[0] + 1,
            model.bounds_max[1] - model.bounds_min[1] + 1,
            model.bounds_max[2] - model.bounds_min[2] + 1,
        )
        counter = Counter(block.name for block in model.blocks)
        top_blocks = counter.most_common(8)
        block_counts = counter.most_common()
    else:
        occupied = (0, 0, 0)
        top_blocks = []
        block_counts = []
    return StructureSummary(
        source_format=model.source_format,
        declared_size=model.declared_size,
        occupied_size=occupied,
        palette_size=model.palette_size,
        non_air_blocks=len(model.blocks),
        regions=model.regions,
        bounds_min=model.bounds_min,
        bounds_max=model.bounds_max,
        top_blocks=top_blocks,
        block_counts=block_counts,
        mapartcraft_compatible=model.mapartcraft_compatible,
    )


def build_mapartcraft_structure(image: Image.Image, name: str = "mapartcraft-preview") -> bytes:
    rgba = image.convert("RGBA")
    width, height = rgba.size
    pixels = rgba.load()

    palette = [nbtlib.Compound({"Name": nbtlib.String("minecraft:air")})]
    palette_index = {"minecraft:air": 0}
    blocks = nbtlib.List[nbtlib.Compound]()

    for z in range(height):
        for x in range(width):
            r, g, b, a = pixels[x, z]
            if a <= 8:
                continue
            block_name = _nearest_mapartcraft_block((r, g, b))
            if block_name not in palette_index:
                palette_index[block_name] = len(palette)
                palette.append(nbtlib.Compound({"Name": nbtlib.String(block_name)}))
            blocks.append(
                nbtlib.Compound(
                    {
                        "pos": nbtlib.List[nbtlib.Int]([nbtlib.Int(x), nbtlib.Int(0), nbtlib.Int(z)]),
                        "state": nbtlib.Int(palette_index[block_name]),
                    }
                )
            )

    root = nbtlib.File(
        {
            "DataVersion": nbtlib.Int(3465),
            "author": nbtlib.String("Mapart Splitter"),
            "size": nbtlib.List[nbtlib.Int]([nbtlib.Int(width), nbtlib.Int(1), nbtlib.Int(height)]),
            "palette": nbtlib.List[nbtlib.Compound](palette),
            "blocks": blocks,
            "entities": nbtlib.List[nbtlib.Compound](),
        }
    )
    buffer = io.BytesIO()
    root.write(buffer)
    return gzip.compress(buffer.getvalue())


def colour_for_block(name: str) -> tuple[int, int, int]:
    canonical = name.split("[", 1)[0]
    if canonical in EXACT_BLOCK_COLOURS:
        return EXACT_BLOCK_COLOURS[canonical]

    short = canonical.split(":", 1)[-1]
    for colour_name, rgb in sorted(MC_COLOURS.items(), key=lambda item: -len(item[0])):
        if colour_name in short:
            for material, tint in MATERIAL_TINTS.items():
                if material in short:
                    return _apply_tint(rgb, tint)
            return rgb

    fallback_rules = {
        "glass": (180, 220, 240),
        "deepslate": (70, 73, 79),
        "stone": (126, 126, 126),
        "sand": (219, 211, 160),
        "terracotta": (148, 106, 79),
        "wood": (135, 97, 67),
        "log": (99, 81, 53),
        "leaves": (88, 140, 62),
        "grass": (109, 153, 48),
        "water": (44, 97, 191),
        "lava": (207, 92, 31),
        "rail": (179, 152, 100),
        "torch": (242, 184, 65),
        "slime": (120, 190, 93),
        "honey": (235, 173, 63),
    }
    for token, rgb in fallback_rules.items():
        if token in short:
            return rgb
    return (124, 124, 124)


def _load_nbt_root(payload: bytes):
    buffer = io.BytesIO(payload)
    if payload[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=buffer, mode="rb") as gz:
            raw=gz.read(32*1024*1024+1)
            if len(raw)>32*1024*1024:raise ValueError("Распакованная схема больше 32 МБ.")
            return nbtlib.File.parse(io.BytesIO(raw))
    return nbtlib.File.parse(buffer)


def _parse_structure_nbt(root) -> StructureModel:
    size = tuple(int(value) for value in root["size"])
    palette = [_palette_entry_name(entry) for entry in root["palette"]]
    blocks: list[StructureBlock] = []
    mins = [math.inf, math.inf, math.inf]
    maxs = [-math.inf, -math.inf, -math.inf]

    if len(root["blocks"])>1_000_000:raise ValueError("В одной схеме больше 1 000 000 блоков. Загрузите архив отдельных карт.")
    for block in root["blocks"]:
        state = int(block["state"])
        name = palette[state]
        if name == "minecraft:air":
            continue
        x, y, z = (int(value) for value in block["pos"])
        blocks.append(StructureBlock(x=x, y=y, z=z, name=name))
        mins[0] = min(mins[0], x)
        mins[1] = min(mins[1], y)
        mins[2] = min(mins[2], z)
        maxs[0] = max(maxs[0], x)
        maxs[1] = max(maxs[1], y)
        maxs[2] = max(maxs[2], z)

    bounds_min, bounds_max = _finalize_bounds(mins, maxs, size)
    return StructureModel(
        source_format="Структурный NBT",
        declared_size=size,
        palette_size=len(palette),
        regions=1,
        blocks=blocks,
        bounds_min=bounds_min,
        bounds_max=bounds_max,
        mapartcraft_compatible=True,
    )


def _parse_sponge_schematic(root) -> StructureModel:
    width = int(root["Width"])
    height = int(root["Height"])
    length = int(root["Length"])
    palette_map = {int(index): str(name) for name, index in root["Palette"].items()}
    block_data = bytes((value & 0xFF) for value in root["BlockData"])
    palette = [palette_map[index] for index in sorted(palette_map.keys())]
    blocks: list[StructureBlock] = []
    mins = [math.inf, math.inf, math.inf]
    maxs = [-math.inf, -math.inf, -math.inf]

    for idx, state in enumerate(_decode_varints(block_data)):
        name = palette_map.get(state, "minecraft:air")
        if name == "minecraft:air":
            continue
        x = idx % width
        z = (idx // width) % length
        y = idx // (width * length)
        blocks.append(StructureBlock(x=x, y=y, z=z, name=name))
        mins[0] = min(mins[0], x)
        mins[1] = min(mins[1], y)
        mins[2] = min(mins[2], z)
        maxs[0] = max(maxs[0], x)
        maxs[1] = max(maxs[1], y)
        maxs[2] = max(maxs[2], z)

    bounds_min, bounds_max = _finalize_bounds(mins, maxs, (width, height, length))
    return StructureModel(
        source_format="Sponge-схема .schem",
        declared_size=(width, height, length),
        palette_size=len(palette),
        regions=1,
        blocks=blocks,
        bounds_min=bounds_min,
        bounds_max=bounds_max,
        mapartcraft_compatible=False,
    )


def _parse_litematic(root) -> StructureModel:
    regions = root["Regions"]
    blocks: list[StructureBlock] = []
    mins = [math.inf, math.inf, math.inf]
    maxs = [-math.inf, -math.inf, -math.inf]
    declared_min = [math.inf, math.inf, math.inf]
    declared_max = [-math.inf, -math.inf, -math.inf]
    palette_size = 0

    for _, region in regions.items():
        size_x = int(region["Size"]["x"])
        size_y = int(region["Size"]["y"])
        size_z = int(region["Size"]["z"])
        pos_x = int(region["Position"]["x"])
        pos_y = int(region["Position"]["y"])
        pos_z = int(region["Position"]["z"])
        palette = [_palette_entry_name(entry) for entry in region["BlockStatePalette"]]
        palette_size = max(palette_size, len(palette))
        abs_x, abs_y, abs_z = abs(size_x), abs(size_y), abs(size_z)
        sign_x = -1 if size_x < 0 else 1
        sign_y = -1 if size_y < 0 else 1
        sign_z = -1 if size_z < 0 else 1

        region_x_values = [pos_x, pos_x + sign_x * (abs_x - 1)]
        region_y_values = [pos_y, pos_y + sign_y * (abs_y - 1)]
        region_z_values = [pos_z, pos_z + sign_z * (abs_z - 1)]
        declared_min[0] = min(declared_min[0], min(region_x_values))
        declared_min[1] = min(declared_min[1], min(region_y_values))
        declared_min[2] = min(declared_min[2], min(region_z_values))
        declared_max[0] = max(declared_max[0], max(region_x_values))
        declared_max[1] = max(declared_max[1], max(region_y_values))
        declared_max[2] = max(declared_max[2], max(region_z_values))

        volume = abs_x * abs_y * abs_z
        if volume>2_000_000:raise ValueError("Регион больше 2 000 000 блоков. Загрузите архив отдельных карт.")
        indices = _decode_litematic_blockstates(region["BlockStates"], len(palette), volume)
        for idx, palette_index in enumerate(indices):
            name = palette[palette_index]
            if name == "minecraft:air":
                continue
            x = idx % abs_x
            z = (idx // abs_x) % abs_z
            y = idx // (abs_x * abs_z)
            actual_x = pos_x + sign_x * x
            actual_y = pos_y + sign_y * y
            actual_z = pos_z + sign_z * z
            blocks.append(StructureBlock(x=actual_x, y=actual_y, z=actual_z, name=name))
            mins[0] = min(mins[0], actual_x)
            mins[1] = min(mins[1], actual_y)
            mins[2] = min(mins[2], actual_z)
            maxs[0] = max(maxs[0], actual_x)
            maxs[1] = max(maxs[1], actual_y)
            maxs[2] = max(maxs[2], actual_z)

    declared_size = (
        int(declared_max[0] - declared_min[0] + 1),
        int(declared_max[1] - declared_min[1] + 1),
        int(declared_max[2] - declared_min[2] + 1),
    )
    bounds_min, bounds_max = _finalize_bounds(mins, maxs, declared_size, origin=tuple(int(value) for value in declared_min))
    return StructureModel(
        source_format="Litematica .litematic",
        declared_size=declared_size,
        palette_size=palette_size,
        regions=len(regions),
        blocks=blocks,
        bounds_min=bounds_min,
        bounds_max=bounds_max,
        mapartcraft_compatible=False,
    )


def _decode_varints(data: bytes) -> list[int]:
    values: list[int] = []
    current = 0
    shift = 0
    for byte in data:
        current |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            values.append(current)
            current = 0
            shift = 0
        else:
            shift += 7
    return values


def _decode_litematic_blockstates(values, palette_len: int, volume: int) -> list[int]:
    bits = max(2, math.ceil(math.log2(palette_len)))
    mask = (1 << bits) - 1
    longs = [int(value) & ((1 << 64) - 1) for value in values]
    decoded: list[int] = []
    for idx in range(volume):
        bit_index = idx * bits
        long_index = bit_index // 64
        start = bit_index % 64
        value = longs[long_index] >> start
        if start + bits > 64:
            value |= longs[long_index + 1] << (64 - start)
        decoded.append(value & mask)
    return decoded


def _palette_entry_name(entry) -> str:
    name = str(entry["Name"])
    properties = entry.get("Properties")
    if properties:
        ordered = ",".join(f"{key}={properties[key]}" for key in sorted(properties.keys()))
        return f"{name}[{ordered}]"
    return name


def _finalize_bounds(mins, maxs, declared_size: tuple[int, int, int], origin: tuple[int, int, int] = (0, 0, 0)):
    if math.isinf(mins[0]):
        return origin, tuple(origin[index] + declared_size[index] - 1 for index in range(3))
    return tuple(int(value) for value in mins), tuple(int(value) for value in maxs)


def _extension_of(filename: str) -> str:
    if "." not in filename:
        return ""
    return "." + filename.rsplit(".", 1)[1].lower()


def _apply_tint(rgb: tuple[int, int, int], tint: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(channel * tint))) for channel in rgb)


def _shade_colour(rgb: tuple[int, int, int], relative_height: int, total_height: int) -> tuple[int, int, int]:
    if total_height <= 1:
        return rgb
    factor = 0.85 + 0.2 * (relative_height / max(total_height - 1, 1))
    return _apply_tint(rgb, factor)


def _nearest_mapartcraft_block(rgb: tuple[int, int, int]) -> str:
    best_name = "minecraft:white_concrete"
    best_distance = math.inf
    for block_name, block_rgb in PREVIEW_BLOCKS.items():
        distance = sum((rgb[index] - block_rgb[index]) ** 2 for index in range(3))
        if distance < best_distance:
            best_distance = distance
            best_name = block_name
    return best_name
