# Profiles that live on the oven, not in the shipped set

These three were uploaded to the oven through its web page. They were never
in this repository, because `firmware/profiles/` is a curated set -- one
generated profile per paste anybody stocks, each byte-matching its spec in
`tools/make_profile.py`. Reconstructed curves cannot meet that bar, and
widening the shipped set is a decision with safety in it: everything in
there is offered to whoever is standing at the oven choosing a profile.

So they are kept here instead: durable, in version control, and not
offered at the oven unless somebody deploys them on purpose.

## Why they are reconstructions

On 2026-12-03 a `tools/deploy.py` run removed all three from the board.
Deploy treats `profiles/` as a directory the repository owns completely,
which is a deliberate safety rule -- a stale profile is not inert, it is
offered at the oven -- and it predates the web upload feature that put
these here. The two features had not been introduced to each other.

Only the last cluster of one file survived on the volume, so they could
not be undeleted. What rebuilt them is the `target_c` column of their own
run logs: that column is the setpoint the controller was commanded to
follow, so it *is* the profile, sampled at 4 Hz. Reduced to vertices with
Douglas-Peucker, it reproduces the curve to within 0.4 C.

| file | rebuilt from | measured | inferred |
|---|---|---|---|
| `ts391snl-v2.json` | run 0048, ran to completion | the whole curve | alloy, liquidus |
| `mil-d-3464-i-ii-desiccant-6h.json` | run 0028, longest of nine | ramp to 118.3 C over 600 s | the 6 h hold length |
| `mil-d-3464-i-ii-desiccant-16h.json` | run 0061, stopped at 323 s | first 323 s of the ramp | everything after |

118.3 C is 245 F exactly, which matches the reactivation temperature in
the MIL-D-3464E reference recovered from the raw volume.

**Check the two bakes before trusting them.** No desiccant run ever
finished, so no log says how long the hold is; 6 h and 16 h come from the
profiles' own names. The 16h ramp is steeper than the 6h one (0.28 C/s
against 0.16 C/s), which is measured, not assumed -- they were genuinely
different curves.

Each file's `notes` field repeats this, so it travels with the profile
when it is uploaded.

## Putting one back on the oven

Upload it through the oven's web page, the same way it got there
originally. A deploy afterwards will take it off again -- but since
2026-12-03 deploy archives what it removes, under
`~/.bespoketoast/removed-profiles/`, instead of destroying it.
