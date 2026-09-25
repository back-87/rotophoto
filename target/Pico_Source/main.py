import _thread
import builtins
import gc
import io
import os
import sys
import threading
import time
from machine import Pin, UART
import ubinascii as binascii
import uhashlib

uart = UART(0, baudrate=115200, tx=Pin(0), rx=Pin(1), rxbuf=4096)

_true_print = builtins.print
_io_lock = _thread.allocate_lock()
_app_module = None
_cmd_queue = []
_updating = False


def is_updating():
    return _updating


def reply(s):
    raw_payload = (s.strip() + "\n").encode("utf-8")
    with _io_lock:
        uart.write(raw_payload)


def smart_protocol_print(*args, **kwargs):
    """
    Routes protocol responses and U:LOG: lines directly through reply(),
    while keeping USB print thread-safe for Thonny debugging.
    """
    sep = kwargs.get("sep", " ")
    message = sep.join(str(arg) for arg in args).strip()

    if message.startswith("U:") or message.startswith("ERR:") or message == "OK":
        out = message
    else:
        out = f"U:LOG:{message}"

    with _io_lock:
        uart.write((out + "\n").encode("utf-8"))
        _true_print(out)


builtins.print = smart_protocol_print


def get_file_md5(filepath):
    """Standalone utility to safely hash files in small RAM chunks."""
    try:
        hasher = uhashlib.md5()
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(128)
                if not chunk:
                    break
                hasher.update(chunk)
        gc.collect()
        return binascii.hexlify(hasher.digest()).decode()
    except OSError:
        return None


def walk_and_stream(path=""):
    """
    Recursively crawls the physical flash storage directory manifests.
    Computes MD5 hashes for files and streams them securely up to the Pi.
    """
    try:
        for entry in os.ilistdir(path):
            item_name = entry[0]
            entry_type = entry[1]
            full_path = f"{path}/{item_name}" if path else item_name

            if entry_type == 0x4000:
                walk_and_stream(full_path)
            elif entry_type == 0x8000:
                if not full_path.endswith(".tmp") and full_path not in [
                    "main.py",
                    "boot.py",
                ]:
                    h = get_file_md5(full_path)
                    if h:
                        reply(f"U:HASH:{full_path}:{h}")

    except Exception as e:
        reply(f"U:LOG:[SCAN_ERROR] Failed to map directory frame {path}: {repr(e)}")


def ensure_dir_exists(filepath):
    """Recursively creates parent directories for a given relative filepath if they don't exist."""
    parts = filepath.split("/")
    if len(parts) == 1:
        return

    current_dir = ""
    for folder in parts[:-1]:
        if not folder:
            continue
        current_dir = f"{current_dir}/{folder}" if current_dir else folder
        try:
            os.mkdir(current_dir)
        except OSError as e:
            if e.errno != 17:
                raise e


class UpdaterState:
    def __init__(self):
        self.f = None
        self.name = ""
        self.size = 0
        self.expected = 0
        self.crc = 0

    def handle(self, parts):
        global _updating
        cmd = parts[1]

        if cmd == "BEGIN":
            if len(parts) < 4:
                return reply("ERR:args")
            name, size = parts[2], int(parts[3])
            if not name.endswith(".py") or name == "main.py":
                return reply("ERR:name")
            if self.f:
                self.f.close()

            _updating = True
            self.name, self.size = name, size
            try:
                ensure_dir_exists(name)
                self.f = open(name + ".tmp", "wb")
            except Exception as e:
                _updating = False
                return reply(f"ERR:mkdir:{repr(e)}")

            self.expected = 0
            self.crc = 0
            reply("OK")

        elif cmd == "SCAN":
            _updating = True
            try:
                reply("U:SCAN_START")
                print("starting scan")
                walk_and_stream()
                reply("U:SCAN_DONE")
            finally:
                _updating = False

        elif cmd == "DATA":
            if not self.f:
                return reply("ERR:nobegin")
            if len(parts) < 4:
                return reply("ERR:args")
            off = int(parts[2])
            if off < self.expected:
                return reply("OK")
            if off > self.expected:
                return reply("ERR:offset:%d" % self.expected)

            data = binascii.unhexlify(parts[3])
            self.f.write(data)
            self.expected += len(data)
            self.crc = binascii.crc32(data, self.crc) & 0xFFFFFFFF
            reply("OK")

        elif cmd == "END":
            if not self.f:
                _updating = False
                return reply("ERR:nobegin")
            if len(parts) < 3:
                _updating = False
                return reply("ERR:args")
            try:
                self.f.close()
                self.f = None
                tmp = self.name + ".tmp"
                if self.expected != self.size or self.crc != int(parts[2], 16):
                    os.remove(tmp)
                    return reply("ERR:verify")
                os.rename(tmp, self.name)
                reply("OK")
            finally:
                _updating = False

        elif cmd == "RESET":
            _updating = False
            reply("OK")
            time.sleep_ms(50)
            machine.reset()

        elif cmd == "HELLO":
            reply("OK")
            time.sleep_ms(50)


def pop_app_command():
    """Called by app.py on Core 1 to safely retrieve queued M: commands."""
    with _io_lock:
        if _cmd_queue:
            return _cmd_queue.pop(0)
    return None


def log_crash(prefix, exc):
    """Streams full traceback to both UART (Pi) and USB (Thonny)."""
    buf = io.StringIO()
    sys.print_exception(exc, buf)
    for line in buf.getvalue().splitlines():
        if line.strip():
            msg = f"U:LOG:[{prefix}] {line.strip()}"
            reply(msg)
            with _io_lock:
                _true_print(msg)


def app_bootstrap():
    """Runs app.run() on Core 1 using the module already imported on Core 0."""
    if _app_module is None:
        return
    try:
        _app_module.print = smart_protocol_print
        print("app is good")
        _app_module.run(smart_protocol_print, uart, pop_app_command, is_updating)
    except Exception as e:
        log_crash("APP_RUN_CRASH", e)
        time.sleep_ms(500)


# --- EXECUTION GATEWAY ---
time.sleep_ms(250)

reply("U:READY")
time.sleep_ms(50)

print("le bootstrap")
try:
    import app

    _app_module = app
except Exception as e:
    log_crash("APP_IMPORT_CRASH", e)

if _app_module is not None:
    thread = threading.Thread(target=app_bootstrap)
    thread.start()


def main():
    print("Listening at 115200 baud...")
    rx_buffer = b""
    state = UpdaterState()

    try:
        while True:
            if uart.any():
                rx_buffer += uart.read(uart.any())

                while b"\n" in rx_buffer:
                    raw_line, rx_buffer = rx_buffer.split(b"\n", 1)
                    line = raw_line.decode("utf-8", "replace").strip()

                    if not line:
                        continue

                    if "U:PING" in line:
                        uart.write(b"U:READY\n")
                    elif line.startswith("U:"):
                        parts = line.split(":", 3)
                        if len(parts) >= 2 and parts[1] in (
                            "BEGIN",
                            "DATA",
                            "END",
                            "RESET",
                            "SCAN",
                            "HELLO",
                        ):
                            try:
                                state.handle(parts)
                            except Exception as e:
                                reply("ERR:" + repr(e))
                    else:
                        with _io_lock:
                            _cmd_queue.append(line)

            time.sleep_ms(1)

    except KeyboardInterrupt:
        if _app_module is not None:
            _app_module.running = False
        time.sleep_ms(150)
        builtins.print = _true_print
        _true_print("\nExiting program cleanly for REPL.")


main()
