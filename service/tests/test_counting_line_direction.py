#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smoke test for horizontal and vertical counting lines."""

from pathlib import Path
import sys

project_root = Path(__file__).resolve().parents[2]
code_dir = project_root / "deliverable_pack" / "Linux" / "code"
detection_modules_dir = code_dir / "detection_modules"
for path in (project_root, code_dir, detection_modules_dir):
    path_text = str(path)
    if path_text not in sys.path:
        sys.path.insert(0, path_text)

from service.engine.detection_engine import DetectionEngine


def run_crossing(line_a, line_b, centers):
    engine = DetectionEngine(config={})
    engine.ref_line_points = {"point_a": line_a, "point_b": line_b}
    engine.positive_direction = 0
    engine.pig_cross_state = {}
    engine.pos_count = 0
    engine.back_count = 0
    for cx, cy in centers:
        engine._update_counting_state([(1, [cx - 5, cy - 5, 10, 10], 0.9, 0)])
    return engine.pos_count, engine.back_count, engine.positive_direction


def main():
    horizontal = run_crossing((0, 100), (200, 100), [(50, 80), (50, 95), (50, 100), (50, 105), (50, 120)])
    vertical = run_crossing((100, 0), (100, 200), [(80, 50), (95, 50), (100, 50), (105, 50), (120, 50)])
    reverse_vertical = run_crossing((100, 0), (100, 200), [(120, 50), (105, 50), (100, 50), (95, 50), (80, 50)])

    assert horizontal[0] == 1 and horizontal[1] == 0, horizontal
    assert vertical[0] == 1 and vertical[1] == 0, vertical
    assert reverse_vertical[0] == 1 and reverse_vertical[1] == 0, reverse_vertical
    print("counting line direction smoke test passed")


if __name__ == "__main__":
    main()
