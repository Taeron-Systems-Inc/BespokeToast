# Hardware

A toaster oven converted to a reflow soldering oven, controlled by an Adafruit
PyPortal.

No design documentation exists. Everything here was established by
inspecting the running device, and confirmed by the owner where marked. Claims
are tagged so it is clear what rests on what:

- **[observed]** — read directly off the device or host
- **[confirmed]** — confirmed by the owner
- **[spec]** — published board specification, not verified on this unit
- **[inferred]** — deduced from the firmware, not electrically confirmed
- **[unverified]** — assumed, still unconfirmed
- **[recorded]** — measured previously and recovered from this repository's
  history; conditions not fully documented

## Controller

| | |
|---|---|
| Board | Adafruit PyPortal **[observed]** |
| MCU | ATSAMD51J20 **[observed]** |
| USB ID | `239a:8036` **[observed]** |
| Board UID | `FCC166805943385320202046141E04FF` **[observed]** |
| CircuitPython | **8.0.5-dirty**, built 2026-10-30 **[observed]** -- a locally patched rebuild with `oven/` frozen in (see *docs/frozen-build.md*), not the upstream 8.0.5 of 2023-03-31 |
| Serial | USB CDC console; enumerates as `Adafruit Industries LLC PyPortal` **[observed]** |
| Mass storage | 8 MB FAT volume, label `CIRCUITPY` **[observed]** |

The board also enumerates as a USB HID keyboard and mouse **[observed]**. It
sends no input, but it is capable of typing into whatever host it is connected
to.

## Mains switching

| | |
|---|---|
| Device | Mechanical relay **[confirmed]** |
| Control pin | `board.D4`, `digitalio` output, `True` energises **[observed]** |
| Connector | `D4` is one of the PyPortal's two 3-pin JST-PH connectors **[spec]** |
| Load | 120 VAC to the oven elements **[confirmed]** |

**Actuations are a consumable, and this firmware spends more of them than
the one it replaced [measured].** The relay is driven by a 4 s
time-proportional window, so it is held continuously while the error is
large and modulates near setpoint. Measured across the hold of a four-hour
bake, `data/bake-125c-run-0024-2026-09-16.csv`: 8.19 closures per minute,
about 1965 in the run. A reflow profile costs far fewer, because most of it
is spent saturated. The controller that was here before this one managed
roughly 20 in a session by holding the relay across consecutive saturated
windows; the cost of the change is relay life, and what it buys is 0.240 C
rms instead of a curve the oven wandered around. Contact rating is still
unknown — see *Open questions*.

**The relay fails safe [measured].** Reading `D4` back as an input under each
internal pull returns `False` under both pull-up and pull-down, so an external
pulldown dominates and the relay is de-energised whenever the pin is not
driven. Reproduced identically on three separate runs.

This matters beyond the obvious: CircuitPython releases pins whenever the VM
exits, so high-Z on `D4` occurs on every reset, every `Ctrl-C` and every
auto-reload. All of those are safe.

## Temperature sensing

| | |
|---|---|
| Device | MCP9601 thermocouple amplifier, Adafruit **5165** (STEMMA QT) **[confirmed]** |
| Thermocouple | Type **K**, Adafruit **3245**: glass braid, 2 mm stainless tip **[confirmed]** |
| I²C address | `0x67` (103 decimal), the board's default **[spec]** |
| Bus | `board.SCL` / `board.SDA` at 100 kHz **[observed]** |
| Driver | `adafruit_mcp9600`, which serves both chips **[spec]** |

Probe placement inside the oven cavity is **[unverified]**, which leaves thermal
lag between element and probe unquantified.

### What changed from the MCP9600 and the bare-bead probe

The oven was built with an MCP9600 (Adafruit 4101) and a bare-bead type-K
probe (Adafruit 270). **Everything measured in this document was measured on
that pair**: the step tests, the coast, the latch-up and the enclosure
temperatures. None of it has been repeated on the new parts yet.

**The driver on the board accepts the MCP9601 [observed].** It checks the
chip's device ID, and older releases of `adafruit_mcp9600` accept only the
MCP9600's `0x40`; with one of those the firmware stops at boot with "Failed to
find MCP9600". The installed release is not one of those. The app gets past
boot and returns probe readings, and `oven/hardware.py` refuses anything but
the MCP9601's `0x41`, so the chip and the driver are both confirmed good. This
closes one of the checks left open when the amplifier was swapped.

**The firmware refuses an MCP9600.** `oven/hardware.py` reads the device ID
itself and stops at boot unless it is the MCP9601's `0x41`. It reads the
MCP9601's status bits, and on an MCP9600 those mean something else.

### The open and short bits are not usable on this board

The MCP9601 sets bit 4 of its status register when the probe is open and bit
5 when it is shorted to VDD or ground. The 5165 does wire VSENSE, so both
bits are live. Neither is trustworthy, in either direction, and on this
board they are not trustworthy in bulk either **[measured]**.

Measured at 4 Hz by reading the status register directly over I²C, probe
connected and sitting at room temperature, 816 conversions:

| | probe connected | one lead out of the terminal block |
|---|---|---|
| open bit set | **21.0%** | 68.5% |
| short bit set | 1.2% | 43.1% |
| longest unbroken run of *open* | **2** | **32** |
| hot junction | 23.6 – 23.8 °C | 21.9 → 1359.6 °C |
| readings outside −20…400 °C | 0% | 27% |

**A healthy probe sets the open bit a fifth of the time.** It also sets the
short bit occasionally, which cannot be true at the same moment. This is not
a loose terminal: re-landing both leads carefully changed nothing (24.8%
after, 21.0% before). It is the breakout's operating point. The MCP9601
decides open and short from the voltage on VSENSE, and the band it calls
normal is narrow — 10–19% of VDD, with open circuit immediately above at
19–50% (MCP960X datasheet DS20005426, Figure 1-2). The 5165 fits Microchip's
own reference divider, RA 2.0 M, RB 2.49 M, RC 487 K, which puts VSENSE
around 16.9% of VDD with a probe connected: roughly two points under the
threshold, inside a window nine points wide, on a node whose source
impedance is megohms. Microchip note that the feature is *"characterized but
not production tested"*.

**A genuinely open probe does not hold the bit either.** It asserts 68.5% of
the time, not 100%.

#### Run length does not separate them either, 2026-12-02 [measured]

The bench figures above suggested run length did, by a factor of sixteen, so
the firmware latched only after the bit had been set with no clean
conversion in between for 2.0 s — eight conversions at the 4 Hz control
cadence, four times the worst run a working probe had produced.

**That was wrong, and the sample it rested on was too small to show it.**
Flashed to the board, it faulted the oven every few seconds with a probe
that was measuring correctly. Acknowledging the fault cleared it for about
as long as it took to read the screen.

Re-measured, 1191 conversions at 4 Hz, probe reading a steady 22.2–22.4 °C
with not one failed conversion:

| | |
|---|---|
| conversions asserting open or short | **97.4%** |
| open and short set on the **same** conversion | **67.1%** |
| longest unbroken run | **95** (≈ 24 s) |
| longest clean gap | **1** |
| hot junction | 22.1875 – 22.4375 °C |
| failed conversions | 0 |

Two thirds of conversions claim the probe is open *and* shorted at the same
instant. No probe is both, so the detector is not describing the probe. And
with a longest clean gap of one conversion against runs of 95, there is no
persistence threshold anywhere that tells this apart from a real fault.

Note that the same board gave 21% open and 1.2% short, longest run 2, a few
hours earlier, with no firmware change in between. A megohm-impedance node
two points from its threshold is moved by contact resistance at the terminal
block, by leakage, by humidity. **That the temperature channel reads
flawlessly through the very same connection is the point:** the EMF path
tolerates what the VSENSE divider does not.

#### Confirmed: it was the terminal block, 2026-12-03 [measured]

The leads were re-landed in the terminal block and the same measurement
repeated, 715 conversions:

| | before reseating | after reseating |
|---|---|---|
| conversions asserting a fault | 97.4% | **28.5%** |
| open and short on the same conversion | 67.1% | **0.0%** |
| longest unbroken run | 95 | **3** |
| longest clean gap | 1 | **9** |

So the catastrophic case was contact resistance at the terminal block, not
the divider, and **the 5165 needs no rework**. The board returned to the
21-25% open and 1-3% short it has always shown.

**The both-bits rate is a connection tester.** Open and short together is
impossible, so any reading of it above zero is the divider being driven
somewhere it should not go. It ran at 67.1% on a bad joint and 0.0% on a
good one, while the temperature channel read correctly throughout and said
nothing about either. That is the one thing these bits are good for, and
it is worth checking after any work on the probe wiring.

It does not change what the firmware does. A healthy, properly landed
probe still asserts open on a quarter of conversions in runs of up to
three, so the bits are still no basis for a trip -- only less wildly wrong
than they were.

**So the firmware does not act on these bits at all.** They never trip and
they never cost a reading; see `_ADVISORY_SENSOR_FAULTS` in
*firmware/oven/safety.py*. They are not a backstop that was weakened, they
are a detector that was never working.

What catches a broken probe is what it does to the readings, which is
measured and which no amount of VSENSE noise can fake:

* a disconnected probe put **27%** of its readings outside the plausible
  band, and the miss budget — twenty in sixty seconds since 2026-12-08,
  eight before — turns that into a trip in about twenty seconds;
* its excursions reach 1359 °C, far above the 260 °C over-temperature limit,
  which trips at once;
* the stall and frozen guards catch a probe reading a steady room
  temperature while the oven heats;
* the rate guard catches a reading that moves faster than the oven can.

Two practical options remain open for the bits themselves, if they are ever
wanted: re-proportion the 5165's divider so VSENSE sits mid-band and lower
its impedance, or leave them unused. The second is what is implemented, and
the first would still rest on a feature the vendor declines to guarantee.

**The probe's tip is its junction.** The 3245's junction is bonded to the
stainless tip, so the tip is electrically part of the thermocouple. If it
touches the oven's metal it ties the input to the chassis. VSENSE is wired,
so expect the short circuit bit to start setting in earnest. Mount it so the
tip touches nothing but air.

**The probe is slower.** A 2 mm steel tip responds more slowly than a bare
bead, so the oven will look like it lags more and coasts further past a peak
than *Measured thermal behaviour* says. The controller was tuned on those
figures. Repeat the step tests before trusting a reflow profile to them
**[unverified]**.

**The PyPortal's I²C port jumper must be on 3V.** The port supplies 5 V by
default, and the breakout pulls SDA and SCL up to its supply through 10 kΩ.
At 5 V that back-feeds the SAMD51's 3.3 V rail through the bus lines, which
stopped the board booting with the MCP9600 fitted.

### The amplifier can latch up and hold the bus down

Twenty-three minutes into a 125 C bake, holding steady at 124.7 C, the
MCP9600 stopped answering between one sample and the next. The supervisor
faulted on the first missing reading and opened the relay: the run was lost,
and nothing else. Neither temperature channel gave warning. The cold junction
was 46.1 C and levelling off, below what it had reached twice that day without
trouble, and the chamber reading was quieter in its last minutes than earlier
in the hold.

Afterwards the board could not start the bus at all (`RuntimeError: No pull up
found on SDA or SCL`). Read as plain inputs, SCL sat high and SDA sat low even
with the processor's internal pull-up on: SDA was being held to ground.
Resetting the processor did not clear it. Removing all power did -- unplugging
the Pi and the oven's USB cable and plugging them back in, with nothing else
changed.

That is the amplifier latching up and holding SDA low, not a wiring fault.
The oven faults safely when it happens -- the supervisor opens the relay on
the first missing reading -- and the fix is to remove power, which can be
done from the Pi without touching the bench (see *Cutting the oven's power
from the Pi*).

**Seen a second time, 2026-12-02, with a trigger [observed].** The same
signature, SDA held low and `No pull up found on SDA or SCL`, appeared
immediately after the running app was interrupted at the REPL with Ctrl-C
and soft-rebooted several times in quick succession. Interrupting the app
mid-transaction leaves the amplifier part-way through one, and it does not
recover on its own. Two details worth knowing next time:

* Clocking SCL to free the bus was not enough. SDA had already released by
  the time the recovery ran, and the bus scanned clean -- but the MCP9601
  was simply **absent** from it, leaving only the ADT7410 at 0x48. The bus
  being stuck and the amplifier being gone are two different states, and the
  second does not announce itself.
* A real power cycle fixed it, and the board came back reading correctly.

So prefer the app's own console commands to the REPL while it is running,
and if the REPL is needed, leave it cleanly (Ctrl-B, then Ctrl-D) rather
than interrupting repeatedly.

**Seen three more times, and the firmware now clears the bus itself,
2026-12-08 [measured].** Run 0061 (2026-10-26, 113 C bake hold), run 0066
(2026-12-07, TS391SNL at 111 C) and the idle oven overnight on 2026-12-07
to 08 all latched `sensor bus failure, 4 readings in a row`. In both runs the
first failed read came within two seconds of a relay edge under load. Four
misses should take one second at 4 Hz; the logs show 4.4 s and 5.8 s,
because each failed read blocks for busio's own give-up, about 1.4 s (a
4 194 303-iteration polling loop, two attempts, in CircuitPython 8.0.5's
SAMD51 I2C driver). Nothing in the firmware tried to free the bus, and the
overnight fault was still there in the morning.

That 1.4 s is also why **ACKNOWLEDGE seemed dead** on the fault screen.
The touchscreen is sampled once per main-loop pass and a press counts on
its edge, so with every pass taking 1.4 s a normal tap was missed most of
the time. A press that did land cleared the fault, and with the bus still
held the same fault came back about 6 s later, looking unchanged.

Measured on the bench with the elements' mains unplugged, firmware stopped:

| | |
|---|---|
| 100 kHz reads, register 0x00, 0x02, 0x04 in a loop, 10 min | 361 027 cycles, **0 errors** (slowest 197 ms) |
| the same with the relay coil toggled at 1 Hz, no load, 5 min | 179 685 cycles, 600 relay edges, **0 errors** |
| a read stopped by hand 1 to 3 clocks into the data byte | the MCP9601 holds SDA low indefinitely; `busio.I2C()` then refuses the bus at once with `No pull up found` |
| then 4 to 6 SCL clocks and a STOP | bus free, amplifier answers, reads 23 C |

So the bus is solid on its own, and the relay coil alone does not upset it.
What wedges it comes from outside: switching the element under load is the
suspect for the in-run cases, and the overnight one had no relay activity.
A transient coupling in through the probe is the likeliest common path. The
probe sits beside elements that are at line potential, and a pin of the
amplifier driven outside its rails can make it either drop a clock (and
recover when clocked) or latch up (and need power removed, as on
2026-12-02).

The firmware (`Thermocouple` in *firmware/oven/hardware.py*,
`hal.clear_bus` and `hal.BusRecovery`) now handles the first case. After a
failed transfer it releases the bus, clocks SCL until SDA is free, makes a
STOP, and rebuilds the bus and the driver. While the bus stays down it
tries once a second, at microsecond cost, so the loop and the touchscreen
stay responsive. It says on the console whether the line was still held or
the amplifier simply did not answer. `STATUS` reports the bus state and the
last outage. A fault that returns within 30 s of ACKNOWLEDGE now says so on
the screen.

The supervisor's limit on missed readings went from three in a row
(0.75 s, shorter than one failed read) to **5 s blind**, and the budget
from eight to twenty misses a minute so that one whole outage fits inside
it. Every missed step still opens the relay, so a blind oven only cools;
the cost is quality, about 2 C at 0.4 C/s with the door shut.

The firmware cannot fix the second case. A latched-up amplifier needs its
power removed, and the 5165 is powered from the PyPortal's 3.3 V rail.
Powering it from a GPIO (it draws about 1.5 mA), or through a small load
switch, would let the firmware power-cycle it as the last recovery step.

## Measured thermal behaviour

Measured with the MCP9600 and the bare-bead probe; see *What changed from the
MCP9600 and the bare-bead probe*.

Two step tests were run on 2026-08-25, empty oven, logged at 2 Hz:
`data/e2-step-test-2026-08-25.csv` (26 → 200 °C) and
`data/e2-step-test-240c-2026-08-25.csv` (53 → 240 °C).

| | **[measured]** |
|---|---|
| Heating, 26 → 200 °C | 143 s |
| Heating, 53 → 240 °C | 177 s |
| Peak heating rate | **1.85 °C/s at 80 °C** |
| Heating rate at 200 °C | **0.90 °C/s** |
| Passive cooling at 190 °C, door shut | **−0.70 °C/s** |
| Coast after relay opens, from 200 °C | **1.06 °C over 3 s** |
| Coast after relay opens, from 240 °C | **0.56 °C over 2 s** |
| Enclosure cold junction, peak | 41.8 °C |
| CPU die, peak | 36.2 °C |

Three things follow.

**The oven is not a first-order system.** Its heating rate *rises* to a peak
near 80 °C rather than decaying from the start, and its heating and cooling
time constants differ by roughly 2.5×. A fitted first-order-plus-dead-time
model gave a 20 s dead time, which predicts about 17 °C of coast — sixteen
times what was measured. The model is not used; the measured curves are.

**The oven's capability falls as it gets hotter, and reflow needs it hottest.**
1.85 °C/s at 80 °C but 0.90 °C/s at 200 °C. Both available profiles demand
their fastest rise in the spike zone, where the oven is weakest.

**Cooling cannot follow any reflow profile with the door shut**, at −0.70 °C/s
against the 1.3–2.0 °C/s profiles ask for.

### The 2023 figure was wrong

A calibration recovered from this repository's history recorded 29.6 °C of
overshoot over 37 s at a 100 °C setpoint. The measurement above is 1.06 °C
over 3 s — smaller by a factor of 28. Whatever that run measured, it does not
describe this oven. It is recorded here only so nobody re-derives anything
from it.

The procedure: heat until the setpoint is reached, open the relay, keep sampling
until the temperature stops rising. The resulting figures were stored as
`calibrate_temp` and `calibrate_seconds` in a configuration file the current
firmware no longer reads.

One data point, at one temperature, with ambient and load unrecorded — treat the
numbers as indicative rather than exact. What they establish is not in doubt:
this oven keeps heating substantially after power is removed. Any control scheme
that decides when to stop by looking only at the present temperature will
overshoot its peak.

## The enclosure warms unevenly

Two thermometers sit in the enclosure: the amplifier's cold junction (its own
die, which it needs anyway to compensate the thermocouple) and the SAMD51's
die. Across a full run they behave completely differently **[measured]**, on
the MCP9600:

| | cold junction | controller die |
|---|---|---|
| rise, step to 200 °C | **+15.3 °C** | +0.2 °C |
| rise, step to 240 °C | **+12.2 °C** | 0.0 °C |

The enclosure as a whole is not warming. One chip is. The SAMD51, centimetres
away in the same box, does not move at all, which rules out warm air and
points at conduction — almost certainly heat travelling up the thermocouple
wires into the MCP9600's terminals.

That matters beyond the enclosure. Cold-junction compensation assumes the
chip's die and the thermocouple terminals are at the same temperature. Heat
arriving *through the terminals* is exactly the case where they are not, and
the error grows through the run, peaking when the oven is hottest and the
reading matters most. Its size is **[unverified]**: bounding it needs a
reference probe in the cavity to compare against.

Both temperatures are logged every control step, so the divergence is
recorded on every run rather than inferred afterwards.

## Display and input

- 320×240 2.4" TFT with resistive touch **[spec]**. The firmware reads
  `board.DISPLAY.width` / `.height` rather than hardcoding **[observed]**.
- The panel is full colour. The firmware uses a five-entry palette — black,
  white, red, green, blue **[observed]**.
- Touch calibration in use: `((5200, 59000), (5800, 57000))` **[observed]**.

## Physical installation

The PyPortal, the relay, and the associated wiring are housed together in a
small 3D-printed plastic enclosure, hardwired into the oven and sitting beside
it **[confirmed]**.

Consequences worth recording:

- **No plug to pull.** The oven is hardwired, so isolating it means a breaker or
  an upstream switch, not unplugging. Any procedure that assumes a plug can be
  yanked needs rewriting.
- **The NeoPixel is not visible** from outside the enclosure **[confirmed]**,
  which leaves the screen as the only visual indicator, and audio as the only
  non-visual one.
- **The enclosure sits next to a heat source.** Internal ambient will rise during
  a run by an unmeasured amount. Two consequences: the enclosure material's
  softening point is a limit nobody has characterised, and the amplifier's
  cold-junction compensation assumes its die and the thermocouple terminals are
  at the same temperature — a thermal gradient across the enclosure introduces
  measurement error. Neither is quantified. **[unverified]**

## Fitted, not used by the firmware

microSD slot and light sensor **[spec]**, and the NeoPixel, which is in any
case enclosed and invisible — see above.

**A third thermometer, on the I²C bus.** Scanning the bus finds two devices,
not one: the MCP9601 at `0x67` and an **ADT7410 at `0x48`** **[observed]**,
the PyPortal's own on-board temperature sensor. Its ID register (`0x0B`)
reads `0xCB`, the part's manufacturer signature. Nothing in this firmware
has ever read it, and no document here mentioned it before.

It is worth knowing about because *The enclosure warms unevenly*, below,
wants a thermometer that is neither the amplifier's cold junction nor the
SAMD51 die, and this is one — on the controller board, a third point in the
same box. It read 27.2 °C against a 23.3 °C cold junction and a 30.7 °C CPU
die with the oven cold, which is the expected ordering. It is **not** a
cavity reference and cannot bound the cold-junction compensation error
(open question 4); for that the probe has to be in the oven. Note also that
every sample taken so far returned exactly 27.0000 °C before drifting to
27.1875 — so confirm it is actually converting before trusting it
**[unverified]**.

The speaker **is** used, for two sounds: a rising arpeggio when a profile
finishes, and a falling tone pair, twice, on a fault or a preheat that timed
out. Both are under two seconds and play without blocking the loop; see
`oven/chime.py`. `CHIME DONE` and `CHIME FAULT` on the console play them on
demand. A speaker that fails to start leaves the oven silent, not stopped.
The relay is driven open before the speaker is set up or touched, and
cannot close again until the sound is over (`hal.Interlocked`).

The ESP32 WiFi co-processor **is** used: it sets the clock at boot and serves
the oven's page while it is idle. It is kept out of the control loop by
timing rather than by choice, because one SPI call to it can block for 227 ms
against a 250 ms deadline. See `network.md`.

## Connecting to the device

Over USB the board presents two interfaces:

- **Serial console / REPL** — a USB CDC device, conventionally `/dev/ttyACM*` on
  Linux. The stable path is under `/dev/serial/by-id/`, keyed by the board UID
  above, which does not move between reboots or ports. On most Linux systems the
  node is group `dialout`, so the account using it needs that membership.
- **`CIRCUITPY` volume** — a small FAT filesystem. Where it does not auto-mount,
  mount it read-only unless you intend to deploy:

  ```
  sudo mount -o ro,uid=$(id -u),gid=$(id -g) /dev/disk/by-label/CIRCUITPY /mnt/circuitpy
  ```

The volume does not auto-mount on the bench Pi **[observed]**, which matters
for `tools/release.py`: its shadow check tests `os.path.exists` against paths
under `$TOASTER_MOUNT`, so with nothing mounted it finds nothing and reports
"clean, nothing shadowing the frozen modules" without having looked. To check
for real, ask the board instead. Its `sys.path` is `['', '/', '.frozen',
'/lib']` **[observed]**, so anything named `oven` at the root of `CIRCUITPY`
or under `/lib` is imported in preference to the frozen copy.

Copies that would shadow the frozen modules are parked in `/.shadowed/` on the
volume -- `oven` among them, alongside the Adafruit libraries **[observed]**.
That directory is not on `sys.path`, so they are inert where they sit; moving
one back to the root silently overrides the firmware.

Opening the serial console does not reset the board. Toggling DTR at 1200 baud
puts it into the UF2 bootloader, so avoid that unless reflashing is intended.

### Cutting the oven's power from the Pi

The bench Pi is a Raspberry Pi 3 Model B. Its USB ports 2 to 5 share one power
switch, reached through port 2, so the oven's power is cut and restored with

    sudo uhubctl -l 1-1 -p 2 -a cycle -d 12

That cuts every USB device plugged into the Pi, not only the oven. The Pi's own
network is its built-in WiFi, which is not on USB, so an SSH session survives
it; the wired Ethernet adapter sits on hub port 1 and is not switched.
Verified 2026-09-15: the board dropped off the bus and came back with its clock
restarted from zero.

**Asking for port 4, where the oven is plugged in, does nothing.** `uhubctl`
reports the port as off and the board re-enumerates, but power never drops. On
2026-09-11 that was taken for a real power cycle and reported as one. It was
not, which is why the latched amplifier survived it and a physical unplug
cleared it.

## Open questions

1. Where is the thermocouple mounted in the cavity? Unknown placement leaves
   the lag between element and probe unquantified.
2. Relay contact rating, and whether it switches one leg or both.
3. Is there an independent thermal cutout, or is the PyPortal the only
   control over the elements?
4. How large is the cold-junction compensation error at peak? Bounding it
   needs a reference probe in the cavity (see *The enclosure warms
   unevenly*).
5. How much lag and coast does the 3245's steel tip add? The step tests need
   repeating on it. First figures from a real run, 2026-12-02: DIAGNOSTIC
   fast (95 C peak) overshot to 100.25 C, against 98.8 C for the same
   profile in simulation, so the steel tip is costing roughly 1.5 C of
   extra coast on a shallow profile. A reflow profile climbs far harder and
   has not been tried.
6. Can the web UI be made to serve at all on this board? It is reachable
   and has never answered a request; see *docs/network.md*.

