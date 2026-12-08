from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from typing import Any


EFFORT_VERSION = 1
CARPET_STACK_SIZE = 64
SHULKER_SLOTS = 27
REWARD_MIN = 8
REWARD_MAX = 128


def _round_to_five(value: float) -> int:
    return max(5, int(math.floor(value / 5 + 0.5)) * 5)


def _reward_for_complexity(complexity: float) -> int:
    normalized = min(1.0, max(0.0, complexity) / 0.90)
    raw_reward = REWARD_MIN + (REWARD_MAX - REWARD_MIN) * normalized**1.35
    rounded = int(math.floor(raw_reward / 8 + 0.5)) * 8
    return max(REWARD_MIN, min(REWARD_MAX, rounded))


def _level(complexity_score: int) -> tuple[str, str]:
    if complexity_score <= 12:
        return "Очень легко", "very-easy"
    if complexity_score <= 32:
        return "Легко", "easy"
    if complexity_score <= 55:
        return "Средне", "medium"
    if complexity_score <= 76:
        return "Сложно", "hard"
    return "Очень сложно", "very-hard"


def _material_logistics(counts: Counter[str]) -> dict[str, int]:
    total = sum(counts.values())
    stack_slots = sum(math.ceil(count / CARPET_STACK_SIZE) for count in counts.values())
    full_stacks, loose_carpets = divmod(total, CARPET_STACK_SIZE)
    full_shulkers, remainder_stacks = divmod(stack_slots, SHULKER_SLOTS)
    significant_colors = sum(count / total >= 0.01 for count in counts.values()) if total else 0
    carried_stack_capacity = max(12, 32 - significant_colors)
    warehouse_runs = math.ceil(stack_slots / carried_stack_capacity) if stack_slots else 0
    return {
        "totalCarpets": total,
        "fullStacks": full_stacks,
        "looseCarpets": loose_carpets,
        "stackSlots": stack_slots,
        "fullShulkers": full_shulkers,
        "remainderStacks": remainder_stacks,
        "shulkerCount": math.ceil(stack_slots / SHULKER_SLOTS) if stack_slots else 0,
        "warehouseRuns": warehouse_runs,
    }


def _estimated_minutes(total: int, complexity: float, warehouse_runs: int) -> dict[str, int]:
    if total <= 0:
        return {"betterEasyPlace": 0, "easyPlace": 0, "manual": 0}
    return {
        "betterEasyPlace": _round_to_five(
            total / 1400 * (1 + 1.7 * complexity) + warehouse_runs * 0.55
        ),
        "easyPlace": _round_to_five(
            total / 600 * (1 + 1.6 * complexity) + warehouse_runs * 0.8
        ),
        "manual": _round_to_five(
            total / 160 * (1 + complexity) + warehouse_runs * 1.2
        ),
    }


def analyze_carpet_layout(blocks: Iterable[Any]) -> dict[str, Any]:
    columns: dict[tuple[int, int], tuple[int, str]] = {}
    for block in blocks:
        name = str(getattr(block, "name", ""))
        if not name.startswith("minecraft:") or not name.endswith("_carpet"):
            continue
        position = (int(getattr(block, "x")), int(getattr(block, "z")))
        y = int(getattr(block, "y"))
        existing = columns.get(position)
        if existing is None or y >= existing[0]:
            columns[position] = (y, name)
    grid = {position: value[1] for position, value in columns.items()}
    counts = Counter(grid.values())
    if not counts:
        return empty_effort()

    total = sum(counts.values())
    proportions = [count / total for count in counts.values()]
    entropy = (
        -sum(proportion * math.log(proportion) for proportion in proportions)
        / math.log(16)
        if len(proportions) > 1
        else 0.0
    )

    edge_count = 0
    changed_edges = 0
    for (x, z), color in grid.items():
        for neighbour in ((x + 1, z), (x, z + 1)):
            neighbour_color = grid.get(neighbour)
            if neighbour_color is None:
                continue
            edge_count += 1
            changed_edges += neighbour_color != color
    transition_rate = changed_edges / edge_count if edge_count else 0.0

    visited: set[tuple[int, int]] = set()
    component_sizes: list[int] = []
    for position, color in grid.items():
        if position in visited:
            continue
        queue = [position]
        visited.add(position)
        size = 0
        while queue:
            x, z = queue.pop()
            size += 1
            for neighbour in ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1)):
                if neighbour not in visited and grid.get(neighbour) == color:
                    visited.add(neighbour)
                    queue.append(neighbour)
        component_sizes.append(size)
    component_count = len(component_sizes)
    fragmentation = component_count / total
    largest_region_percent = max(component_sizes) / total * 100

    min_x = min(position[0] for position in grid)
    max_x = max(position[0] for position in grid)
    min_z = min(position[1] for position in grid)
    max_z = max(position[1] for position in grid)
    local_varieties: list[int] = []
    for start_z in range(min_z, max_z + 1, 8):
        for start_x in range(min_x, max_x + 1, 8):
            colors = {
                grid.get((x, z))
                for x in range(start_x, start_x + 8)
                for z in range(start_z, start_z + 8)
            }
            colors.discard(None)
            if colors:
                local_varieties.append(len(colors))
    local_color_variety = (
        sum(local_varieties) / len(local_varieties)
        if local_varieties
        else 0.0
    )

    horizontal_runs = 0
    for z in range(min_z, max_z + 1):
        previous = None
        for x in range(min_x, max_x + 1):
            color = grid.get((x, z))
            if color is not None and color != previous:
                horizontal_runs += 1
            previous = color
    vertical_runs = 0
    for x in range(min_x, max_x + 1):
        previous = None
        for z in range(min_z, max_z + 1):
            color = grid.get((x, z))
            if color is not None and color != previous:
                vertical_runs += 1
            previous = color
    run_count = max(1, round((horizontal_runs + vertical_runs) / 2))
    average_run_length = total / run_count

    logistics = _material_logistics(counts)
    entropy_factor = min(1.0, entropy / 0.75)
    transition_factor = min(1.0, transition_rate / 0.85)
    fragmentation_factor = min(1.0, fragmentation / 0.75)
    local_variety_factor = min(1.0, max(0.0, local_color_variety - 1) / 4.5)
    warehouse_factor = min(1.0, max(0, logistics["warehouseRuns"] - 9) / 5)
    complexity = (
        entropy_factor * 0.22
        + transition_factor * 0.30
        + fragmentation_factor * 0.25
        + local_variety_factor * 0.15
        + warehouse_factor * 0.08
    )
    complexity = min(1.0, max(0.0, complexity))
    complexity_score = round(complexity * 100)
    label, level = _level(complexity_score)
    significant_colors = sum(proportion >= 0.05 for proportion in proportions)

    return {
        "version": EFFORT_VERSION,
        "complexityScore": complexity_score,
        "convenienceScore": 100 - complexity_score,
        "label": label,
        "level": level,
        "rewardAmount": _reward_for_complexity(complexity),
        "colorCount": len(counts),
        "significantColors": significant_colors,
        "dominantPercent": round(max(proportions) * 100, 1),
        "entropyPercent": round(entropy * 100, 1),
        "transitionPercent": round(transition_rate * 100, 1),
        "componentCount": component_count,
        "largestRegionPercent": round(largest_region_percent, 1),
        "localColorVariety": round(local_color_variety, 1),
        "averageRunLength": round(average_run_length, 1),
        "materials": logistics,
        "estimatedMinutes": _estimated_minutes(
            total,
            complexity,
            logistics["warehouseRuns"],
        ),
    }


def estimate_from_counts(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(
        {
            str(item.get("id")): int(item.get("count") or 0)
            for item in items
            if int(item.get("count") or 0) > 0
        }
    )
    if not counts:
        return empty_effort()
    total = sum(counts.values())
    proportions = [count / total for count in counts.values()]
    entropy = (
        -sum(proportion * math.log(proportion) for proportion in proportions)
        / math.log(16)
        if len(proportions) > 1
        else 0.0
    )
    complexity = min(1.0, entropy / 0.75 * 0.52)
    complexity_score = round(complexity * 100)
    label, level = _level(complexity_score)
    logistics = _material_logistics(counts)
    return {
        "version": EFFORT_VERSION,
        "complexityScore": complexity_score,
        "convenienceScore": 100 - complexity_score,
        "label": label,
        "level": level,
        "rewardAmount": _reward_for_complexity(complexity),
        "colorCount": len(counts),
        "significantColors": sum(proportion >= 0.05 for proportion in proportions),
        "dominantPercent": round(max(proportions) * 100, 1),
        "entropyPercent": round(entropy * 100, 1),
        "transitionPercent": None,
        "componentCount": None,
        "largestRegionPercent": None,
        "localColorVariety": None,
        "averageRunLength": None,
        "materials": logistics,
        "estimatedMinutes": _estimated_minutes(
            total,
            complexity,
            logistics["warehouseRuns"],
        ),
    }


def empty_effort() -> dict[str, Any]:
    return {
        "version": EFFORT_VERSION,
        "complexityScore": None,
        "convenienceScore": None,
        "label": "Нет данных",
        "level": "unknown",
        "rewardAmount": 32,
        "colorCount": 0,
        "significantColors": 0,
        "dominantPercent": None,
        "entropyPercent": None,
        "transitionPercent": None,
        "componentCount": None,
        "largestRegionPercent": None,
        "localColorVariety": None,
        "averageRunLength": None,
        "materials": _material_logistics(Counter()),
        "estimatedMinutes": {"betterEasyPlace": 0, "easyPlace": 0, "manual": 0},
    }
