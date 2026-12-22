"""Decisions, made visible instead of felt.

A choice between options with criteria that matter is arithmetic, and arithmetic
is exactly what a language model should not be doing in its head. This takes the
options, the criteria and their weights, scores them, and shows the table it used
- plus the one thing that most changes the answer, so a "close call" is labelled
a close call instead of being sold as a verdict.
"""

from __future__ import annotations

import json


class DecisionError(Exception):
    pass


def _as_list(value, what: str) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError as exc:
            raise DecisionError(f"{what} must be a JSON list: {exc}") from exc
        if isinstance(parsed, list):
            return parsed
    raise DecisionError(f"{what} must be a list")


def _criteria(raw) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for item in _as_list(raw, "criteria"):
        if isinstance(item, str):
            name, _, weight = item.partition(":")
            out.append((name.strip(), float(weight or 1)))
            continue
        if not isinstance(item, dict) or not item.get("name"):
            raise DecisionError("each criterion needs a name")
        out.append((str(item["name"]), float(item.get("weight", 1) or 1)))
    if not out:
        raise DecisionError("no criteria given")
    return out


def _options(raw, criteria: list[tuple[str, float]]) -> list[dict]:
    names = [name for name, _ in criteria]
    out: list[dict] = []
    for item in _as_list(raw, "options"):
        if isinstance(item, str):
            raise DecisionError(
                "each option needs scores, so give objects like "
                '{"name": "...", "scores": {"cost": 8}}'
            )
        if not isinstance(item, dict) or not item.get("name"):
            raise DecisionError("each option needs a name")
        scores = item.get("scores") or {}
        row = {}
        for name in names:
            try:
                row[name] = float(scores.get(name, 0))
            except (TypeError, ValueError):
                raise DecisionError(f"score for {name} on {item['name']} is not a number")
        out.append({"name": str(item["name"]), "scores": row})
    if len(out) < 2:
        raise DecisionError("a decision needs at least two options")
    return out


def score(criteria: list[tuple[str, float]], options: list[dict]) -> list[dict]:
    total_weight = sum(weight for _, weight in criteria) or 1.0
    results = []
    for option in options:
        weighted = sum(option["scores"][name] * weight for name, weight in criteria)
        results.append(
            {
                "name": option["name"],
                "weighted": round(weighted, 2),
                "average": round(weighted / total_weight, 2),
                "scores": option["scores"],
            }
        )
    return sorted(results, key=lambda row: row["weighted"], reverse=True)


def sensitivity(criteria, options, winner: dict, runner_up: dict) -> str:
    """What would have to change for the answer to flip."""
    gap = round(winner["weighted"] - runner_up["weighted"], 2)
    if gap == 0:
        return "a tie: the answer is not in the numbers, it is in what you want"
    for name, weight in criteria:
        lead = winner["scores"][name] - runner_up["scores"][name]
        if lead > 0:
            continue
        needed = gap / max(weight, 0.01)
        return (
            f"the closest thing to a flip: if {winner['name']} scored "
            f"{abs(round(needed, 1))} more on '{name}' (weight {weight}), it would win "
            f"that criterion too - but the answer would still not change"
            if abs(lead) > needed
            else f"'{name}' is where {runner_up['name']} catches up: a swing of "
            f"{abs(round(needed, 1))} points there closes a gap of {gap}"
        )
    return f"the winner leads on every criterion by a weighted margin of {gap}"


def decide(question: str, criteria_raw, options_raw) -> str:
    criteria = _criteria(criteria_raw)
    options = _options(options_raw, criteria)
    results = score(criteria, options)
    winner, runner_up = results[0], results[1]
    header = " | ".join(["option"] + [f"{name} (x{weight:g})" for name, weight in criteria] + ["weighted"])
    lines = [f"question: {question.strip() or '(none given)'}", header]
    for row in results:
        cells = [row["name"]] + [f"{row['scores'][name]:g}" for name, _ in criteria] + [f"{row['weighted']:g}"]
        lines.append(" | ".join(cells))
    margin = round(winner["weighted"] - runner_up["weighted"], 2)
    lines.append("")
    lines.append(f"pick: {winner['name']} ({winner['weighted']:g} vs {runner_up['weighted']:g} for {runner_up['name']})")
    lines.append("close call" if margin < max(1.0, winner["weighted"] * 0.05) else "clear margin")
    lines.append(sensitivity(criteria, options, winner, runner_up))
    return "\n".join(lines)


def add_decision_tool(tools) -> None:
    """Register decide, which scores options against weighted criteria."""
    from .tools import Tool, _obj

    tools.add(
        Tool(
            "decide",
            "Make a choice explicit: give the options, the criteria and how much each "
            "criterion matters, and get a scored table plus the pick and how close it "
            "was. Use it instead of weighing options in your head.",
            _obj(
                {
                    "question": {"type": "string", "description": "What is being decided"},
                    "criteria": {
                        "type": "string",
                        "description": 'JSON list, e.g. [{"name": "pay", "weight": 3}]',
                    },
                    "options": {
                        "type": "string",
                        "description": 'JSON list, e.g. [{"name": "A", "scores": {"pay": 8}}]',
                    },
                },
                ["question", "criteria", "options"],
            ),
            lambda question, criteria, options: decide(question, criteria, options),
        )
    )
