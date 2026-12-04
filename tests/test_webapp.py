# SPDX-License-Identifier: MIT
"""What the oven will serve, and what it must refuse.

The oven is the only machine present in normal operation, so this page is
how a run log gets off it. It is also reachable by anything on the shop
network, which is why what it cannot do matters as much as what it can.
"""

import pytest

from oven.webapp import (MAX_PROFILE_BYTES, human_size, index_page,
                         profiles_page, route,
                         run_id, safe_log_name, when)


RUN = ("0003-SAC305-this-oven.csv", 35730,
       "2026-09-03T01-19-09Z", "SAC305 (this oven)")


def test_a_run_is_listed_by_when_it_happened_and_what_it_ran():
    """The four things someone came to the page for. The filename is not
    one of them -- it is an implementation detail of the log store."""
    page = index_page([RUN])
    assert "0003" in page
    assert "2026-09-02" in page      # UTC 01:19 is the previous evening here
    assert "18:19:09" in page
    assert "SAC305 (this oven)" in page
    assert "34.9 kB" in page
    assert "/logs/0003-SAC305-this-oven.csv'" in page


def test_the_page_does_not_report_a_state_that_is_always_the_same():
    """The web service only ever serves while the oven is idle, so saying
    so told nobody anything; and the selected profile cannot be changed or
    started from here. Both were on the page and both were removed."""
    page = index_page([RUN])
    assert "idle" not in page.lower()
    # the marker, not the word: the upload copy says a profile sent over
    # the network never becomes the selected one, which is worth saying
    assert "&mdash; selected" not in page
    assert "— selected" not in page


def test_the_page_is_named_for_the_machine_it_is():
    page = index_page([])
    assert "<title>Taeron Reflow Oven</title>" in page
    assert "BespokeToast" not in page


def test_a_run_written_before_the_clock_was_set_is_still_listed():
    """Not a hypothetical. The clock comes off the network, so the first
    run after a power cut has "monotonic+40" where its date should be, and
    it must not vanish from the page for it."""
    page = index_page([("0007-NC191-datasheet.csv", 812,
                        "monotonic+40", "NC191LTA10 (datasheet)")])
    assert "/logs/0007-NC191-datasheet.csv" in page
    assert ">0007<" in page
    assert ">?<" in page
    assert "NC191LTA10 (datasheet)" in page
    assert "812 B" in page
    assert "monotonic" not in page


def test_a_run_with_no_header_at_all_still_offers_its_file():
    page = index_page([("0009-mystery.csv", 30, None, None)])
    assert "/logs/0009-mystery.csv" in page
    assert ">0009<" in page


def test_an_unset_clock_is_said_plainly_because_it_makes_dates_lies():
    page = index_page([RUN], warning="This oven's clock is not set")
    assert "clock is not set" in page
    assert "clock is not set" not in index_page([RUN])


def test_sizes_are_readable_at_a_glance():
    assert human_size(35730) == "34.9 kB"
    assert human_size(812) == "812 B"
    assert human_size(None) == "?"


def test_an_oven_with_no_runs_says_so_rather_than_showing_nothing():
    assert "no runs recorded yet" in index_page([])


# The page used to carry a footer saying it could not start a run. It was
# removed: it stated a fact about the firmware to somebody who had not asked,
# on a page whose whole content is runs that already happened. The guarantee
# is not the sentence, and never was --
# test_there_is_no_route_that_starts_a_run is what enforces it.


def test_a_hostile_profile_name_cannot_inject_markup():
    page = profiles_page(["<script>alert(1)</script>"])
    assert "<script>alert" not in page
    assert "&lt;script&gt;" in page


def test_a_hostile_run_name_cannot_inject_markup():
    page = index_page([("<img src=x onerror=y>", 1, None, None)])
    assert "<img" not in page
    assert "&lt;img" in page


def test_a_hostile_profile_name_inside_a_run_cannot_inject_markup():
    """The profile column comes out of the log file's own header, which is
    a file this page will happily read from a volume anyone can write."""
    page = index_page([("0001-a.csv", 1, "2026-01-01T00-00-00Z",
                        "<img src=x onerror=y>")])
    assert "<img" not in page
    assert "&lt;img" in page


@pytest.mark.parametrize("path,kind", [
    ("/", "index"),
    ("/index.html", "index"),
    ("/logs", "runs"),
    ("/runs", "runs"),
    ("/profiles", "profiles"),
    ("/status", "status"),
    ("/logs/0001-a.csv", "log"),
    ("/nope", "not-found"),
])
def test_routing(path, kind):
    assert route("GET", path)[0] == kind


@pytest.mark.parametrize("name", [
    "../wifi.json", "..%2fwifi.json", "a/b", "/etc/passwd", "",
])
def test_a_path_that_climbs_out_is_refused(name):
    kind, _ = route("GET", "/logs/" + name)
    assert kind in ("bad-name", "not-found"), (
        "%r routed to something servable" % name)


def test_only_names_the_store_actually_lists_are_served():
    """Refusing by allowlist rather than by sanitising a string."""
    known = ["0001-a.csv", "0002-b.csv.sent"]
    assert safe_log_name("0001-a.csv", known) == "0001-a.csv"
    assert safe_log_name("wifi.json", known) is None
    assert safe_log_name("0003-c.csv", known) is None


def test_the_credentials_file_cannot_be_served():
    """wifi.json holds the network passwords and sits on the same volume.

    Routing and serving are separate steps and the test has to cover both:
    /logs/wifi.json is a syntactically fine log name, and what stops it is
    that the store does not list it.
    """
    known = ["0001-a.csv", "0002-b.csv"]
    for path in ("/wifi.json", "/settings.toml", "/../wifi.json",
                 "/logs/../wifi.json"):
        kind, _ = route("GET", path)
        assert kind in ("not-found", "bad-name"), "%s was routable" % path
    kind, name = route("GET", "/logs/wifi.json")
    assert kind == "log"
    assert safe_log_name(name, known) is None, (
        "wifi.json would have been served")


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "TRACE"])
def test_methods_that_could_change_things_are_refused(method):
    assert route(method, "/")[0] == "bad-method"


def test_there_is_no_route_that_starts_a_run():
    """Remote start was excluded when the network features were agreed.

    Checked by exhausting the routes rather than by reading the code: a
    route added later that begins a run has to fail this.
    """
    kinds = set()
    for method in ("GET", "POST", "HEAD"):
        for path in ("/", "/start", "/run", "/logs", "/profiles", "/status",
                     "/abort", "/logs/x.csv"):
            kinds.add(route(method, path)[0])
    for kind in kinds:
        assert kind not in ("start", "run", "abort"), (
            "a route resolves to %r" % kind)


def test_an_uploaded_profile_has_a_size_limit():
    assert 0 < MAX_PROFILE_BYTES <= 64 * 1024


STORED = ["0001-NC191-datasheet.csv", "0002-DIAGNOSTIC-fast.csv"]


def test_a_name_the_store_does_not_list_is_refused():
    for hostile in ("../wifi.json", "/etc/passwd", "0003-nope.csv",
                    "0001-NC191-datasheet", "", ".sent"):
        assert safe_log_name(hostile, STORED) is None



def test_a_run_is_handled_by_its_number_not_its_filename():
    """0003 is short, unique, and already how the store names files. The
    filename is an implementation detail nobody needs to read."""
    page = index_page([RUN])
    assert ">0003</a>" in page
    assert "SAC305-this-oven.csv" not in page.replace(
        "/logs/0003-SAC305-this-oven.csv", "")
    assert run_id("0012-anything.csv") == "0012"


def test_times_are_shown_where_the_oven_is_not_where_it_thinks():
    """Stored UTC, read in Pacific. 01:19 UTC on the 3rd is the evening of
    the 2nd here, so this is a date change, not just an hour."""
    assert when("2026-09-03T01-19-09Z") == ("2026-09-02", "18:19:09")
    assert when("2026-01-15T12-00-00Z") == ("2026-01-15", "04:00:00")


def test_an_unknown_time_is_a_question_mark_not_a_guess():
    assert when("monotonic+40") == ("?", "?")
    assert when(None) == ("?", "?")
    assert when("") == ("?", "?")


def test_the_column_says_which_clock_it_is():
    assert "Time (PT)" in index_page([])


# -- uploading a profile ----------------------------------------------------

class FakeParsed(object):
    def warnings(self):
        return ["peak 300 C is above anything this oven has reached"]


def loader_ok(d):
    if "points" not in d:
        raise ValueError("a profile needs points")
    return FakeParsed()


GOOD = '{"name": "TS391LT", "points": [[0, 25], [200, 165]], "liquidus_c": 138}'


def test_an_uploaded_profile_is_named_from_its_own_contents():
    """Never from the request. A name taken off the wire is a path, and a
    path is somewhere else on the filesystem."""
    from oven.webapp import accept_profile, profile_filename
    name, data, warns = accept_profile(GOOD, loader_ok)
    assert name == "ts391lt.json"
    assert profile_filename("../../wifi") == "wifi.json"
    assert profile_filename("/etc/passwd") == "etc-passwd.json"
    assert "/" not in profile_filename("a/b/c")


def test_an_upload_cannot_make_itself_the_selected_profile():
    """Nobody at the oven asked for it. Selection is a decision made by
    someone who has looked inside."""
    from oven.webapp import accept_profile
    body = '{"name": "X", "points": [[0, 25]], "default": true}'
    _n, data, _w = accept_profile(body, loader_ok)
    assert "default" not in data


def test_an_upload_cannot_hide_itself_from_the_list_it_joins():
    from oven.webapp import accept_profile
    body = '{"name": "X", "points": [[0, 25]], "diagnostic": true}'
    _n, data, _w = accept_profile(body, loader_ok)
    assert "diagnostic" not in data


def test_a_profile_the_loader_rejects_is_not_written():
    from oven.webapp import accept_profile
    name, data, why = accept_profile('{"name": "X"}', loader_ok)
    assert name is None and data is None
    assert "points" in why


def test_junk_is_refused_by_shape_before_it_is_parsed():
    from oven.webapp import accept_profile, MAX_PROFILE_BYTES
    for body, expect in ((None, "no body"), ("", "no body"), ("   ", "no body"),
                         ("not json", "JSON"), ("[1,2,3]", "JSON object"),
                         ('"a string"', "JSON object")):
        name, _d, why = accept_profile(body, loader_ok)
        assert name is None, body
        assert expect in why, (body, why)
    name, _d, why = accept_profile("x" * (MAX_PROFILE_BYTES + 1), loader_ok)
    assert name is None and "limit" in why


def test_warnings_reach_whoever_sent_it():
    from oven.webapp import accept_profile, result_page
    _n, _d, warns = accept_profile(GOOD, loader_ok)
    assert any("300 C" in w for w in warns)
    page = result_page("Added", "kept it", warns)
    assert "300 C" in page


def test_a_failed_warning_check_is_not_reported_as_clean():
    from oven.webapp import accept_profile

    class Exploding(object):
        def warnings(self):
            raise RuntimeError("boom")

    name, _d, warns = accept_profile(GOOD, lambda d: Exploding())
    assert name == "ts391lt.json"
    assert warns and "could not check" in warns[0]


def test_the_page_offers_somewhere_to_send_one():
    page = profiles_page(["TS391SNL"])
    assert "Send to the oven" in page
    assert "/profiles" in page


def test_the_limit_is_below_what_the_radio_can_carry():
    """Not a policy number. The co-processor's socket buffer is 4000 bytes
    and the WSGI server reads the whole request before this code runs, so a
    body past it stalls the server rather than being refused -- measured at
    25 s of an unanswerable index for an 8.3 kB POST. The limit has to sit
    under the buffer, and the largest profile that ships has to fit under
    the limit."""
    import glob
    import os
    from oven.webapp import MAX_PROFILE_BYTES
    assert MAX_PROFILE_BYTES <= 4000
    here = os.path.join(os.path.dirname(__file__), "..", "firmware", "profiles")
    biggest = max(os.path.getsize(p) for p in glob.glob(here + "/*.json"))
    assert biggest < MAX_PROFILE_BYTES, (
        "the largest shipped profile is %d bytes and could not be uploaded "
        "back to the oven it came from" % biggest)


def test_the_page_is_built_in_pieces_small_enough_for_the_heap():
    """One string was what broke it. With the upload form the page reached
    3.4 kB and building it asked for a single 3304-byte block the heap
    could not always find: the service caught the MemoryError, restarted,
    and answered one request in four. Measured on the oven."""
    from oven.webapp import index_parts, profiles_parts, runs_parts
    run = [("0003-a.csv", 35730, "2026-09-03T01-19-09Z", "TS391SNL")]
    for parts in (list(index_parts(run, total=1)), list(runs_parts(run)),
                  list(profiles_parts(["TS391SNL", "TS391LT", "NC191LTA10",
                                       "Bake 125 °C"]))):
        assert len(parts) > 5, "it is still being built as one lump"
        biggest = max(len(p) for p in parts)
        assert biggest < 1600, (
            "largest piece is %d bytes; the heap's largest free block has "
            "been measured as low as 5 kB and fragments from there" % biggest)


def test_the_pieces_are_the_page():
    from oven.webapp import index_parts, index_page
    runs = [("0001-a.csv", 10, None, "X")]
    assert "".join(index_parts(runs)) == index_page(runs)


def test_the_index_is_streamed_and_not_materialised():
    """A list of pieces is still the whole page in memory at once.

    That was the bug: code.py then encoded the list into a second list,
    so the peak was twice the page. The page is a row per run, so it grew
    with the oven's history -- 34 kB at the 26 runs of September, 45 kB
    at 63, against about 36 kB free -- and the index stopped answering
    while every other route on the same server kept working.
    """
    from oven.webapp import index_parts
    parts = index_parts([("0001-a.csv", 10, None, "X")])
    assert iter(parts) is parts, "index_parts must stay lazy"
    assert next(parts).startswith("<!doctype html>")


def test_the_index_takes_runs_as_an_iterator():
    """So code.py can generate rows instead of listing every run.

    The list was 107 bytes a run, measured on the board, and the log
    store evicts by bytes rather than by count -- so a spell of short
    runs raises the count without raising the bytes, and nothing bounded
    it.
    """
    from oven.webapp import index_parts, index_page
    runs = [("0001-a.csv", 10, None, "X"), ("0002-b.csv", 20, None, "Y")]
    streamed = "".join(index_parts(iter(runs)))
    assert streamed == index_page(runs)
    assert "0001-a.csv" in streamed and "0002-b.csv" in streamed


def test_an_empty_run_iterator_still_says_so():
    # The one thing a list gave that an iterator does not.
    from oven.webapp import index_parts
    assert "no runs recorded yet" in "".join(index_parts(iter([])))
    assert "no runs recorded yet" not in "".join(
        index_parts(iter([("0001-a.csv", 10, None, "X")])))


def test_the_index_takes_profiles_as_an_iterator_too():
    from oven.webapp import profiles_parts, profiles_page
    profs = ["A", "B"]
    assert ("".join(profiles_parts(iter(profs)))
            == profiles_page(profs))
    # an empty iterator is still "none", not a missing list
    assert "<li>none</li>" in "".join(profiles_parts(iter([])))


def test_the_result_page_is_built_in_pieces():
    """Fixed size, but 2230 bytes of it, and every POST route answers
    with it. The largest free block here has been measured at 1616 bytes
    after a run, and one oversized string is what broke this page in
    September."""
    from oven.webapp import result_parts, result_page
    parts = result_parts("Kept", "it worked", warnings=["a", "b"])
    assert iter(parts) is parts, "result_parts must stay lazy"
    pieces = list(result_parts("Kept", "it worked", warnings=["a", "b"]))
    assert len(pieces) > 5, "still one lump"
    assert max(len(x) for x in pieces) < 1000, (
        "largest piece is %d bytes" % max(len(x) for x in pieces))
    assert "".join(pieces) == result_page("Kept", "it worked",
                                          warnings=["a", "b"])


def test_the_result_page_omits_the_warning_list_when_there_is_none():
    from oven.webapp import result_page
    assert "Worth knowing" not in result_page("Kept", "fine")
    assert "Worth knowing" in result_page("Kept", "fine", warnings=["w"])


def test_the_index_costs_the_same_at_any_history():
    from oven.webapp import index_parts

    def biggest(n):
        runs = [("%04d-run.csv" % i, 35730, None, "TS391SNL")
                for i in range(n)]
        return max(len(p) for p in index_parts(runs))

    assert biggest(1000) == biggest(10), (
        "the largest allocation must not grow with the number of runs")


# -- the dates, which went missing for ten runs ----------------------------

def test_a_run_is_dated_from_either_header_the_oven_has_written():
    """The header wrote started_at until 2026-09-08 and started_at_epoch
    after it. The page read only the first, so ten of fifteen runs showed
    "?" for their date -- nothing failed, the page just quietly stopped
    knowing when anything had happened."""
    from oven.webapp import when
    assert when("1789080336") == ("2026-09-10", "15:45:36")
    assert when("2026-09-08T19-48-13Z") == ("2026-09-08", "12:48:13")


def test_a_run_from_an_oven_that_did_not_know_the_date_says_so():
    from oven.webapp import when, UNKNOWN
    assert when("monotonic+40") == (UNKNOWN, UNKNOWN)
    assert when(None) == (UNKNOWN, UNKNOWN)
    assert when("") == (UNKNOWN, UNKNOWN)


def test_the_dates_survive_a_round_trip_through_the_index():
    page = index_page([("0015-Bake.csv", 100, "1789080336", "Bake 125 °C")])
    assert "2026-09-10" in page
    assert "15:45:36" in page


# -- the profile format, documented by example -----------------------------

def test_a_profile_can_be_looked_at():
    """The only description of the format that cannot drift from it."""
    from oven.webapp import route
    assert route("GET", "/profiles/ts391snl.json") == ("get-profile",
                                                       "ts391snl.json")


def test_a_profile_request_cannot_walk_out_of_its_directory():
    from oven.webapp import route
    for path in ("/profiles/../wifi.json", "/profiles/a/b.json",
                 "/profiles/"):
        kind, _arg = route("GET", path)
        assert kind in ("bad-name", "not-found"), path


def test_posting_a_profile_is_still_a_different_thing_from_reading_one():
    from oven.webapp import route
    assert route("POST", "/profiles") == ("put-profile", None)


def test_the_profile_list_links_to_the_profiles():
    page = profiles_page([("TS391SNL", "ts391snl.json")])
    assert "/profiles/ts391snl.json" in page
    assert "TS391SNL" in page


def test_a_bare_profile_name_still_works():
    """Callers that have only a name -- and every test written before the
    links existed -- must not break."""
    page = profiles_page(["TS391SNL"])
    assert "TS391SNL" in page
    assert "/profiles/" not in page


def test_the_page_says_what_a_profile_needs():
    """"There are no clues about the format" was the complaint, and it was
    fair: the box took JSON and said nothing about what JSON."""
    page = profiles_page([])
    for field in ("name", "points", "liquidus_c", "category",
                  "tal_min_s", "cooling_assumes_open_door"):
        assert field in page, field
    # the shape of a point, and the rules that actually reject one
    assert "seconds" in page and "celsius" in page
    assert "t=0" in page


def test_the_page_offers_a_starting_point_that_is_a_valid_profile():
    """The template is JSON built in the browser, so it cannot be parsed
    here -- but the fields it names must be the ones the loader wants."""
    import re
    from oven.profile import Profile
    page = profiles_page([])
    body = re.search(r"t\.value=JSON\.stringify\((\{.*?\}),null,1\)", page)
    assert body, "no template in the page"
    text = body.group(1)
    for key in ("name", "category", "liquidus_c", "points"):
        assert key + ":" in text, key
    pts = re.search(r"points:(\[\[.*?\]\])", text)
    assert pts
    import json
    Profile.from_dict({"name": "t", "category": "reflow", "liquidus_c": 138,
                       "tal_min_s": 60, "tal_max_s": 90,
                       "points": json.loads(pts.group(1))})


# --- three pages, because this radio sends 4 kB a second -------------------

def _many(n):
    return [("%04d-TS391SNL.csv" % i, 37000, "1789080336", "TS391SNL")
            for i in range(n, 0, -1)]


def test_the_front_page_is_the_same_size_however_long_the_oven_has_run():
    """It was every run and every profile: 22 kB at 63 runs, six seconds at
    the 4 kB/s measured on the board, and a row heavier with every run.
    code.py hands it INDEX_RUNS rows and the count."""
    from oven.webapp import INDEX_RUNS
    at_63 = index_page(_many(63)[:INDEX_RUNS], total=63)
    at_500 = index_page(_many(500)[:INDEX_RUNS], total=500)
    assert abs(len(at_63) - len(at_500)) < 16, "only the count may differ"
    assert len(at_63) < 5000, (
        "the front page is %d bytes; at 4 kB/s that is over a second and a "
        "quarter" % len(at_63))


def test_the_front_page_says_there_are_more_runs_and_where():
    from oven.webapp import INDEX_RUNS
    page = index_page(_many(63)[:INDEX_RUNS], total=63)
    assert "The newest %d." % INDEX_RUNS in page
    assert "<a href='/runs'>All 63 runs</a>" in page
    assert "0063" in page and "0044" in page and "0043" not in page


def test_the_front_page_does_not_offer_more_runs_when_it_shows_them_all():
    assert "/runs" not in index_page(_many(3), total=3)
    assert "/runs" not in index_page([], total=0)
    assert "/runs" not in index_page(_many(3))


def test_every_run_is_still_one_link_away():
    from oven.webapp import runs_page
    page = runs_page(_many(63))
    assert page.count("<a href='/logs/") == 63
    assert "<a href='/'>" in page, "no way back to the front page"
    assert "no runs recorded yet" in runs_page([])


def test_the_unset_clock_warning_is_on_both_pages_that_show_dates():
    from oven.webapp import runs_page
    assert "clock is not set" in runs_page([RUN], warning="clock is not set")
    assert "clock is not set" in index_page([RUN], warning="clock is not set")


def test_the_profiles_are_a_page_of_their_own_and_the_front_page_links_it():
    front = index_page([RUN], total=1)
    assert "<a href='/profiles'>" in front
    assert "Add or replace a profile" not in front
    assert "<textarea" not in front and "<script" not in front
    page = profiles_page(["TS391SNL"])
    assert "Add or replace a profile" in page
    assert "<a href='/'>" in page, "no way back to the front page"
    assert "<h2>Runs</h2>" not in page


def test_a_page_of_runs_does_not_carry_the_profile_pages_stylesheet():
    """A kilobyte of rules for a form that is not on the page is a quarter
    of a second on every load."""
    from oven.webapp import result_page, runs_page
    for page in (index_page([RUN]), runs_page([RUN]),
                 result_page("Kept", "fine", warnings=["w"])):
        assert "textarea{" not in page and "button.del{" not in page
        assert ".s{" in page and ".w{" in page and "ul{" in page
    assert "textarea{" in profiles_page([])
    assert "button.del{" in profiles_page([])


def test_a_result_leads_back_to_the_profiles_it_changed():
    """Everything that answers with a result page is a change to a
    profile, so that is where whoever made it wants to be next."""
    from oven.webapp import result_page
    page = result_page("Added", "kept it")
    assert "<a href='/profiles'>" in page and "<a href='/'>" in page


def test_reading_the_profile_page_and_posting_to_it_are_different_things():
    assert route("GET", "/profiles") == ("profiles", None)
    assert route("HEAD", "/profiles") == ("profiles", None)
    assert route("POST", "/profiles") == ("put-profile", None)
