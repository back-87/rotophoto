import time
import display_rotation
import machine
import tmc2209

running = True


def run(log, uart, pop_cmd=None, is_updating=None):
    global running
    running = True
    display_rotation.init_hall_sensors(log)
    log("Stream consumer active. Awaiting serial commands....")

    last_adc_ms = time.ticks_ms()

    while running:
        # Pause I2C polling while Core 0 is writing firmware updates to flash
        if is_updating is not None and is_updating():
            time.sleep_ms(10)
            continue

        # 1. Poll Hall sensors every 10ms on Core 1
        now = time.ticks_ms()
        if time.ticks_diff(now, last_adc_ms) >= 10:
            last_adc_ms = now
            if display_rotation.adc_monitor is not None:
                display_rotation.adc_monitor.poll_once()

        # 2. Pull M: commands queued by main.py (never touch uart.read() here)
        cmd = pop_cmd() if pop_cmd else None
        if cmd:
            print(f"GOT CMD: {cmd}")
            log(f"GOT CMD: {cmd}")
            if "U:RESET" in cmd:
                log("Pico machine.reset() due to U:RESET")
                uart.write(b"OK\n")
                time.sleep_ms(50)
                machine.reset()

            elif "U:HELLO" in cmd:
                uart.write(b"OK\n")

            elif "U:PING" in cmd:
                uart.write(b"U:READY\n")

            elif "M:PORTRAIT" in cmd:
                uart.write(b"OK\n")
                log("Rotating to portrait")
                display_rotation.change_target_orientation(display_rotation.MonitorOrientation.PORTRAIT)
                # tmc2209.move_to("portrait", log)

            elif "M:LANDSCAPE" in cmd:
                uart.write(b"OK\n")
                log("Rotating to landscape")
                display_rotation.change_target_orientation(display_rotation.MonitorOrientation.LANDSCAPE)

            elif "M:STOP" in cmd:
                uart.write(b"OK\n")
                log("Emergency stop requested")
                # tmc2209.stop()

            elif "M:MOTOR_TEST" in cmd:
                uart.write(b"OK\n")
                # tmc2209.run(log)
                display_rotation.change_target_orientation(display_rotation.MonitorOrientation.PORTRAIT)

            else:
                log("Unknown command: {}".format(cmd))

        if display_rotation.is_moving:
            display_rotation.tick_motor()
        else:
            time.sleep_ms(5)
