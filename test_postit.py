"""Tests de la logique sans interface : etat et detection du trait de crayon."""

import json

import pytest

from postit import (
    DEFAULT_H,
    DEFAULT_W,
    MIN_W,
    load_state,
    new_task,
    normalize_state,
    pick_struck_row,
    save_state,
    sync_parent_done,
    tasks_as_text,
)
from shadow import shadow_pixels

ROWS = [(30, 40, 130, 60), (30, 64, 230, 84), None]


def test_load_missing_file_gives_defaults(tmp_path):
    state = load_state(tmp_path / "absent.json")
    assert (state["w"], state["h"]) == (DEFAULT_W, DEFAULT_H)
    assert state["x"] is None and state["topmost"] is True
    assert state["tasks"] == [
        {"text": "", "done": False, "stroke": None, "subtasks": []}
    ]


def test_load_corrupt_file_gives_defaults(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{pas du json", encoding="utf-8")
    assert load_state(path)["tasks"] == [
        {"text": "", "done": False, "stroke": None, "subtasks": []}
    ]


def test_save_then_load_round_trip_with_accents(tmp_path):
    path = tmp_path / "sub" / "state.json"
    state = {
        "x": -1200,
        "y": 30,
        "w": 320,
        "h": 400,
        "topmost": False,
        "desktop": False,
        "tasks": [
            {
                "text": "tâche écrite",
                "done": True,
                "stroke": [[0, 9], [80, 11]],
                "subtasks": [],
            },
            {"text": "autre", "done": False, "stroke": None, "subtasks": []},
        ],
    }
    save_state(path, state)
    assert load_state(path) == state
    assert not path.with_suffix(".tmp").exists()
    assert "tâche" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "raw", [None, [], "x", 3, {"tasks": "oops"}, {"tasks": [1, None]}]
)
def test_normalize_survives_garbage(raw):
    state = normalize_state(raw)
    assert len(state["tasks"]) == 1 and state["tasks"][0]["text"] == ""


def test_normalize_clamps_size_and_cleans_tasks():
    state = normalize_state(
        {
            "w": 5,
            "h": "big",
            "x": 1.7,
            "y": True,
            "tasks": [{"text": "a\nb", "done": 1, "stroke": [[1, 2], "bad"]}],
        }
    )
    assert state["w"] == MIN_W and state["h"] == DEFAULT_H
    assert state["x"] == 1 and state["y"] is None
    assert state["tasks"] == [
        {"text": "a b", "done": True, "stroke": None, "subtasks": []}
    ]
    json.dumps(state)


def test_stroke_across_line_strikes_it():
    assert pick_struck_row([(28, 50), (70, 52), (128, 49)], ROWS) == 0
    assert pick_struck_row([(40, 74), (120, 76), (220, 72)], ROWS) == 1


def test_short_stroke_does_not_strike():
    assert pick_struck_row([(30, 74), (60, 75)], ROWS) is None


def test_stroke_outside_any_line_does_not_strike():
    assert pick_struck_row([(30, 200), (200, 202)], ROWS) is None
    assert pick_struck_row([(30, 100), (200, 100)], [None, None]) is None


def test_vertical_stroke_and_single_point_do_not_strike():
    assert pick_struck_row([(80, 10), (80, 50), (80, 120), (80, 200)], ROWS) is None
    assert pick_struck_row([(80, 50)], ROWS) is None


def test_wavy_stroke_mostly_on_one_line_strikes_it():
    points = [(30, 48), (60, 55), (90, 47), (110, 62), (128, 52)]
    assert pick_struck_row(points, ROWS) == 0


def test_shadow_pixels_shape_and_fade():
    w, h, r = 60, 40, 6
    px = shadow_pixels(w, h, r, 0.5)
    alpha = px[3::4]
    assert len(px) == w * h * 4 and not any(px[0::4]) and not any(px[1::4])
    assert alpha[(h // 2) * w + w // 2] == 128
    assert alpha[0] < 3 and alpha[w - 1] == alpha[0] == alpha[(h - 1) * w]
    middle_row = alpha[(h // 2) * w : (h // 2 + 1) * w]
    assert list(middle_row[: w // 2]) == sorted(middle_row[: w // 2])
    assert middle_row == middle_row[::-1]


@pytest.mark.parametrize("args", [(0, 5, 2, 0.5), (5, 5, 0, 0.5), (5, 5, 2, 1.5)])
def test_shadow_pixels_rejects_bad_input(args):
    with pytest.raises(ValueError):
        shadow_pixels(*args)


def _parent(*done_flags, parent_done=False):
    task = new_task("parent")
    task["done"] = parent_done
    task["subtasks"] = [
        dict(new_task(f"sub {i}"), done=d) for i, d in enumerate(done_flags)
    ]
    return task


def test_parent_done_when_all_subtasks_done():
    task = _parent(True, True)
    assert sync_parent_done(task) is True and task["done"] is True
    assert sync_parent_done(task) is False


def test_parent_not_done_while_a_subtask_remains():
    task = _parent(True, False)
    assert sync_parent_done(task) is False and task["done"] is False


def test_parent_unchecked_and_unstruck_when_a_subtask_reopens():
    task = _parent(True, False, parent_done=True)
    task["stroke"] = [[0, 1], [9, 1]]
    assert sync_parent_done(task) is True
    assert task["done"] is False and task["stroke"] is None


def test_parent_untouched_without_real_subtasks():
    for subs in ([], [new_task("")]):
        task = new_task("seule")
        task["done"], task["subtasks"] = True, subs
        assert sync_parent_done(task) is False and task["done"] is True


def test_subtasks_survive_save_and_load(tmp_path):
    path = tmp_path / "state.json"
    task = _parent(True, False)
    state = {
        "x": 1,
        "y": 2,
        "w": 300,
        "h": 300,
        "topmost": True,
        "desktop": False,
        "tasks": [task],
    }
    save_state(path, state)
    assert load_state(path) == state


def test_normalize_cleans_subtasks():
    raw = {
        "tasks": [
            {
                "text": "p",
                "subtasks": [
                    {"text": "ok", "done": 1, "subtasks": [{"text": "trop profond"}]},
                    {"text": "  "},
                    "bad",
                    3,
                ],
            },
            {"text": "q", "subtasks": "oops"},
        ]
    }
    tasks = normalize_state(raw)["tasks"]
    assert tasks[0]["subtasks"] == [
        {"text": "ok", "done": True, "stroke": None, "subtasks": []}
    ]
    assert tasks[1]["subtasks"] == []


def test_tasks_as_text_marks_done_and_indents_subtasks():
    parent = _parent(True, False, parent_done=False)
    parent["subtasks"].append(new_task(""))
    tasks = [dict(new_task("fait"), done=True), new_task(""), parent]
    assert tasks_as_text(tasks) == (
        "[x] fait\n[ ] parent\n    [x] sub 0\n    [ ] sub 1"
    )
    assert tasks_as_text([new_task("")]) == ""


def test_desktop_pin_is_kept_and_excludes_topmost():
    assert normalize_state({})["desktop"] is False
    state = normalize_state({"topmost": True, "desktop": True})
    assert state["desktop"] is True and state["topmost"] is False
    state = normalize_state({"topmost": False})
    assert state["desktop"] is False and state["topmost"] is False
