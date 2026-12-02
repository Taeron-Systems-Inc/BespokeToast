#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the firmware with oven/ frozen in, and flash it.

Editing anything under firmware/oven/ no longer takes effect by deploying:
a frozen build executes that code from flash, and a copy on CIRCUITPY would
shadow it and put ~48 kB of bytecode back into a 256 kB RAM. So the loop for
those files is build, flash, verify -- and it needs to be one command, or it
will be skipped and someone will wonder why their change did nothing.

    python3 tools/release.py --check     what would happen, touching nothing
    python3 tools/release.py --build     build on the build host only
    python3 tools/release.py --flash     build, then flash and verify
    python3 tools/release.py --flash --write
                                        ... and write the image too, without
                                        stopping for a human to confirm it
    python3 tools/release.py --rollback  reflash the image before the last one

See docs/frozen-build.md for how the build host was set up and why the
-Werror patch is needed.
"""

import os
import subprocess
import sys
import time

# No default. This used to fall back to one bench's build host, which is
# wrong the moment the repository is used anywhere else: the address either
# does not exist or belongs to somebody else, and the failure reads as
# "cannot reach the build host" rather than "you have not said which host".
HOST = os.environ.get("TOASTER_BUILD_HOST")
REMOTE_TOP = "~/build/circuitpython"
REMOTE_FROZEN = REMOTE_TOP + "/frozen/BespokeToast/oven"
REMOTE_UF2 = REMOTE_TOP + "/ports/atmel-samd/build-pyportal/firmware.uf2"
TOOLCHAIN = "~/toolchains/arm-gnu-toolchain-13.2.Rel1-x86_64-arm-none-eabi/bin"

IMAGES = os.path.expanduser("~/.bespoketoast/images")
CURRENT = "current.uf2"
PREVIOUS = "previous.uf2"
# code.py is not frozen, so it does not travel with the image. Rolling the
# firmware back without it leaves a code.py calling into a firmware that no
# longer has what it calls: the board boots, and the page is dead. Found by
# rolling a real board back and watching the page stop answering.
CURRENT_CODE = "current-code.py"
PREVIOUS_CODE = "previous-code.py"
STAGED_CODE = "staged-rollback-code.py"

HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL_OVEN = os.path.join(HERE, "..", "firmware", "oven")
MOUNT = os.environ.get("TOASTER_MOUNT", "/mnt/circuitpy")
BOOTLOADER_LABEL = "PORTALBOOT"


def run(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def ssh(command):
    return run("ssh -o BatchMode=yes %s %s" % (HOST, quote(command)))


def quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def reachable():
    return ssh("echo ok").stdout.strip() == "ok"


def sync_sources():
    """Push oven/ to the build host. tar rather than rsync: not installed."""
    proc = subprocess.Popen(
        "tar czf - -C %s oven | ssh -o BatchMode=yes %s %s"
        % (os.path.join(HERE, "..", "firmware"), HOST,
           quote("mkdir -p %s/.. && cd %s/.. && rm -rf oven && tar xzf -"
                 % (REMOTE_FROZEN, REMOTE_FROZEN))),
        shell=True)
    return proc.wait() == 0


def build():
    # The freeze manifest is generated once and make then treats it as up
    # to date, so a NEWLY ADDED module is silently left out while the build
    # reports success. That happened: oven/uploader.py was in the source
    # tree, absent from the image, and the firmware raised ImportError at
    # runtime. Removing the manifest and the compiled output forces both to
    # be regenerated from whatever is actually there now.
    return ssh(
        "export PATH=$HOME/.local/bin:%s:$PATH && cd %s/ports/atmel-samd && "
        "rm -rf build-pyportal/manifest.py build-pyportal/frozen_mpy "
        "build-pyportal/frozen_content.c && "
        "make -j$(nproc) BOARD=pyportal 2>&1 | tail -6" % (TOOLCHAIN, REMOTE_TOP))


def frozen_modules_match():
    """Every module in firmware/oven must be in the image. Verify, do not hope.

    A build that quietly omits a module produces a firmware that imports
    fine until the moment it needs the missing one.
    """
    local = sorted(n[:-3] for n in os.listdir(LOCAL_OVEN)
                   if n.endswith(".py"))
    listing = ssh("ls %s/ports/atmel-samd/build-pyportal/frozen_mpy/oven/*.mpy"
                  % REMOTE_TOP).stdout
    built = sorted(os.path.basename(p)[:-4]
                   for p in listing.split() if p.endswith(".mpy"))
    return local, built, [m for m in local if m not in built]


def fetch_uf2(into):
    return run("scp -o BatchMode=yes %s:%s %s" % (HOST, REMOTE_UF2, into))


def shadowing():
    """Files on the volume that would shadow the frozen build."""
    names = ["oven", "adafruit_display_text", "adafruit_esp32spi",
             "adafruit_bus_device", "adafruit_portalbase",
             "adafruit_requests.mpy", "neopixel.mpy"]
    return [n for n in names if os.path.exists(os.path.join(MOUNT, n))]


def volume_mounted(path=None):
    """Whether MOUNT actually has a filesystem on it.

    os.path.ismount, not os.path.isdir: the mount point exists whether or
    not CIRCUITPY is mounted there, and shadowing() asking os.path.exists
    about an empty directory cannot tell "nothing is shadowing" from "I am
    not looking at the volume". It answered the first for years while doing
    the second -- on this bench CIRCUITPY does not auto-mount at all, so the
    check was vacuous every single time it printed reassurance.
    """
    return os.path.ismount(path or MOUNT)


def enter_bootloader():
    """Ask the board to reboot into UF2. No physical access needed, which
    matters: the USB port is behind a panel held by two screws.

    Escalates only for this step. The build talks to the build host over
    ssh as the invoking user, and the serial port needs root here -- running
    the whole tool under sudo breaks the first to fix the second.
    """
    program = (
        "import glob, sys, time\n"
        "try:\n"
        "    import serial\n"
        "except ImportError:\n"
        "    print('NO_PYSERIAL'); sys.exit(1)\n"
        "ports = sorted(glob.glob('/dev/serial/by-id/*PyPortal*'))\n"
        "if not ports:\n"
        "    print('NO_PORT'); sys.exit(1)\n"
        "s = serial.Serial(ports[0], 115200, timeout=0.5)\n"
        "time.sleep(0.5)\n"
        "for _ in range(3):\n"
        "    s.write(b'\\x03'); time.sleep(0.4)\n"
        "s.read(800)\n"
        "s.write(b'import microcontroller\\r\\n'); time.sleep(0.4)\n"
        "s.write(b'microcontroller.on_next_reset("
        "microcontroller.RunMode.BOOTLOADER)\\r\\n'); time.sleep(0.8)\n"
        "s.write(b'microcontroller.reset()\\r\\n'); s.flush()\n"
        "time.sleep(2); s.close(); print('OK')\n"
    )
    result = run("sudo python3 -c %s" % quote(program))
    out = (result.stdout or "") + (result.stderr or "")
    if "OK" in out:
        return None
    if "NO_PYSERIAL" in out:
        return "pyserial is not installed for root"
    if "NO_PORT" in out:
        return "no PyPortal serial port found"
    return "could not put the board into its bootloader: %s" % out.strip()[-200:]


def wait_for_bootloader(timeout=45):
    path = "/dev/disk/by-label/" + BOOTLOADER_LABEL
    end = time.time() + timeout
    while time.time() < end:
        if os.path.exists(path):
            return True
        time.sleep(1)
    return False


def write_image(uf2, mount="/mnt/portalboot"):
    """Mount the bootloader volume and copy the image onto it.

    Escalates for the same reason enter_bootloader does and no further:
    mounting one labelled volume and copying one file onto it.

    No unmount afterwards. The board reboots the instant the copy lands,
    which takes the volume with it; umount would be racing a device that has
    already gone.

    That does leave the mount point occupied by a device that no longer
    exists, which the next write would trip over -- mount refuses a busy
    point, and the failure reads as if the bootloader never appeared. So
    clear a stale mount on the way in, which is the only safe place to do
    it: by then the board is in its bootloader and anything still mounted
    here is from a previous write.
    """
    if os.path.ismount(mount):
        stale = run("sudo umount %s" % mount)
        if stale.returncode != 0 and os.path.ismount(mount):
            return ("%s is already mounted and would not release: %s"
                    % (mount, (stale.stderr or "").strip()[-200:]))
    result = run("sudo mount /dev/disk/by-label/%s %s"
                 % (BOOTLOADER_LABEL, mount))
    if result.returncode != 0:
        return ("could not mount %s: %s"
                % (BOOTLOADER_LABEL, (result.stderr or "").strip()[-200:]))
    result = run("sudo cp %s %s/" % (uf2, mount))
    if result.returncode != 0:
        return ("could not copy the image: %s"
                % (result.stderr or "").strip()[-200:])
    return None


def rotate_images(new_uf2, images=IMAGES):
    """Keep the image being replaced, so there is something to go back to.

    Two deep and no deeper. A ring of old firmware is a museum; what is
    actually wanted at two in the morning is the one that was working
    twenty minutes ago.

    This records flash order, not health -- it cannot know whether an
    image booted. That is the honest limit of doing it here, and it is
    still the difference between having the previous image and not.
    """
    import shutil
    if not os.path.isdir(images):
        os.makedirs(images)
    current = os.path.join(images, CURRENT)
    previous = os.path.join(images, PREVIOUS)
    kept = None
    if os.path.exists(current):
        shutil.copy2(current, previous)
        kept = previous
        old_code = os.path.join(images, CURRENT_CODE)
        if os.path.exists(old_code):
            shutil.copy2(old_code, os.path.join(images, PREVIOUS_CODE))
    shutil.copy2(new_uf2, current)
    code = os.path.join(HERE, "..", "firmware", "code.py")
    if os.path.exists(code):
        shutil.copy2(code, os.path.join(images, CURRENT_CODE))
    return (current, kept)


def rollback_image(images=IMAGES):
    """The image to go back to, or None if nothing has been replaced yet."""
    previous = os.path.join(images, PREVIOUS)
    return previous if os.path.exists(previous) else None


STAGED = "staged-rollback.uf2"


def stage_rollback(images=IMAGES):
    """Put the image to flash somewhere the swap cannot move it.

    The first version printed the path of previous.uf2 and then swapped
    the two files, so by the time anyone read the message that path held
    the image they were rolling back FROM. It flashed forward and looked
    like it had worked -- the exact no-op this was supposed to prevent,
    and it took flashing a real board to see it.

    So the image is copied to a third name that the rotation never
    touches, and the swap happens straight afterwards. What is printed and
    what is flashed cannot drift apart.
    """
    import shutil
    previous = os.path.join(images, PREVIOUS)
    if not os.path.exists(previous):
        return None
    staged = os.path.join(images, STAGED)
    shutil.copy2(previous, staged)
    code = os.path.join(images, PREVIOUS_CODE)
    staged_code = os.path.join(images, STAGED_CODE)
    if os.path.exists(code):
        shutil.copy2(code, staged_code)
    elif os.path.exists(staged_code):
        os.remove(staged_code)
    swap_images(images)
    return staged


def swap_images(images=IMAGES):
    """After a rollback the two have changed places, so rolling back again
    returns to where you were rather than doing nothing."""
    import shutil
    current = os.path.join(images, CURRENT)
    previous = os.path.join(images, PREVIOUS)
    if not (os.path.exists(current) and os.path.exists(previous)):
        return False
    spare = os.path.join(images, "swap.tmp")
    shutil.move(current, spare)
    shutil.move(previous, current)
    shutil.move(spare, previous)
    a = os.path.join(images, CURRENT_CODE)
    b = os.path.join(images, PREVIOUS_CODE)
    if os.path.exists(a) and os.path.exists(b):
        shutil.move(a, spare)
        shutil.move(b, a)
        shutil.move(spare, b)
    return True


def main(argv):
    mode = argv[1] if len(argv) > 1 else "--check"
    if mode not in ("--check", "--build", "--flash", "--rollback"):
        print(__doc__)
        return 2
    extra = [a for a in argv[2:] if a != "--write"]
    if extra:
        print("unrecognised: %s" % " ".join(extra))
        print(__doc__)
        return 2
    write = "--write" in argv[2:]

    if mode == "--rollback":
        image = rollback_image()
        if image is None:
            print("!! nothing to roll back to. An image is kept only when it")
            print("   is replaced, so the first flash after this change has")
            print("   nothing behind it. %s" % IMAGES)
            return 1
        print("rolling back to the image this board ran before the last flash")
        print("  %s (%d bytes)" % (image, os.path.getsize(image)))
        problem = enter_bootloader()
        if problem:
            print("!! %s" % problem)
            return 1
        if not wait_for_bootloader():
            print("!! %s did not appear. Double-tapping reset also gets there,"
                  % BOOTLOADER_LABEL)
            print("   which means opening the panel.")
            return 1
        staged = stage_rollback()
        print("bootloader is up; copy the image onto it and the board reboots:")
        print("  sudo mount /dev/disk/by-label/%s /mnt/portalboot"
              % BOOTLOADER_LABEL)
        print("  sudo cp %s /mnt/portalboot/" % staged)
        staged_code = os.path.join(IMAGES, STAGED_CODE)
        if os.path.exists(staged_code):
            print("then put back the code.py that matches it, or the board")
            print("boots and the page is dead:")
            print("  sudo cp %s /mnt/circuitpy/code.py" % staged_code)
        else:
            print("!! no archived code.py for that image. If the page stops")
            print("   answering after this, that is why: deploy the matching")
            print("   revision from git.")
        print("(the two kept images have swapped, so running --rollback again")
        print(" returns to where you just were.)")
        return 0

    if not HOST:
        print("!! TOASTER_BUILD_HOST is not set, so there is no build host.")
        print("   The firmware is cross-compiled on another machine; set it")
        print("   to the account and address that builds it, for example:")
        print("     export TOASTER_BUILD_HOST=user@host")
        print("   See docs/frozen-build.md for what that machine needs.")
        return 1
    print("build host : %s" % HOST)
    if not reachable():
        print("!! cannot reach the build host over ssh")
        return 1
    print("             reachable")

    if not volume_mounted():
        print("volume     : nothing mounted at %s, so NOT CHECKED" % MOUNT)
        print("             A copy of oven/ on CIRCUITPY overrides the frozen")
        print("             build silently. To check, either mount it")
        print("               sudo mount -o ro /dev/disk/by-label/CIRCUITPY %s"
              % MOUNT)
        print("             or ask the board, which is the honest answer:")
        print("             sys.path is ['', '/', '.frozen', '/lib'], so an")
        print("             `oven` at / or /lib wins over the image.")
    else:
        shadows = shadowing()
        if shadows:
            print("!! %s carries files that shadow a frozen build: %s"
                  % (MOUNT, ", ".join(shadows)))
            print("   Everything would still work, on a third of the memory.")
            if mode == "--flash":
                return 1
        else:
            print("volume     : clean, nothing shadowing the frozen modules")

    if mode == "--check":
        print("nothing done. --build to build, --flash to build and flash.")
        return 0

    print("syncing oven/ to the build host")
    if not sync_sources():
        print("!! could not copy the sources")
        return 1

    print("building (this takes a couple of minutes)")
    result = build()
    print(result.stdout.strip() or result.stderr.strip())
    if "firmware.uf2" not in result.stdout:
        print("!! the build did not produce a uf2")
        return 1

    local, built, missing = frozen_modules_match()
    if missing:
        print("!! the image is missing %d of %d modules: %s"
              % (len(missing), len(local), ", ".join(missing)))
        print("   A firmware that omits a module imports fine until the")
        print("   moment it needs it. Not flashing this.")
        return 1
    print("frozen     : all %d modules present in the image" % len(local))

    if mode == "--build":
        return 0

    local = os.path.join("/tmp", "bespoketoast-firmware.uf2")
    if fetch_uf2(local).returncode != 0:
        print("!! could not fetch the built image")
        return 1
    print("fetched %s (%d bytes)" % (local, os.path.getsize(local)))

    print("asking the board to enter its bootloader")
    problem = enter_bootloader()
    if problem:
        print("!! %s" % problem)
        return 1
    if not wait_for_bootloader():
        print("!! %s did not appear. The bootloader can still be entered by"
              % BOOTLOADER_LABEL)
        print("   double-tapping reset, which means opening the panel.")
        return 1

    # The ring is rotated from here down, never above. It used to rotate
    # before the board had even been asked for its bootloader, so a run that
    # got no further than "PORTALBOOT did not appear" still rewrote it --
    # recording an image that was never written and pushing out the one the
    # board was actually running. It records what was sent to the board, so
    # nothing may be sent before it.
    def keep():
        current, kept = rotate_images(local)
        print("kept       : %s%s" % (current,
                                     "" if kept is None
                                     else "\n             previous image at "
                                     + kept))

    if write:
        problem = write_image(local)
        if problem:
            print("!! %s" % problem)
            print("   The image is still staged, and the board is still in")
            print("   its bootloader. These two finish it by hand:")
            print("  sudo mount /dev/disk/by-label/%s /mnt/portalboot"
                  % BOOTLOADER_LABEL)
            print("  sudo cp %s /mnt/portalboot/" % local)
            return 1
        print("wrote      : onto %s; the board reboots itself now"
              % BOOTLOADER_LABEL)
        keep()
        return 0

    keep()
    print("bootloader is up; copy the image onto it and the board reboots:")
    print("  sudo mount /dev/disk/by-label/%s /mnt/portalboot" % BOOTLOADER_LABEL)
    print("  sudo cp %s /mnt/portalboot/" % local)
    print("(left as a manual step: writing to a bootloader is the one thing")
    print(" here worth a human confirming. --write does it unattended.)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
