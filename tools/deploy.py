#!/usr/bin/env python3
"""Deploy firmware/ to the PyPortal's CIRCUITPY volume.

Refuses to deploy while the oven is running. Writing any file to CIRCUITPY
triggers CircuitPython's auto-reload, which restarts the controller
mid-profile -- with a relay that fails safe, that means the heat stops and
the board is half-soldered, which is a wasted board rather than a fire, but
it is still not something to do by accident.

  python3 tools/deploy.py /mnt/circuitpy            # copy, then verify
  python3 tools/deploy.py /mnt/circuitpy --dry-run
  python3 tools/deploy.py /mnt/circuitpy --force    # deploy anyway (do not)
  python3 tools/deploy.py --standalone              # hand the volume back

A deploy needs the HOST to own CIRCUITPY, and the oven needs to own it to
record a run. So every deploy leaves the oven unable to log, and --standalone
is how it is given back. Forgetting that is not loud: the oven runs perfectly
and simply keeps no record, which is only discovered when someone goes
looking for the log afterwards.

A deploy also PRUNES profiles/: any profile on the board that this
repository does not ship is taken off, because a stale profile is not
inert -- it is offered to whoever is standing at the oven choosing one.
That includes profiles uploaded through the oven's own web page, which
live nowhere else. Since 2026-12-03 each one is copied to
~/.bespoketoast/removed-profiles/<timestamp>/ before it is removed, so
pruning is reversible; before that date it was not, and three uploaded
profiles had to be rebuilt from the target column of their run logs. Two
of them, the desiccant bakes, are shipped from specs now; the third was a
second curve for a paste that already had one and was dropped.
"""
import hashlib
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "firmware")
CHARACTERISATION = os.path.join(ROOT, "data", "oven-characterisation.json")

# From oven/bootmode.py, repeated rather than imported: this runs on the
# host, where firmware/ is not on the path.
HOST_MODE = 0xA5
STANDALONE_MODE = 0x5A

SKIP_DIRS = {"__pycache__"}
SKIP_SUFFIX = (".pyc",)


def digest(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def files():
    for base, dirs, names in os.walk(SRC):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for n in sorted(names):
            if n.endswith(SKIP_SUFFIX):
                continue
            full = os.path.join(base, n)
            yield full, os.path.relpath(full, SRC)


# Directories the repository owns completely, where a file the repository
# does not have is a file that should not be on the board.
#
# profiles/ is the one that matters. Deploy copies and never removed, so
# cutting the shipped set from ten profiles to five left all ten on the
# board -- and a stale profile is not inert, it is offered to whoever is
# choosing one. Sn63Pb37 for a paste nobody stocks, and Hold 150 C, which
# sits above the liquidus of both low-temp pastes.
REMOVED = os.path.expanduser("~/.bespoketoast/removed-profiles")


def archive_before_removing(dest, rel, store=REMOVED):
    """Copy a profile off the board before deleting it. Path kept, or None.

    Pruning profiles/ is deliberate and stays: a profile the repository
    does not have is offered at the oven anyway, and that is how a paste
    nobody stocks, or a Hold 150 C above both low-temp liquidus points,
    stayed on the picker after the shipped set was cut.

    What that rule did not know about is the web page, which came later
    and invites people to upload profiles straight to the oven. Those
    exist nowhere else. On 2026-12-03 a deploy removed three of them --
    two desiccant bakes and a TS391SNL variant, one of them with nine runs
    behind it -- and they could not be undeleted: the volume had already
    reused all but the last cluster of one file. They had to be rebuilt
    from the target column of their own run logs, which worked, but only
    because those runs existed.

    The oven's own web page will not delete a profile until it has been
    downloaded. Deploy now holds itself to the same rule. Taking the
    profile off the board is still the right thing; destroying the only
    copy of it is not.

    False means the copy failed and the caller should stop rather than
    delete. None means there was nothing worth archiving.
    """
    if not rel.startswith("profiles/"):
        return None
    src = os.path.join(dest, rel)
    if not os.path.isfile(src):
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    into = os.path.join(store, stamp)
    try:
        os.makedirs(into, exist_ok=True)
        out = os.path.join(into, os.path.basename(rel))
        shutil.copy2(src, out)
        return out
    except OSError as e:
        print("!! refusing to remove %s: could not archive it first (%r)"
              % (rel, e))
        return False


def frozen_imports(path):
    """(module, name) pairs code.py imports from oven/.

    On a frozen board these names come out of the firmware image, not off
    the volume, so a deploy cannot supply one that is missing. Adding a
    function to oven/ and deploying only code.py leaves the board unable
    to boot: it stops at "ImportError: cannot import name ..." before it
    prints anything, which reads like a dead board rather than a mismatch.
    That happened, and the reason it was not caught here is that every
    check ran against the repository, which had the new name in it.
    """
    import ast
    wanted = []
    tree = ast.parse(open(path).read())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("oven"):
            for a in node.names:
                wanted.append((node.module, a.name))
    return wanted


def missing_on_board(pairs, port=None, settle_s=1.0):
    """Names the board's own firmware cannot provide. Asks the board.

    The board is the only thing that knows what was flashed into it. The
    repository does not, and neither does anything else here.
    """
    try:
        import serial
    except ImportError:
        # An empty list reads as "nothing is missing", which is not what
        # this knows. It cannot refuse -- the answer is advisory and only
        # the board has it -- so at least it says the check did not happen.
        print("!! pyserial is not installed, so the board cannot be asked "
              "which names its firmware has; skipping that check")
        return []
    by_module = {}
    for mod, name in pairs:
        by_module.setdefault(mod, []).append(name)
    try:
        handle = serial.Serial(resolve_port(port), 115200, timeout=0.5)
    except Exception:
        return []
    missing = []
    try:
        for _ in range(3):
            handle.write(b"\x03")
            time.sleep(0.3)
        time.sleep(settle_s)
        handle.read(4000)
        for mod, names in sorted(by_module.items()):
            line = "from %s import %s\r\n" % (mod, ", ".join(sorted(set(names))))
            handle.write(line.encode())
            handle.flush()
            time.sleep(0.6)
            reply = handle.read(4000).decode("utf-8", "replace")
            if "Error" in reply:
                said = [ln.strip() for ln in reply.split("\n")
                        if "Error" in ln]
                missing.append((mod, sorted(set(names)),
                                said[-1] if said else reply.strip()))
    except Exception:
        return []
    finally:
        try:
            handle.write(b"\x04")      # leave it running again
            handle.close()
        except Exception:
            pass
    return missing


OWNED_DIRS = ("profiles",)


def stale(dest):
    """Files under an owned directory that the repository no longer has."""
    gone = []
    have = set(rel for _full, rel in files())
    for owned in OWNED_DIRS:
        there = os.path.join(dest, owned)
        if not os.path.isdir(there):
            continue
        for n in sorted(os.listdir(there)):
            rel = owned + "/" + n
            if rel not in have and not n.startswith("."):
                gone.append(rel)
    return gone


STATES = ("idle", "preheat", "running", "cooldown", "report", "fault")


def resolve_port(port=None):
    """Find the PyPortal by its stable by-id name.

    /dev/ttyACM0 is not stable: a hard reset moved the board to ttyACM1 and
    every tool that had the number baked in stopped working at once. The
    by-id symlink is tied to the board's serial number instead.
    """
    if port:
        return port
    import glob
    found = sorted(glob.glob("/dev/serial/by-id/*PyPortal*"))
    return found[0] if found else "/dev/ttyACM0"


def running_check(dest, port=None, listen_s=6.0):
    """Ask the DEVICE whether it is mid-run, and refuse to deploy if it is.

    The firmware prints a CSV line every control step whose second field is
    the run state, so listening for a few seconds is a direct answer rather
    than an inference.

    This exists because a file-existence check was not enough. Deploying
    rewrites code.py, which soft-reboots the board: doing that during a
    profile aborts the run. It happened -- twice I said I would not deploy
    mid-run and then did, once into a run that was already at 160 C. Relying
    on remembering is what failed, so the check is mechanical now.

    A device that says nothing is treated as unknown, not as idle.
    """
    try:
        import serial
    except ImportError:
        # NOT "cannot check, so the caller decides": main() reads a None as
        # "nothing is running" and deploys. A host without pyserial cannot
        # see the telemetry at all, which is the definition of unknown, and
        # unknown fails closed here like every other branch. --force is the
        # way past it, deliberately and loudly.
        return ("pyserial is not installed here -- cannot confirm the oven "
                "is idle")
    busy = ("running", "preheat", "cooldown")
    port = resolve_port(port)
    try:
        with serial.Serial(port, 115200, timeout=0.5) as s:
            buf = ""
            end = time.monotonic() + listen_s
            seen = None
            while time.monotonic() < end:
                buf += s.read(512).decode("utf-8", "replace")
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    parts = line.strip().split(",")
                    # Keyed on the state name, NOT on len(parts): this
                    # check was written against a 7-field row, then cpu_c was
                    # added and it silently matched nothing ever again. It
                    # failed closed, so nothing burned -- but a guard that
                    # always says "cannot confirm" is a guard you learn to
                    # bypass, which is how it would have killed a run.
                    if len(parts) >= 6 and parts[1] in STATES:
                        seen = parts[1]
            if seen is None:
                return ("no telemetry from %s in %.0f s -- cannot confirm the "
                        "oven is idle" % (port, listen_s))
            if seen in busy:
                return "the oven is %s; deploying would abort it" % seen
            return None
    except Exception as e:
        return "could not read %s (%r) -- cannot confirm the oven is idle" % (
            port, e)



def set_boot_mode(mode_byte, port=None, wait_s=30.0):
    """Record who owns CIRCUITPY on the next boot, and hard-reset into it.

    In standalone mode the oven has write access and the host's volume is
    read-only, so a deploy simply cannot write. That is the correct state
    for the oven to be in when it is running on its own -- it is how it
    records a run -- but it is useless for programming.

    Rather than leave someone staring at "Read-only file system", this sets
    the boot mode over the serial console and hard-resets the board. Serial
    is always available when a cable is attached, which is exactly when a
    deploy is happening. Two lock-outs were rescued by hand this way before
    it was automated.
    """
    try:
        import serial
    except ImportError:
        return "pyserial is not installed, so the volume cannot be reclaimed"
    port = resolve_port(port)
    script = (
        "import microcontroller\r\n"
        "microcontroller.nvm[0:2] = bytearray((0x7E, 0x%02X))\r\n"
        "import microcontroller; microcontroller.reset()\r\n" % mode_byte
    )
    # Opening the port often fails with EIO on the first try, especially
    # just after the board has re-enumerated. Every manual recovery needed
    # two or three attempts, so this does the same rather than reporting a
    # wall on the first refusal.
    handle = None
    last = None
    for attempt in range(4):
        try:
            handle = serial.Serial(port, 115200, timeout=0.5)
            break
        except Exception as e:
            last = e
            time.sleep(3)
    if handle is None:
        return "could not reach %s after 4 attempts (%r)" % (port, last)
    lines = script.strip().split("\r\n")
    try:
        time.sleep(1.0)
        for _ in range(3):
            handle.write(b"\x03")
            time.sleep(0.4)
        handle.read(800)
        for line in lines[:-1]:
            handle.write((line + "\r\n").encode())
            time.sleep(0.3)
    except Exception as e:
        return "could not set the mode over %s (%r)" % (port, e)
    try:
        # The last line is the reset, and it takes the port with it. The
        # write, the flush or the close then raises EIO -- reliably, on this
        # board -- and treating that as a failure meant reporting that the
        # boot mode could not be set at the exact moment it had been. The
        # nvm write is the line before, and it has already been acked.
        handle.write((lines[-1] + "\r\n").encode())
        handle.flush()
    except Exception:
        pass
    finally:
        try:
            handle.close()
        except Exception:
            pass
    # The board reboots and re-enumerates.
    time.sleep(wait_s)
    return None


def claim_volume_for_the_host(port=None, mount=None, wait_s=30.0):
    """Take CIRCUITPY back from the oven so a deploy can write to it.

    In standalone mode the oven has write access and the host's volume is
    read-only, so a deploy simply cannot write. That is the correct state
    for the oven to be in when it is running on its own -- it is how it
    records a run -- but it is useless for programming.

    Rather than leave someone staring at "Read-only file system", this sets
    the boot mode over the serial console and hard-resets the board. Serial
    is always available when a cable is attached, which is exactly when a
    deploy is happening. Two lock-outs were rescued by hand this way before
    it was automated.
    """
    return set_boot_mode(HOST_MODE, port=port, wait_s=wait_s)


def mounted_circuitpy():
    """Every path this host has CIRCUITPY mounted at, writable or not.

    Handing the volume back while the host still holds it mounted read-write
    is how a filesystem gets two writers, so this is a refusal, not a
    warning. Identified by boot_out.txt rather than by label, because the
    label lives on the device and the mount table only records the source.
    """
    out = []
    try:
        with open("/proc/mounts") as f:
            rows = f.read().splitlines()
    except Exception:
        return out
    for row in rows:
        parts = row.split()
        if len(parts) < 3 or parts[2] not in ("vfat", "msdos", "exfat"):
            continue
        point = parts[1].replace("\\040", " ")
        if os.path.exists(os.path.join(point, "boot_out.txt")):
            out.append(point)
    return out


def set_clock_from_this_host(port=None, settle_s=12.0):
    """Tell the board what time it is, over the console.

    A board that has just been reflashed usually cannot join the network
    for a minute or two, and the clock is what dates a run log. Runs 0020
    to 0022 are permanently undated because they were started in that
    window. The host knows the time; this hands it over. Best effort: a
    failure here costs a date, not a run.
    """
    try:
        import serial
    except ImportError:
        return None
    port = resolve_port(port)
    deadline = time.monotonic() + settle_s
    while time.monotonic() < deadline and not os.path.exists(port):
        time.sleep(0.5)
    try:
        with serial.Serial(port, 115200, timeout=0.5) as s:
            time.sleep(1.0)
            s.reset_input_buffer()
            s.write(b"CLOCK %d\r\n" % int(time.time()))
            s.flush()
            end = time.monotonic() + 6.0
            buf = ""
            while time.monotonic() < end:
                buf += s.read(512).decode("utf-8", "replace")
                if "# clock set from the host" in buf:
                    return "clock set from this host"
                if "# clock: refused" in buf:
                    return "the board refused the clock"
    except Exception as e:
        return "could not set the clock: %r" % e
    return "the board did not acknowledge the clock"


def hand_volume_back_to_the_oven(port=None):
    """Give CIRCUITPY to the oven, so it can record its next run.

    The obvious way -- unplug the cable -- takes two power cycles, because
    the mode is recorded a boot late by design: the first boot after the
    cable comes out still uses the mode the previous boot wrote. Setting it
    here means one reset, with the cable still attached, which is also the
    only way to watch the result on the console.
    """
    held = mounted_circuitpy()
    if held:
        print("!! CIRCUITPY is still mounted at %s" % ", ".join(held))
        print("   Handing it to the oven while this host holds it mounted")
        print("   gives the volume two writers. Unmount first:")
        for point in held:
            print("     sudo umount %s" % point)
        return 1
    problem = set_boot_mode(STANDALONE_MODE, port=port)
    if problem:
        print("!! could not set the boot mode: %s" % problem)
        return 1
    stamp = set_clock_from_this_host(port=port)
    if stamp:
        print(".. %s" % stamp)
    print(".. the oven owns CIRCUITPY again and can record its next run.")
    print("   It stays that way across reboots, cable in or out, until a")
    print("   deploy takes the volume back.")
    return 0


# Libraries this firmware carries frozen in flash. A copy of any of these on
# CIRCUITPY is loaded into RAM instead of executed from flash, for no
# benefit -- and the cost is not small. Measured on this board: importing
# adafruit_esp32spi cost 16064 bytes from a .mpy on the filesystem and 16
# bytes frozen, and a whole connected WiFi session went from 22592 bytes to
# 1872. Idle free memory went from 29376 to 36032 simply by moving them out
# of the way.
#
# They arrive by accident: installing the Adafruit bundle drops them in.
FROZEN_IN_FIRMWARE = (
    "adafruit_display_text",
    "adafruit_esp32spi",
    "adafruit_bus_device",
    "adafruit_portalbase",
    "adafruit_requests.mpy",
    "adafruit_requests.py",
    "neopixel.mpy",
    "neopixel.py",
)


def shadowing_frozen_libraries(dest):
    """Names on the volume that shadow something already frozen in flash."""
    return [n for n in FROZEN_IN_FIRMWARE
            if os.path.exists(os.path.join(dest, n))]


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    if "--standalone" in argv:
        return hand_volume_back_to_the_oven()
    dest = argv[1]
    dry = "--dry-run" in argv

    if not os.path.isdir(dest):
        print("!! %s is not mounted" % dest)
        return 1
    # A mount left pointing at a stale device node reads as an EMPTY
    # DIRECTORY. The board re-enumerates across hard resets -- sda to sdb and
    # back -- so a deploy can report success while writing nowhere near the
    # device. Refuse rather than write into the void.
    if not os.listdir(dest):
        print("!! %s is empty. The volume is probably mounted from a stale" % dest)
        print("   device node. Remount by label:")
        print("     sudo umount %s && sudo mount -o ro $(blkid -L CIRCUITPY) %s"
              % (dest, dest))
        return 1
    if not os.path.exists(os.path.join(dest, "boot_out.txt")):
        print("!! %s has no boot_out.txt -- this does not look like a "
              "CIRCUITPY volume" % dest)
        return 1
    if not dry and not os.access(dest, os.W_OK):
        # Most likely the oven owns the filesystem, which is correct when it
        # is running standalone and useless for programming. Take it back
        # over serial rather than reporting a wall.
        print(".. %s is read-only; the oven probably owns it. Reclaiming "
              "over serial and resetting the board." % dest)
        problem = claim_volume_for_the_host()
        if problem:
            print("!! could not reclaim the volume: %s" % problem)
            print("   the oven holds the filesystem while it is standalone. "
                  "Set it back by hand over the REPL:")
            print("     import microcontroller")
            print("     microcontroller.nvm[0:2] = bytearray((0x7E, 0xA5))")
            print("     microcontroller.reset()")
            return 1
        print(".. remount the volume and run this again:")
        print("     sudo umount %s; sudo mount -o rw,uid=$(id -u) "
              "$(blkid -L CIRCUITPY) %s" % (dest, dest))
        return 1

    shadowed = shadowing_frozen_libraries(dest)
    if shadowed:
        print("!! %s carries copies of libraries this firmware already has"
              % dest)
        print("   frozen in flash. A copy on the filesystem SHADOWS the")
        print("   frozen one and is loaded into RAM instead:")
        for name in shadowed:
            print("     %s" % name)
        print("   Measured: the whole connected WiFi stack costs 1872 bytes")
        print("   frozen and 22592 bytes shadowed. Move them aside:")
        print("     mkdir -p %s/.shadowed && mv %s/{%s} %s/.shadowed/"
              % (dest, dest, ",".join(shadowed), dest))
        if "--force" not in argv:
            return 1

    blocked = running_check(dest)
    if blocked and "--force" not in argv:
        print("!! refusing to deploy: %s" % blocked)
        print("   deploying rewrites code.py, which soft-reboots the board and")
        print("   aborts whatever it was doing. Wait, or pass --force.")
        return 1
    if blocked:
        print("!! WARNING deploying anyway despite: %s" % blocked)

    # When the oven package is frozen into the firmware there must be no
    # copy on the volume: a filesystem copy shadows the frozen one and puts
    # ~48 kB of bytecode back into a 256 kB RAM. Deploying it would silently
    # undo the flash, and everything would still work -- just with a third
    # of the memory.
    frozen_build = not os.path.isdir(os.path.join(dest, "oven"))
    planned = [(src, rel) for src, rel in files()
               if not (frozen_build and rel.startswith("oven/"))]
    if frozen_build:
        skipped = len(list(files())) - len(planned)
        print(".. this board runs a frozen build: skipping %d file(s) under"
              % skipped)
        print("   oven/. Changes to them need a rebuild and a reflash, not a")
        print("   deploy -- see docs/frozen-build.md.")
        gaps = missing_on_board(frozen_imports(os.path.join(SRC, "code.py")))
        if gaps:
            print("!! this code.py imports names the flashed firmware does "
                  "not have:")
            for mod, names, err in gaps:
                print("   from %s import %s" % (mod, ", ".join(names)))
                print("     board says: %s" % err)
            print("   Deploying it would leave the board unable to boot.")
            print("   Rebuild and reflash first: tools/release.py --flash")
            return 1

    if os.path.exists(CHARACTERISATION):
        planned.append((CHARACTERISATION, "characterisation.json"))

    changed = []
    for src, rel in planned:
        dst = os.path.join(dest, rel)
        if not os.path.exists(dst) or digest(src) != digest(dst):
            changed.append((src, rel))

    orphans = stale(dest)
    print("  %d files, %d changed" % (len(planned), len(changed)))
    for _, rel in changed:
        print("    %s" % rel)
    for rel in orphans:
        print("    %s (no longer in the repository -- will be removed)" % rel)
    if dry:
        print("  (dry run, nothing written)")
        return 0
    if not changed and not orphans:
        print("  nothing to do")
        return 0

    for rel in orphans:
        kept = archive_before_removing(dest, rel)
        if kept is False:
            return 1
        try:
            os.remove(os.path.join(dest, rel))
        except OSError as e:
            print("!! could not remove %s (%r)" % (rel, e))
            return 1
        if kept:
            print("    kept a copy at %s" % kept)

    for src, rel in changed:
        dst = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)

    bad = [rel for src, rel in changed
           if digest(src) != digest(os.path.join(dest, rel))]
    if bad:
        print("!! verification failed for: %s" % ", ".join(bad))
        return 1
    print("  deployed and verified; the board will auto-reload")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
