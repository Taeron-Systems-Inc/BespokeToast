# Bench notes for agents

## The oven's USB link: use the controllable hub, not a person

The PyPortal is plugged into a **Plugable USBC-HUB7BC** on vampire-3, and that
hub can switch each socket's power from the host. If the board stops
enumerating (for example after a reset, or stuck in PORTALBOOT), power-cycle
its socket yourself instead of asking someone to replug it.

- How to do it: read `/srv/repo/skillz/plugable-usbc-hub7bc/SKILL.md` first.
  It has the socket map, udev rules, commands, timings and safety rules.
- Sockets on vampire-3 (checked 2026-12-08): the PyPortal is on **socket 7**
  (chip A port 4, sysfs `1-4.1.4`). Its 5 V power and data go through a FNIRSI
  FNB58 meter. The FNB58's own PC-data cable is on **socket 2** (`1-4.1.3.2`,
  serial 0AEA6FC374F1). Chip A is `1-4.1` (USB3 twin `2-3.1`) and chip B is
  `1-4.1.3` (`2-3.1.3`).
- vampire-3 runs Linux 5.15, which has no per-port `disable` files, so
  switching goes through libusb (uhubctl or pyusb hub-class requests).
  That's fine for the PyPortal because it is a USB2 device. You need write
  access to the hub's `/dev/bus/usb` nodes, which comes from udev rule
  `52-usb-hub-power.rules` (see the skill). Check with
  `ls -l /dev/bus/usb/001/*`: the hub nodes should be group `plugdev`.
- Never switch chip A port 3. It feeds sockets 1 to 4, including the FNB58.
- Cutting socket 7 cold-boots the oven controller. Do not do it during a run
  while the element has mains power.
