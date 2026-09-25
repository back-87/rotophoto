from machine import Pin
import time
import machine  # 🟢 Import machine for soft resets
import display_rotation


def run(uart, log):
    log("Stream consumer active. Awaiting serial commands....")

    # Ensure these variables are aligned identically
    step_pin = Pin(11, Pin.OUT)
    dir_pin = Pin(10, Pin.OUT)
    enable_pin = Pin(12, Pin.OUT)
    enable_pin.value(0)

    buffer = ""

    while True:
        if uart.any() > 0:
            raw_bytes = uart.read(uart.any())
            if raw_bytes:
                buffer += raw_bytes.decode("utf-8", "ignore")

                # Process one complete '\n'-terminated command at a time
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    cmd = line.strip()
                    if not cmd:
                        continue

                    if cmd == "U:RESET":
                        log("Pico machine.reset() due to U:RESET")
                        uart.write(b"OK\n")
                        time.sleep_ms(50)
                        machine.reset()

                    elif cmd == "U:HELLO":
                        uart.write(b"OK\n")

                    elif cmd == "M:TEST":
                        uart.write(b"OK\n")
                        log("Executing motor test")
                        tmc2209.run(log)
                        log("Finished executing motor test")

                    elif cmd == "M:PORTRAIT":
                        uart.write(b"OK\n")
                        log("Rotating to portrait")
                        # tmc2209.move_to("portrait", log)

                    elif cmd == "M:LANDSCAPE":
                        uart.write(b"OK\n")
                        log("Rotating to landscape")
                        # tmc2209.move_to("landscape", log)

                    elif cmd == "M:STOP":
                        uart.write(b"OK\n")
                        log("Emergency stop requested")
                        # tmc2209.stop()

                    else:
                        log("Unknown command: {}".format(cmd))
        else:
            time.sleep_ms(5)
