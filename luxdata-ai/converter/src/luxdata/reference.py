"""Compare the door-to-room connections of a dataset with a reference somebody made.

The reference lists, for some doors, the rooms each one joins. Only those doors are
compared, so a reference of one storey can be held against a dataset of the building.
A pair is (door, room): precision is the share of the dataset's pairs the reference has,
recall the share of the reference's pairs the dataset has.
"""
from __future__ import annotations


def compare(dataset: dict, reference: dict) -> dict:
    names = {space["space_id"]: space["name"] for space in dataset["spaces"]}
    expected = {(door, room) for door, rooms in reference["doors"].items() for room in rooms}
    doors = set(reference["doors"])
    found = {
        (record["source"], names.get(record["target"], record["target"]))
        for record in dataset["relations"]
        if record["type"] == "connects" and record["source"] in doors
    }
    correct = expected & found
    precision = len(correct) / len(found) if found else 0.0
    recall = len(correct) / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "doors": len(doors),
        "pairs_in_reference": len(expected),
        "pairs_in_dataset": len(found),
        "correct": len(correct),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "missing": sorted(f"{door} -> {room}" for door, room in expected - found),
        "unexpected": sorted(f"{door} -> {room}" for door, room in found - expected),
    }
