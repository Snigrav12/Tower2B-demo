"""
The fixed 164-element master sequence for one side (LHS or RHS) of one floor
of Tower 2B, exactly as supplied. Order is never changed, sorted, or
de-duplicated. Duplicate element IDs (e.g. POD-301 appearing twice near the
start) are separate physical elements at different positions -- this is
expected and correct.

DO NOT edit this list to "clean it up". If the real sequence changes,
replace the whole list and re-run seed.py against a fresh database, because
every downstream position number depends on this exact order.
"""

MASTER_SEQUENCE = [
    "POD-301", "POD-301", "POD-301M", "POD-301M", "POD-302", "POD-302",
    "POD-302M", "POD-302BM", "WP-301AG2", "WP-301BG2", "WP-301AG2",
    "WP-301BG2", "WP-302", "WP-302AM", "WP-302B", "WP-303", "WP-303",
    "WP-304D", "WP-334AX", "WP-305", "WP-305", "WP-306", "WP-307",
    "WP-307", "WP-307AM", "WP-307AM", "WP-308", "WP-308", "WP-308M",
    "WP-308M", "WP-309", "WP-309", "WP-309M", "WP-309M", "WP-310",
    "WP-310", "WP-310M", "WP-310M", "WP-311", "WP-311A", "WP-317",
    "WP-340", "WP-341G1", "WP-341AG1", "POD-301", "POD-301", "POD-301M",
    "POD-301M", "POD-302", "POD-302", "POD-302M", "POD-302M", "WP-301AG1",
    "WP-301BG1", "WP-301AG1", "WP-301BG1", "WP-302", "WP-302", "WP-302A",
    "WP-303", "WP-303", "WP-304B", "WP-304D", "WP-304D", "WP-305",
    "WP-305", "WP-306", "WP-306", "WP-307", "WP-307", "WP-307M",
    "WP-307M", "WP-308", "WP-308", "WP-308M", "WP-308M", "WP-309",
    "WP-309", "WP-309M", "WP-309M", "WP-310", "WP-310", "WP-310M",
    "WP-310M", "WP-311A", "WP-311A", "WP-331LW-G2", "WP-332LW",
    "WP-332ALW", "WP-337", "PBS-301", "PBS-301", "PBS-301M", "PBS-301M",
    "S-301", "S-301", "S-301M", "S-301M", "S-302", "S-302", "S-302M",
    "S-302M", "S-303", "S-303", "S-303M", "S-303M", "WP-301C-G1",
    "WP302A", "WP-304C", "WP-307M", "WP-309M", "WP-310A", "WP-312G-F",
    "WP-313", "WP-314", "WP-315", "WP-316", "WP-317A", "WP-319",
    "WP-320", "WP-321-F", "WP-322", "WP-323", "WP-324", "WP-325",
    "WP-326", "WP-327", "WP-327A", "WP-328LW", "WP 329LW", "WP 330",
    "WP 330A", "POD-301P", "PB-303LW", "PB-302", "PBS-301", "PBS-301",
    "PBS-301M", "PBS-301M", "S-301", "S-301", "S-301M", "S-301M",
    "S-302", "S-302", "S-302M", "S-302M", "S-303", "S-303", "S-303M",
    "S-303M", "POD-301P", "PB-301", "PB-304LW", "PBS-302", "S-301A",
    "S-302A", "S-303A", "S-304", "S-305", "L-301", "L-302", "ST-301",
    "ST-302",
]

assert len(MASTER_SEQUENCE) == 164, f"Expected 164 elements, got {len(MASTER_SEQUENCE)}"

# ---------------------------------------------------------------------
# Pour pattern: a property of an element's POSITION in the master
# sequence (index 0-163), never of its name. The same element name can
# appear in different pours at different occurrences (e.g. the two
# POD-301P's at index 132 and 151 land in different pours below) --
# that's expected and correct, not a bug.
#
# Six contiguous, non-overlapping sections tile all 164 positions:
#   idx   0- 43 (44 items):  POD-301  .. WP-341AG1   -> P1
#   idx  44- 89 (46 items):  POD-301  .. WP-337       -> P2
#   idx  90-105 (16 items):  PBS-301  .. S-303M       -> P1
#   idx 106-132 (27 items):  WP-301C-G1 .. POD-301P   -> P3
#   idx 133-150 (18 items):  PB-303LW .. S-303M       -> P2
#   idx 151-163 (13 items):  POD-301P .. ST-302       -> P3
# (The lone second POD-301P at idx 151 sits at the front of the last
# P3 block -- see README for why.)
# ---------------------------------------------------------------------
_POUR_SECTIONS = [
    (44, "P1"),
    (46, "P2"),
    (16, "P1"),
    (27, "P3"),
    (18, "P2"),
    (13, "P3"),
]
assert sum(c for c, _ in _POUR_SECTIONS) == len(MASTER_SEQUENCE)

POUR_PATTERN = []
for _count, _label in _POUR_SECTIONS:
    POUR_PATTERN.extend([_label] * _count)
assert len(POUR_PATTERN) == len(MASTER_SEQUENCE)

TOTAL_FLOORS = 23
SIDES = ["LHS", "RHS"]
DAILY_CAPACITY = 20
CASTING_BUFFER_DAYS = 5
