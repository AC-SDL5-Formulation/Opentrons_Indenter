"""48-well plate labels.

Index order is unchanged from main's move_to_locations.py: index 0 is the
calibrated origin (A1), the index runs along X first (num_x = 6 wells), then
steps along Y (num_y = 8 rows).

Labels follow a standard 48-well plate (rows A-F, columns 1-8):
  letter = position along X  (index % 6 -> A..F)
  number = position along Y  (index // 6 + 1 -> 1..8)
"""

from __future__ import annotations

ROW_LETTERS = "ABCDEFGHIJKLMNOP"


def well_label(index: int, num_x: int = 6) -> str:
    index = int(index)
    return f"{ROW_LETTERS[index % num_x]}{index // num_x + 1}"


def well_index(label: str, num_x: int = 6) -> int:
    label = label.strip().upper()
    letter, number = label[0], int(label[1:])
    return (number - 1) * num_x + ROW_LETTERS.index(letter)
