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
    ALIGNING = 3
    SAFETY_HALT = 4


adc_monitor = None
log = print
target_orientation = MonitorOrientation.LANDSCAPE
current_orientation = MonitorOrientation.UNDETERMINED
current_rotation_status = RotationStatus.STATIONARY
current_motor_direction = RotationStatus.CLOCKWISE

# Hardware PWM velocity & timing parameters
START_FREQ_HZ = 2500  # Smooth initial takeoff speed
CRUISE_FREQ_HZ = 15000  # ~15k steps/sec -> ~2.7s for 90 deg (40,800 steps)
ALIGN_FREQ_HZ = 3000  # Gentle crawl during final alignment
RAMP_DURATION_MS = 400  # Time to accelerate from START_FREQ_HZ to CRUISE_FREQ_HZ
MAX_MOVE_MS = 5000  # Failsafe timeout if target magnet isn't seen

# Tune these two durations (in ms at ALIGN_FREQ_HZ) for exact stop alignment:
# At 3000 Hz, 400 ms = ~1,200 microsteps
LANDSCAPE_ALIGN_MS = 1400
PORTRAIT_ALIGN_MS = 1600

is_moving = False
move_start_ms = 0
move_duration_limit_ms = MAX_MOVE_MS
last_pwm_update_ms = 0
current_freq_hz = 0


def change_target_orientation(orientation=MonitorOrientation.LANDSCAPE):
    global target_orientation

    target_orientation = orientation

    if current_rotation_status not in (RotationStatus.ALIGNING, RotationStatus.SAFETY_HALT):
        apply_orientation_state_machine()


def apply_orientation_state_machine():
    global target_orientation, current_orientation, current_rotation_status, current_motor_direction
    log("apply_orientation_state_machine")

    if current_rotation_status == RotationStatus.SAFETY_HALT:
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

    if analog_channel == "A0":
        if magnet_polarity == ADC_Monitor.SOUTH_POLE:
            safety_barrier_triggered(MonitorOrientation.LANDSCAPE)
        else:
            safety_barrier_triggered(MonitorOrientation.PORTRAIT)

    elif analog_channel == "A1":
        if current_rotation_status not in (RotationStatus.CLOCKWISE, RotationStatus.COUNTER_CLOCKWISE):
            return

        if magnet_polarity == ADC_Monitor.NORTH_POLE and target_orientation == MonitorOrientation.PORTRAIT:
            current_rotation_status = RotationStatus.ALIGNING
            log(f"ON ENTERED EDGE OF rotation magnet portrait. Aligning for {PORTRAIT_ALIGN_MS}ms at {ALIGN_FREQ_HZ}Hz")
            start_move(PORTRAIT_ALIGN_MS, aligning=True)

        elif magnet_polarity == ADC_Monitor.SOUTH_POLE and target_orientation == MonitorOrientation.LANDSCAPE:
            current_rotation_status = RotationStatus.ALIGNING
            log(f"ON ENTERED EDGE OF rotation magnet landscape. Aligning for {LANDSCAPE_ALIGN_MS}ms at {ALIGN_FREQ_HZ}Hz")
            start_move(LANDSCAPE_ALIGN_MS, aligning=True)


def on_left_edge(analog_channel, magnet_polarity):
    if analog_channel == "A0":
        if magnet_polarity == ADC_Monitor.SOUTH_POLE:
            log("ON LEFT EDGE OF ***SAFETY*** beyond landscape")
        else:
            log("ON LEFT EDGE OF ***SAFETY*** beyond portrait")
    elif analog_channel == "A1":
        if magnet_polarity == ADC_Monitor.NORTH_POLE:
            log("ON LEFT EDGE OF rotation magnet portrait")
        else:
            log("ON LEFT EDGE OF rotation magnet landscape")


def start_move(duration_limit_ms=MAX_MOVE_MS, aligning=False):
    global is_moving, move_start_ms, move_duration_limit_ms, last_pwm_update_ms, current_freq_hz

    tmc2209.enable.value(0)
    tmc2209.direction.value(current_motor_direction)

    now = time.ticks_ms()
    is_moving = True
    move_start_ms = now
    move_duration_limit_ms = duration_limit_ms
    last_pwm_update_ms = now

    initial_freq = ALIGN_FREQ_HZ if aligning else START_FREQ_HZ
    current_freq_hz = initial_freq
    tmc2209.set_step_rate(initial_freq)


def stop_move():
    global is_moving, current_freq_hz
    is_moving = False
    current_freq_hz = 0
    tmc2209.set_step_rate(0)


def tick_motor():
    global is_moving, last_pwm_update_ms, current_freq_hz, current_orientation, current_rotation_status

    if current_rotation_status == RotationStatus.SAFETY_HALT:
        if is_moving:
            stop_move()
        return

    if not is_moving:
        return

    now = time.ticks_ms()
    elapsed_ms = time.ticks_diff(now, move_start_ms)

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
    if current_rotation_status != RotationStatus.ALIGNING:
        if time.ticks_diff(now, last_pwm_update_ms) >= 10:
            last_pwm_update_ms = now
            if elapsed_ms < RAMP_DURATION_MS:
                new_freq = START_FREQ_HZ + int((CRUISE_FREQ_HZ - START_FREQ_HZ) * (elapsed_ms / RAMP_DURATION_MS))
            else:
                new_freq = CRUISE_FREQ_HZ

            if new_freq != current_freq_hz:
                current_freq_hz = new_freq
                tmc2209.set_step_rate(new_freq)


def safety_barrier_triggered(orientation):
    global current_rotation_status

    label = "BEYOND LANDSCAPE" if orientation == MonitorOrientation.LANDSCAPE else "BEYOND PORTRAIT"
    log(f"****** SAFETY BARRIER TRIGGERED {label} ******")

    current_rotation_status = RotationStatus.SAFETY_HALT
    stop_move()


def init_hall_sensors(log_fx=print):
    global adc_monitor, log

    log = log_fx

    if adc_monitor is not None:
        return

    try:
        adc_monitor = ADC_Monitor()
        adc_monitor.on_entered_edge_fx = on_entered_edge
        adc_monitor.on_left_edge_fx = on_left_edge
    except Exception as e:
        sys.print_exception(e)
