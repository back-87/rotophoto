import sys
import time
import machine
from machine import Pin
import tmc2209
from ADC_Monitor import ADC_Monitor


class MonitorOrientation:
    UNDETERMINED = 0
    LANDSCAPE = 1
    PORTRAIT = 2


class RotationStatus:
    CLOCKWISE = 0
    COUNTER_CLOCKWISE = 1
    STATIONARY = 2
    TRANSITIONING = 3
    ALIGNING = 4
    SAFETY_HALT = 5


adc_monitor = None
log = print
target_orientation = MonitorOrientation.LANDSCAPE
current_orientation = MonitorOrientation.UNDETERMINED
current_rotation_status = RotationStatus.STATIONARY
current_motor_direction = RotationStatus.CLOCKWISE

# Hardware PWM velocity & timing parameters (tuned for higher pull-in & lifting torque)
START_FREQ_HZ = 2500
CRUISE_FREQ_HZ = 15000
ALIGN_FREQ_HZ = 3000
RAMP_DURATION_MS = 500
MAX_MOVE_MS = 5000

# Tune these two durations (in ms at ALIGN_FREQ_HZ) for exact stop alignment:
LANDSCAPE_ALIGN_MS = 1200
PORTRAIT_ALIGN_MS = 1700

# Transition parameters (bridges cruise -> 6k -> 3k without blocking)
TRANSITION_FREQ_HZ = 6000  # Intermediate speed to shed momentum
TRANSITION_MS = 70  # Time spent at intermediate speed before final drop

is_moving = False
move_start_ms = 0
move_duration_limit_ms = MAX_MOVE_MS
last_pwm_update_ms = 0
current_freq_hz = 0


def _is_safety_active():
    """Returns True only if A0 safety sensor is actively reading a magnet pole (HIGH or LOW)."""
    if adc_monitor is None:
        return False
    state_0 = getattr(adc_monitor, "state_0", None)
    return state_0 in ("HIGH", "LOW")


def change_target_orientation(orientation=MonitorOrientation.LANDSCAPE):
    log("change_target_orientation")
    global target_orientation

    target_orientation = orientation

    if current_rotation_status not in (
        RotationStatus.TRANSITIONING,
        RotationStatus.ALIGNING,
        RotationStatus.SAFETY_HALT,
    ):
        apply_orientation_state_machine()


def apply_orientation_state_machine():
    global target_orientation, current_orientation, current_rotation_status, current_motor_direction
    log("apply_orientation_state_machine")

    if current_rotation_status == RotationStatus.SAFETY_HALT or _is_safety_active():
        if current_rotation_status != RotationStatus.SAFETY_HALT:
            safety_barrier_triggered(target_orientation)
        else:
            log("**** System is safety halted, no rotation is possible until a full system reset")
        return

    # If stationary, check if A1 Hall sensor confirms we are already at target
    if current_rotation_status == RotationStatus.STATIONARY and adc_monitor is not None:
        if adc_monitor.state_1 == "HIGH" and target_orientation == MonitorOrientation.LANDSCAPE:
            current_orientation = MonitorOrientation.LANDSCAPE
        elif adc_monitor.state_1 == "LOW" and target_orientation == MonitorOrientation.PORTRAIT:
            current_orientation = MonitorOrientation.PORTRAIT

    if current_orientation == target_orientation:
        log("current_orientation == target_orientation, no action")
        stop_move()
        current_rotation_status = RotationStatus.STATIONARY
        return

    # Set direction and start rotating toward target_orientation
    if target_orientation == MonitorOrientation.LANDSCAPE:
        current_motor_direction = RotationStatus.COUNTER_CLOCKWISE
        current_rotation_status = RotationStatus.COUNTER_CLOCKWISE
        log("Starting rotation toward LANDSCAPE (CCW)")
    else:
        current_motor_direction = RotationStatus.CLOCKWISE
        current_rotation_status = RotationStatus.CLOCKWISE
        log("Starting rotation toward PORTRAIT (CW)")

    start_move(MAX_MOVE_MS, aligning=False)


def on_entered_edge(analog_channel, magnet_polarity):
    global current_rotation_status

    try:
        if analog_channel == "A0":
            if magnet_polarity == ADC_Monitor.SOUTH_POLE:
                log("ON ENTERED EDGE OF ***SAFETY*** beyond landscape")
                safety_barrier_triggered(MonitorOrientation.LANDSCAPE)
            else:
                log("ON ENTERED EDGE OF ***SAFETY*** beyond portrait")
                safety_barrier_triggered(MonitorOrientation.PORTRAIT)

        elif analog_channel == "A1":
            if current_rotation_status not in (RotationStatus.CLOCKWISE, RotationStatus.COUNTER_CLOCKWISE):
                return

            if magnet_polarity == ADC_Monitor.NORTH_POLE and target_orientation == MonitorOrientation.PORTRAIT:
                current_rotation_status = RotationStatus.TRANSITIONING
                log(f"ON ENTERED EDGE OF rotation magnet portrait. Transitioning -> aligning for {PORTRAIT_ALIGN_MS}ms")
                start_move(PORTRAIT_ALIGN_MS, aligning=True)

            elif magnet_polarity == ADC_Monitor.SOUTH_POLE and target_orientation == MonitorOrientation.LANDSCAPE:
                current_rotation_status = RotationStatus.TRANSITIONING
                log(f"ON ENTERED EDGE OF rotation magnet landscape. Transitioning -> aligning for {LANDSCAPE_ALIGN_MS}ms")
                start_move(LANDSCAPE_ALIGN_MS, aligning=True)
    except Exception as e:
        stop_move(disable_driver=True)
        sys.print_exception(e)


def on_left_edge(analog_channel, magnet_polarity):
    try:
        if analog_channel == "A0":
            if magnet_polarity == ADC_Monitor.SOUTH_POLE:
                log("ON LEFT EDGE OF ***SAFETY*** beyond landscape")
                safety_barrier_triggered(MonitorOrientation.LANDSCAPE)
            else:
                log("ON LEFT EDGE OF ***SAFETY*** beyond portrait")
                safety_barrier_triggered(MonitorOrientation.PORTRAIT)
        elif analog_channel == "A1":
            if magnet_polarity == ADC_Monitor.NORTH_POLE:
                log("ON LEFT EDGE OF rotation magnet portrait")
            else:
                log("ON LEFT EDGE OF rotation magnet landscape")
    except Exception as e:
        stop_move(disable_driver=True)
        sys.print_exception(e)


def start_move(duration_limit_ms=MAX_MOVE_MS, aligning=False):
    global is_moving, move_start_ms, move_duration_limit_ms, last_pwm_update_ms, current_freq_hz

    if current_rotation_status == RotationStatus.SAFETY_HALT or _is_safety_active():
        safety_barrier_triggered(target_orientation)
        return

    tmc2209.enable.value(0)
    tmc2209.direction.init(Pin.OUT)
    tmc2209.direction.value(current_motor_direction)

    now = time.ticks_ms()
    is_moving = True
    move_duration_limit_ms = duration_limit_ms
    last_pwm_update_ms = now
    move_start_ms = now

    if aligning:
        current_freq_hz = TRANSITION_FREQ_HZ
        tmc2209.set_step_rate(current_freq_hz)
    else:
        current_freq_hz = START_FREQ_HZ
        tmc2209.set_step_rate(current_freq_hz)


def stop_move(disable_driver=False):
    global is_moving, current_freq_hz
    is_moving = False
    current_freq_hz = 0
    tmc2209.set_step_rate(0)
    if disable_driver:
        tmc2209.enable.value(1)


def tick_motor():
    global is_moving, move_start_ms, last_pwm_update_ms, current_freq_hz, current_orientation, current_rotation_status

    try:
        # Continuous level check on A0 safety sensor on every tick
        if current_rotation_status != RotationStatus.SAFETY_HALT and _is_safety_active():
            safety_barrier_triggered(target_orientation)
            return

        if current_rotation_status == RotationStatus.SAFETY_HALT:
            if is_moving:
                stop_move(disable_driver=True)
            return

        if not is_moving:
            return

        now = time.ticks_ms()
        elapsed_ms = time.ticks_diff(now, move_start_ms)

        # Non-blocking 2-step deceleration: TRANSITION_FREQ_HZ (6000) -> ALIGN_FREQ_HZ (3000)
        if current_rotation_status == RotationStatus.TRANSITIONING:
            if elapsed_ms >= TRANSITION_MS:
                current_rotation_status = RotationStatus.ALIGNING
                current_freq_hz = ALIGN_FREQ_HZ
                tmc2209.set_step_rate(current_freq_hz)
                move_start_ms = now  # Start alignment countdown cleanly
            return

        # Check if move or alignment duration has completed
        if elapsed_ms >= move_duration_limit_ms:
            stop_move()
            if current_rotation_status == RotationStatus.ALIGNING:
                current_orientation = target_orientation
                current_rotation_status = RotationStatus.STATIONARY
                log(f"Alignment complete. Orientation is now {current_orientation}")
                apply_orientation_state_machine()
            else:
                current_rotation_status = RotationStatus.STATIONARY
                log("WARNING: Max rotation time reached without detecting target magnet")
            return

        # Update ramp frequency every ~10ms during main cruise phase
        if current_rotation_status in (RotationStatus.CLOCKWISE, RotationStatus.COUNTER_CLOCKWISE):
            if time.ticks_diff(now, last_pwm_update_ms) >= 10:
                last_pwm_update_ms = now
                if elapsed_ms < RAMP_DURATION_MS:
                    new_freq = START_FREQ_HZ + int((CRUISE_FREQ_HZ - START_FREQ_HZ) * (elapsed_ms / RAMP_DURATION_MS))
                else:
                    new_freq = CRUISE_FREQ_HZ

                if new_freq != current_freq_hz:
                    current_freq_hz = new_freq
                    tmc2209.set_step_rate(new_freq)
    except Exception as e:
        stop_move(disable_driver=True)
        sys.print_exception(e)


def safety_barrier_triggered(orientation):
    global current_rotation_status

    label = "BEYOND LANDSCAPE" if orientation == MonitorOrientation.LANDSCAPE else "BEYOND PORTRAIT"
    log(f"****** SAFETY BARRIER TRIGGERED {label} ******")

    current_rotation_status = RotationStatus.SAFETY_HALT
    stop_move(disable_driver=True)


def init_hall_sensors(log_fx=print):
    global adc_monitor, log

    log = log_fx
    log("init hall sensors")
    if adc_monitor is not None:
        return

    try:
        adc_monitor = ADC_Monitor()
        adc_monitor.poll_once()
        adc_monitor.on_entered_edge_fx = on_entered_edge
        adc_monitor.on_left_edge_fx = on_left_edge
    except Exception as e:
        sys.print_exception(e)


stop_move()
