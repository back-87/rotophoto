import threading
import time
import subprocess
import requests
import os
import gpiod
import config


SCREEN_IS_AWAKE = True
last_motion_time = time.time()
_PIR_CHIP = None
_PIR_LINE = None


def send_pause_unpause(pause=True):
    base_url = f"http://{config.SOURCE_IP}:{config.LISTEN_PORT}/rotophoto/backchannel/"
    if pause:
        source_url = base_url + "pause"
    else:
        source_url = base_url + "unpause"
    response = requests.get(source_url, stream=True, timeout=10)
    response.raise_for_status()
    print(f"PIR pause/unpause: Successfully sent {source_url}")


def wake_screen():
    global SCREEN_IS_AWAKE
    if not SCREEN_IS_AWAKE:
        print('🏃 Motion detected! Energizing 32" monitor via xrandr...')
        try:
            # 🛠️ Simply pass the X11 DISPLAY target in the environment dict
            env = {"DISPLAY": ":0", "XAUTHORITY": os.path.expanduser("~/.Xauthority")}  # or the specific path found above
            subprocess.run(["xrandr", "--output", "HDMI-1", "--auto"], check=True, env=env)
            SCREEN_IS_AWAKE = True
            send_pause_unpause(False)
            print("🟢 Monitor is fully energized.")
        except Exception as e:
            print(f"⚠️ Wake failed: {e}")


def sleep_screen():
    global SCREEN_IS_AWAKE
    if SCREEN_IS_AWAKE:
        print("💤 Room is quiet. Cutting X11 video signal to monitor...")
        try:
            env = {"DISPLAY": ":0", "XAUTHORITY": os.path.expanduser("~/.Xauthority")}  # or the specific path found above
            subprocess.run(["xrandr", "--output", "HDMI-1", "--off"], check=True, env=env)
            SCREEN_IS_AWAKE = False
            send_pause_unpause(True)
            print("🌙 Standby command delivered cleanly.")
        except Exception as e:
            print(f"⚠️ Sleep failed: {e}")


def pir_monitor_loop():
    global last_motion_time, _PIR_LINE, _PIR_CHIP

    if _PIR_CHIP is None:
        _PIR_CHIP = gpiod.Chip(f"/dev/gpiochip{config.PIR_CHIP}")

    # Initialize _PIR_LINE as the Chip object itself
    if _PIR_LINE is None:
        pir_settings = gpiod.LineSettings(
            direction=gpiod.line.Direction.INPUT,
            bias=gpiod.line.Bias.PULL_DOWN,
        )
        _PIR_LINE = _PIR_CHIP.request_lines(
            config={config.PIR_PIN: pir_settings},
            consumer="pir_cons",
        )

    while True:
        # Call .get_value() on the Chip object (matches your reference style)
        current_state = _PIR_LINE.get_value(config.PIR_PIN)

        if current_state == gpiod.line.Value.ACTIVE:
            print("🌙 PIR saw motion, resetting sleep timer")
            last_motion_time = time.time()
            wake_screen()
        else:
            if time.time() - last_motion_time > config.SLEEP_TIMEOUT_SECONDS:
                sleep_screen()

        time.sleep(0.5)
