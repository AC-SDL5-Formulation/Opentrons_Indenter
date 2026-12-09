"""Indentation stress, same arithmetic as main's move_to_locations.py.

main: stress = ((F / 25520) * 1000) * 1000   with F in N
    = F / 25.52 mm^2 * 1000                  -> kPa   (1 N/mm^2 = 1 MPa = 1000 kPa)

main labelled the column stress_mPa; the value has always been kPa, so the
column is now called stress_kPa. Numbers are unchanged.
"""


def stress_kpa(force_n: float, contact_area_mm2: float) -> float:
    if contact_area_mm2 is None or contact_area_mm2 <= 0:
        return 0.0
    return round((float(force_n) / float(contact_area_mm2)) * 1000, 4)


def stress_mpa(force_n: float, contact_area_mm2: float) -> float:
    if contact_area_mm2 is None or contact_area_mm2 <= 0:
        return 0.0
    return round(float(force_n) / float(contact_area_mm2), 6)
