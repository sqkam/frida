#!/usr/bin/env python3
"""Install a JS Interceptor callback on a kernel function via Frida Barebone.

Example:
  python3 hook-kernel-demo.py --device 192.168.1.50:5555 \
      --symbol __arm64_sys_newfstatat --trigger 'ls /'

Requires:
  pip install frida==17.32.3
  adb, root shell on the device, loaded frida-agent kernel module, and a
  running frida-server with --device barebone on 127.0.0.1:27042.
"""
import argparse
import re
import signal
import subprocess
import sys
import time

import frida

ADB = "adb"


def adb(serial, *args, input_data=None, timeout=15, check=False):
    return subprocess.run(
        [ADB, "-s", serial, *args],
        input=input_data,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
    )


def su(serial, command, timeout=15):
    return adb(serial, "shell", f'su -c "{command}"', timeout=timeout)


def get_kptr_restrict(serial):
    r = su(serial, "cat /proc/sys/kernel/kptr_restrict")
    try:
        return r.stdout.strip().splitlines()[-1]
    except Exception:
        return "2"


def set_kptr_restrict(serial, value):
    su(serial, f"echo {value} > /proc/sys/kernel/kptr_restrict")


def resolve_symbol(serial, symbol):
    if not re.fullmatch(r"[A-Za-z0-9_.$]+", symbol):
        raise ValueError(f"unsafe symbol name: {symbol!r}")
    old = get_kptr_restrict(serial)
    set_kptr_restrict(serial, "0")
    try:
        r = su(serial, f'grep -w "{symbol}" /proc/kallsyms | head -1')
        line = next((x for x in r.stdout.splitlines() if x.strip()), "")
        parts = line.split()
        if len(parts) < 3 or not re.fullmatch(r"[0-9a-fA-F]{8,16}", parts[0]):
            raise RuntimeError(f"symbol {symbol!r} not found in /proc/kallsyms (got {line!r})")
        addr = int(parts[0], 16)
        if addr == 0:
            raise RuntimeError("kallsyms returned a zero address; try a different kptr_restrict method")
        return addr, old
    finally:
        # Must restore even if the lookup failed.
        set_kptr_restrict(serial, old)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--device", required=True, help="adb serial, e.g. 192.168.1.50:5555")
    p.add_argument("--host", default="127.0.0.1:27042", help="frida-server address after adb forward")
    p.add_argument("--symbol", default="__arm64_sys_newfstatat", help="kernel symbol to hook")
    p.add_argument("--trigger", default="ls /", help="command run on device after hook load")
    p.add_argument("--timeout", type=float, default=20.0)
    args = p.parse_args()

    def alarm(signum, frame):
        print("timed out", file=sys.stderr)
        sys.exit(2)
    signal.signal(signal.SIGALRM, alarm)
    signal.alarm(int(args.timeout))

    addr, old = resolve_symbol(args.device, args.symbol)
    print(f"hook {args.symbol} @ 0x{addr:x} (kptr_restrict restored to {old})")

    adb(args.device, "forward", "tcp:27042", "tcp:27042", timeout=10, check=True)
    dev = frida.get_device_manager().add_remote_device(args.host)
    session = dev.attach(0)
    msgs = []

    def on_message(message, data):
        print("MSG:", message)
        msgs.append(message)

    js = f"""
    var target = ptr('0x{addr:x}');
    var count = 0;
    Interceptor.attach(target, {{
      onEnter: function(args) {{
        count++;
        if (count <= 5) send({{kind: 'hit', symbol: {args.symbol!r}, n: count}});
      }}
    }});
    send({{kind: 'installed', address: target.toString()}});
    """
    script = session.create_script(js)
    script.on("message", on_message)
    try:
        script.load()
        print("script loaded; triggering:", args.trigger)
        time.sleep(0.3)
        adb(args.device, "shell", args.trigger, timeout=10)
        time.sleep(1.0)
    finally:
        session.detach()
    print(f"received {len(msgs)} JS message(s)")
    if not any(isinstance(m, dict) and m.get("payload", {}).get("kind") == "hit" for m in msgs):
        print("no hook hit observed", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
