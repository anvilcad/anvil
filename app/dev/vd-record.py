#!/usr/bin/env python3
"""Record a use-computer virtual desktop with GNOME Shell's own screencaster.

GNOME stops a screencast when the D-Bus client that started it disconnects,
so this process holds the connection: start, then wait until it receives
SIGINT/SIGTERM (or --seconds elapse), then stop cleanly so the file is
finalised.

  dev/vd-record.py OUT.mp4 [--vd anvil] [--fps 15] [--seconds N]
"""
import argparse, os, signal, sys
import gi, warnings
warnings.filterwarnings('ignore', category=DeprecationWarning)
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--vd", default="anvil")
ap.add_argument("--fps", type=int, default=15)
ap.add_argument("--seconds", type=float, default=0)
a = ap.parse_args()

env = {}
with open(os.path.expanduser(f"~/.local/state/use-computer/desktops/{a.vd}.env")) as f:
    for line in f:
        if "=" in line:
            k, v = line.strip().split("=", 1)
            env[k] = v
addr = env["DBUS_SESSION_BUS_ADDRESS"]
bus = Gio.DBusConnection.new_for_address_sync(addr, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
proxy = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None, "org.gnome.Shell.Screencast", "/org/gnome/Shell/Screencast", "org.gnome.Shell.Screencast", None)
opts = {"framerate": GLib.Variant("i", a.fps), "draw-cursor": GLib.Variant("b", True)}
# GNOME appends the container extension itself
base = os.path.splitext(os.path.abspath(a.out))[0]
ok, path = proxy.call_sync("Screencast", GLib.Variant("(sa{sv})", (base, opts)), Gio.DBusCallFlags.NONE, -1, None).unpack()
if not ok:
    sys.exit("screencast refused to start")
print(f"recording {path}", flush=True)

loop = GLib.MainLoop()
def stop(*_):
    proxy.call_sync("StopScreencast", None, Gio.DBusCallFlags.NONE, -1, None)
    print(f"stopped {path}", flush=True)
    loop.quit()
    return False
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, stop)
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
if a.seconds:
    GLib.timeout_add(int(a.seconds * 1000), stop)
loop.run()
