import os
import threading
import time

PWM_CHIP = "/sys/class/pwm/pwmchip0"
PWM_CHANNEL = f"{PWM_CHIP}/pwm0"
TEMP_PATH = "/sys/class/thermal/thermal_zone0/temp"
PERIOD_NS = 40000  # 25 kHz

# Temperature curve: (Temp °C, Duty Cycle %)
# Adjust these points to match your noise/cooling preferences
FAN_CURVE = [
    (45.0, 0),  # Off / silent below 45°C
    (52.0, 40),  # Low cruise
    (60.0, 72),  # ~29,000 ns (nearly inaudible, as you tested)
    (68.0, 85),  # Moderate airflow
    (75.0, 100),  # Full speed
]


def _write_sysfs(path: str, value: str | int) -> None:
    with open(path, "w") as f:
        f.write(str(value))


def _init_pwm() -> None:
    """Ensure pwm0 is exported, set to 25 kHz, and enabled."""
    if not os.path.exists(PWM_CHANNEL):
        _write_sysfs(f"{PWM_CHIP}/export", 0)
        # Brief pause for udev to create sysfs files if freshly exported
        time.sleep(0.1)

    # Set duty cycle to 0 before changing period to avoid EINVAL
    _write_sysfs(f"{PWM_CHANNEL}/duty_cycle", 0)
    _write_sysfs(f"{PWM_CHANNEL}/period", PERIOD_NS)
    _write_sysfs(f"{PWM_CHANNEL}/enable", 1)


def get_cpu_temp() -> float:
    """Return Pi 5 SoC temperature in Celsius."""
    with open(TEMP_PATH, "r") as f:
        return int(f.read().strip()) / 1000.0


def calculate_duty_ns(temp_c: float) -> int:
    """Linearly interpolate duty cycle (in ns) from FAN_CURVE."""
    if temp_c <= FAN_CURVE[0][0]:
        pct = FAN_CURVE[0][1]
    elif temp_c >= FAN_CURVE[-1][0]:
        pct = FAN_CURVE[-1][1]
    else:
        pct = 0
        for i in range(len(FAN_CURVE) - 1):
            t0, p0 = FAN_CURVE[i]
            t1, p1 = FAN_CURVE[i + 1]
            if t0 <= temp_c <= t1:
                ratio = (temp_c - t0) / (t1 - t0)
                pct = p0 + ratio * (p1 - p0)
                break

    return int((pct / 100.0) * PERIOD_NS)


def _fan_loop(interval_sec: float, stop_event: threading.Event) -> None:
    _init_pwm()
    last_duty = -1

    while not stop_event.is_set():
        try:
            temp = get_cpu_temp()
            duty_ns = calculate_duty_ns(temp)

            # Only write when duty cycle changes by at least ~1% (400 ns)
            if abs(duty_ns - last_duty) >= 400:
                _write_sysfs(f"{PWM_CHANNEL}/duty_cycle", duty_ns)
                last_duty = duty_ns
        except Exception as e:
            print(f"[fan_control] Error updating PWM: {e}")

        stop_event.wait(interval_sec)


def start_fan_control(interval_sec: float = 5.0) -> threading.Event:
    """Start background fan control thread. Returns a stop_event to halt it."""
    stop_event = threading.Event()
    t = threading.Thread(
        target=_fan_loop,
        args=(interval_sec, stop_event),
        name="FanControlThread",
        daemon=True,
    )
    t.start()
    return stop_event
