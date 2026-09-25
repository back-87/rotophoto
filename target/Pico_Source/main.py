import os, time, machine, threading
import ubinascii as binascii
import uhashlib
import json
import select
import sys, io
import gc
from machine import UART, Pin

uart = UART(0, baudrate=115200, tx=Pin(0), rx=Pin(1), rxbuf=4096)

import builtins


def walk_and_stream(path=""):
    """
    Recursively crawls the physical flash storage directory manifests.
    Computes MD5 hashes for files and streams them securely up to the Pi.
    """
    try:
        # Open a clean iterator handle for the target folder path lane
        for entry in os.ilistdir(path):
            # 🟢 FIXED: Safe variable extraction.
            # Grabs the first two core properties completely independent of tuple lengths!
            item_name = entry[0]
            entry_type = entry[1]

            # Formulate the fully qualified system asset path layout
            full_path = f"{path}/{item_name}" if path else item_name

            if entry_type == 0x4000:  # 📁 It is a Directory / Folder context
                walk_and_stream(full_path)

            elif entry_type == 0x8000:  # 📄 It is a valid File asset block
                # Avoid hashing system tracking configurations or transient logs
                if not full_path.endswith(".tmp") and full_path not in [
                    "main.py",
                    "boot.py",
                ]:
                    h = get_file_md5(full_path)
                    if h:
                        # Stream the manifest string response payload cleanly
                        reply(f"U:HASH:{full_path}:{h}")

    except Exception as e:
        # Prevent recursive folder crawling bugs from causing system resets
        reply(f"U:LOG:[SCAN_ERROR] Failed to map directory frame {path}: {repr(e)}")


def reply(s):
    raw_payload = (s.strip() + "\n").encode("utf-8")
    uart.write(raw_payload)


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
        gc.collect()  # Force RAM garbage collection immediately after closing the file
        return binascii.hexlify(hasher.digest()).decode()
    except OSError:
        return None


def trigger_reboot():
    time.sleep_ms(50)
    machine.soft_reset()


def ensure_dir_exists(filepath):
    """Recursively creates parent directories for a given relative filepath if they don't exist."""
    parts = filepath.split("/")
    if len(parts) == 1:
        return  # File is destined for the root directory, no folders needed

    current_dir = ""
    # Loop through all path fragments except the actual file name at the end
    for folder in parts[:-1]:
        if not folder:
            continue
        current_dir = f"{current_dir}/{folder}" if current_dir else folder
        try:
            os.mkdir(current_dir)
        except OSError as e:
            # Errno 17 means EEXIST (Directory already exists). We safely ignore this.
            if e.errno != 17:
                raise e


class UpdaterState:
    def __init__(self):
        self.f = None
        self.name = ""
        self.size = 0
        self.expected = 0
        self.crc = 0

    # Update handle() signature to accept 'state' instead of 'self'
    def handle(self, parts):
        global start_time
        cmd = parts[1]
        if cmd == "BEGIN":
            name, size = parts[2], int(parts[3])
            if not name.endswith(".py") or name == "main.py":
                return reply("ERR:name")
            if self.f:
                self.f.close()

            self.name, self.size = name, size
            try:
                ensure_dir_exists(name)
                self.f = open(name + ".tmp", "wb")
            except Exception as e:
                return reply(f"ERR:mkdir:{repr(e)}")

            self.expected = 0
            self.crc = 0
            reply("OK")

        elif cmd == "SCAN":
            reply("U:SCAN_START")
            print("starting scan")
            walk_and_stream()
            reply("U:SCAN_DONE")
            start_time = time.ticks_ms()
            return

        elif cmd == "DATA":
            if not self.f:
                return reply("ERR:nobegin")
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
                return reply("ERR:nobegin")
            self.f.close()
            self.f = None
            tmp = self.name + ".tmp"
            if self.expected != self.size or self.crc != int(parts[2], 16):
                os.remove(tmp)
                return reply("ERR:verify")
            os.rename(tmp, self.name)
            start_time = time.ticks_ms()
            reply("OK")

        elif cmd == "RESET":
            reply("OK")
            time.sleep_ms(50)
            machine.reset()

        elif cmd == "HELLO":
            reply("OK")
            time.sleep_ms(50)


_true_print = builtins.print


def smart_protocol_print(*args, **kwargs):
    """
    Routes protocol responses and U:LOG: lines directly through reply(),
    while keeping USB print available for local debugging.
    """
    sep = kwargs.get("sep", " ")
    message = sep.join(str(arg) for arg in args).strip()

    if message.startswith("U:") or message.startswith("ERR:") or message == "OK":
        out = message
    else:
        out = f"U:LOG:{message}"

    # 1. Send directly down the 3-pin wire to the Pi
    reply(out)

    # 2. Optional: Still echo to USB for local debugging
    _true_print(out)


# Override global print0
builtins.print = smart_protocol_print


def app_bootstrap():
    try:
        try:
            import app
        except (ImportError, SyntaxError) as e:
            print(f"Failed to import app: {e}. It is likely app.py or something it imports has a syntax error")
            app = None  # Handle gracefully

        # Pass the pristine new handle down to your app loop!
        app.print = smart_protocol_print
        app.run(uart)
    except Exception as e:
        import sys, io

        buf = io.StringIO()
        sys.print_exception(e, buf)
        for line in buf.getvalue().splitlines():
            if line.strip():
                reply(f"U:LOG:[CRASH] {line.strip()}")
        time.sleep_ms(500)


# --- THE EXECUTION GATEWAY ---
# 1. Broadcast your ready sequence string while the initial boot link is 100% active
reply("U:READY")
time.sleep_ms(100)

# 2. Launch your background thread smoothly targeting your fresh handler bootstrap
thread = threading.Thread(target=app_bootstrap)
thread.start()


def main() -> None:
    print(f"Listening at 115200 baud...")
    rx_buffer = b""
    state = UpdaterState()

    try:
        while True:
            if uart.any():
                rx_buffer += uart.read(uart.any())

                # Process only complete lines ending in \n
                while b"\n" in rx_buffer:
                    raw_line, rx_buffer = rx_buffer.split(b"\n", 1)
                    line = raw_line.decode("utf-8", "replace").strip()

                    if not line:
                        continue

                    if not line.startswith("U:"):
                        continue  # Ignore non-updater traffic, keep looping

                    parts = line.split(":", 3)
                    if len(parts) < 2:
                        continue

                    cmd = parts[1]
                    if cmd not in [
                        "BEGIN",
                        "DATA",
                        "END",
                        "RESET",
                        "SCAN",
                        "HELLO",
                    ]:
                        continue  # Unknown command, keep looping

                    try:
                        state.handle(parts)
                    except Exception as e:
                        reply("ERR:" + repr(e))

            time.sleep_ms(10)
    except KeyboardInterrupt:
        print("\nExiting program.")


main()
