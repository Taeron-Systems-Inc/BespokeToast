# Bench notes for agents

## The oven's USB link: use the controllable hub, not a person

The PyPortal is plugged into a **Plugable USBC-HUB7BC** on vampire-3, and that
hub can switch each socket's power from the host. If the board stops
enumerating (for example after a reset, or stuck in PORTALBOOT), power-cycle
its socket yourself instead of asking someone to replug it.

- How to do it: read `/srv/repo/skillz/plugable-usbc-hub7bc/SKILL.md` first.
  It has the socket map, udev rules, commands, timings and safety rules.
- Sockets on vampire-3 (checked 2026-12-10): the PyPortal is on **socket 6**
  (chip A port 1, sysfs `1-4.1.1`), plugged in directly. Until 2026-12-10 it
  was on socket 7 through a FNIRSI FNB58 meter, but that path stopped carrying
  data: the board, and even its bootloader, failed to enumerate there. If the
  meter goes back inline, check that the board enumerates through it before
  relying on it. The FNB58's own PC-data cable is on **socket 2**
  (`1-4.1.3.2`, serial 0AEA6FC374F1). Chip A is `1-4.1` (USB3 twin `2-3.1`) and chip B is
  `1-4.1.3` (`2-3.1.3`).
- vampire-3 runs Linux 5.15, which has no per-port `disable` files, so
  switching goes through libusb (uhubctl or pyusb hub-class requests).
  That's fine for the PyPortal because it is a USB2 device. You need write
  access to the hub's `/dev/bus/usb` nodes, which comes from udev rule
  `52-usb-hub-power.rules` (see the skill). Check with
  `ls -l /dev/bus/usb/001/*`: the hub nodes should be group `plugdev`.
- Never switch chip A port 3. It feeds sockets 1 to 4, including the FNB58.
- Only the Plugable cuts real power. vampire-3's own root ports report no
  power switching. Its onboard Realtek hub (`1-4`, 0bda:5420) accepts a
  port-power-off, but VBUS stays up, so it only drops the data link (measured
  with the FNB58, 2026-12-10). Its port 1 is the Plugable's uplink.
- Cutting the PyPortal's socket cold-boots the oven controller. Do not do it during a run
  while the element has mains power.
