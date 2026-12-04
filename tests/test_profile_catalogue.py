# SPDX-License-Identifier: MIT
"""Listing profiles must not mean holding them.

Measured on the device, the ten shipped profiles cost 24 kB resident out of
roughly 180 kB, and exactly one of them is ever in use. That is more than
the whole WiFi stack needs to exist, spent on nine profiles nobody picked --
and the firmware was already close enough to the edge that a running screen
failed to build with 7 kB free.
"""

import os

import pytest

from oven.profile import Profile, ProfileRef, scan

PROFILES = os.path.join(os.path.dirname(__file__), "..", "firmware", "profiles")


def test_scan_finds_every_shipped_profile():
    refs = scan(PROFILES)
    files = [n for n in os.listdir(PROFILES) if n.endswith(".json")]
    assert len(refs) == len(files)
    assert all(isinstance(r, ProfileRef) for r in refs)


def test_a_ref_carries_what_the_picker_needs_and_no_points():
    refs = scan(PROFILES)
    for ref in refs:
        assert ref.name and isinstance(ref.name, str)
        assert ref.category
        assert not hasattr(ref, "points"), (
            "a ref holds points, which is the memory this was meant to save")


def test_exactly_one_profile_declares_itself_the_default():
    refs = scan(PROFILES)
    defaults = [r for r in refs if r.is_default]
    assert len(defaults) == 1, (
        "expected one default, found %s" % [r.name for r in defaults])
    assert defaults[0].name == "TS391SNL"


def test_loading_a_ref_gives_the_whole_profile():
    ref = [r for r in scan(PROFILES) if r.is_default][0]
    profile = ref.load()
    assert isinstance(profile, Profile)
    assert profile.name == ref.name
    assert profile.points, "the loaded profile must have its points"
    assert profile.is_default == ref.is_default


def test_a_broken_profile_is_reported_and_skipped_not_fatal(tmp_path):
    """One bad file must not take the whole picker down.

    A profile that quietly fails to appear is worse than one that refuses
    loudly, so the warning is checked too.
    """
    good = tmp_path / "good.json"
    good.write_text('{"name": "Good", "category": "reflow", '
                    '"liquidus_c": 217, "points": [[0,25],[60,150],'
                    '[120,240],[180,150]]}')
    (tmp_path / "broken.json").write_text("{not json")
    warnings = []
    refs = scan(str(tmp_path), on_warning=warnings.append)
    assert [r.name for r in refs] == ["Good"]
    assert len(warnings) == 1
    assert "broken.json" in warnings[0]


def test_a_missing_directory_is_reported_not_raised():
    warnings = []
    refs = scan("/no/such/place", on_warning=warnings.append)
    assert refs == []
    assert len(warnings) == 1


def test_scan_validates_now_rather_than_at_selection_time():
    """A profile that cannot load must be caught at boot.

    Discovering it when someone presses START, with a board in the oven, is
    the wrong time.
    """
    import json
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "bad.json"), "w") as f:
            json.dump({"name": "Backwards", "category": "reflow",
                       "liquidus_c": 217,
                       "points": [[60, 150], [0, 25]]}, f)
        warnings = []
        refs = scan(d, on_warning=warnings.append)
        assert refs == [], "an invalid profile was listed as selectable"
        assert warnings


def test_the_diagnostic_profile_is_not_offered_to_whoever_is_choosing():
    """It melts nothing and exists to exercise the firmware. In the cycle
    it is a profile someone steps past looking for their paste, and one
    they could start by mistake on a real assembly."""
    from oven.profile import for_operators
    refs = scan(PROFILES)
    assert any(r.diagnostic for r in refs), "the fixture itself is missing"
    offered = for_operators(refs)
    assert offered, "everything was filtered out"
    assert not any(r.diagnostic for r in offered)
    assert "DIAGNOSTIC fast" not in [r.name for r in offered]


def test_every_shipped_profile_is_named_for_something_you_can_pick_up():
    """One profile per paste, named the way the syringe is labelled. The
    qualifiers went because they only existed to tell two curves for one
    paste apart, and there are no longer two.

    The desiccant is the one job with two profiles, and it is two jobs:
    sixteen hours is what the manufacturer asks, six is what fits in a day
    with somebody in the shop. The name of each says which, because the
    length is the only thing that tells them apart at the oven."""
    from oven.profile import for_operators
    names = sorted(r.name for r in scan(PROFILES))
    assert names == ["Bake 125 °C", "DIAGNOSTIC fast",
                     "MIL-D-3464 I/II Desiccant, 16h",
                     "MIL-D-3464 I/II Desiccant, 6h", "NC191LTA10",
                     "STEP 250 C", "TS391LT", "TS391SNL"], names
    # the two that are not pastes are not offered at the oven either
    offered = sorted(r.name for r in for_operators(scan(PROFILES)))
    assert offered == ["Bake 125 °C", "MIL-D-3464 I/II Desiccant, 16h",
                       "MIL-D-3464 I/II Desiccant, 6h", "NC191LTA10",
                       "TS391LT", "TS391SNL"]
    for n in names:
        assert "this oven" not in n and "datasheet" not in n


def test_every_profile_fits_back_through_the_ovens_own_upload():
    """A profile too big to send is one that can only be changed over USB,
    behind two screws. Measured ceiling is 2700 bytes; the limit is 2560."""
    import glob
    import os
    from oven.webapp import MAX_PROFILE_BYTES
    for path in sorted(glob.glob(os.path.join(PROFILES, "*.json"))):
        size = os.path.getsize(path)
        assert size < MAX_PROFILE_BYTES, (
            "%s is %d bytes, over the %d the oven can take"
            % (os.path.basename(path), size, MAX_PROFILE_BYTES))


def test_the_profile_formatter_does_not_change_what_a_profile_says():
    """It is only whitespace. json.dumps(indent=2) put every number of
    every point on its own line, which was 1.8 kB of nothing on the
    60-point curve."""
    import glob
    import json
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
    import format_profile
    for path in sorted(glob.glob(os.path.join(PROFILES, "*.json"))):
        original = json.load(open(path))
        assert json.loads(format_profile.dumps(original)) == original


def test_the_step_test_is_a_profile_not_a_tool_with_a_relay():
    """It is the only thing that deliberately drives the oven past
    anything measured, so it runs through the firmware -- where the 260 C
    supervisor ceiling, the enclosure limit, ABORT and the run log all
    apply -- rather than through a harness with its own idea of safety."""
    from oven.profile import Profile, for_operators
    import os
    p = Profile.load(os.path.join(PROFILES, "step-250c.json"))
    assert p.peak[1] == 250.0
    assert p.diagnostic, "it would otherwise be offered to whoever is choosing"
    assert p.liquidus_c is None, "nothing melts in it"
    assert not p.cooling_assumes_open_door, (
        "the cooling curve IS the measurement; opening the door destroys it")
    assert "STEP 250 C" not in [r.name for r in for_operators(scan(PROFILES))]


def test_the_step_test_stays_under_the_supervisor_ceiling():
    """248.4 C simulated against a 260 C limit. If the peak is ever raised,
    this is the check that says how much room is left."""
    import os
    from oven.profile import Profile
    from oven.safety import Limits
    p = Profile.load(os.path.join(PROFILES, "step-250c.json"))
    assert p.peak[1] < Limits().max_temp_c - 5.0, (
        "peak %g C leaves under 5 C to the %g C ceiling"
        % (p.peak[1], Limits().max_temp_c))
