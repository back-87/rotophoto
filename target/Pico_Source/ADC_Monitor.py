import time
from machine import Pin, SoftI2C
from ADS1115 import ADS1115


class ADC_Monitor:
    NORTH_POLE = "NORTH_POLE"
    SOUTH_POLE = "SOUTH_POLE"

    LOW_THRESHOLD = 2.0
    HIGH_THRESHOLD = 3.3
    HYSTERESIS = 0.06  # +/- 0.03V deadband prevents chatter on threshold boundaries

    def __init__(self, scl_pin=20, sda_pin=29, address=0x48):
        self.v0 = 0.0
        self.v1 = 0.0

        self.on_entered_edge_fx = lambda ch, pole: None
        self.on_left_edge_fx = lambda ch, pole: None

        # 100kHz is much cleaner through a bidirectional level shifter
        self.i2c = SoftI2C(scl=Pin(scl_pin), sda=Pin(sda_pin), freq=100000)
        self.ads = ADS1115(self.i2c, address=address)
        print("I2C up")

        self.state_0 = "NORMAL"
        self.state_1 = "NORMAL"

    def poll_once(self):
        """Read both channels once and fire edge callbacks immediately."""
        self.v0 = self.ads.read_volts(0)
        self.state_0 = self.check_edges("A0", self.v0)

        self.v1 = self.ads.read_volts(1)
        self.state_1 = self.check_edges("A1", self.v1)

    def check_edges(self, channel_name, voltage):
        """Checks voltage against hysteresis thresholds and fires edge callbacks."""
        prev_state = self.state_0 if channel_name == "A0" else self.state_1
        half_hyst = self.HYSTERESIS / 2.0

        low_enter = self.LOW_THRESHOLD - half_hyst  # 1.97V
        low_exit = self.LOW_THRESHOLD + half_hyst  # 2.03V
        high_enter = self.HIGH_THRESHOLD + half_hyst  # 3.33V
        high_exit = self.HIGH_THRESHOLD - half_hyst  # 3.27V

        if prev_state == "LOW":
            if voltage > high_enter:
                zone = "HIGH"
            elif voltage > low_exit:
                zone = "NORMAL"
            else:
                zone = "LOW"

        elif prev_state == "HIGH":
            if voltage < low_enter:
                zone = "LOW"
            elif voltage < high_exit:
                zone = "NORMAL"
            else:
                zone = "HIGH"

        else:  # prev_state == "NORMAL"
            if voltage < low_enter:
                zone = "LOW"
            elif voltage > high_enter:
                zone = "HIGH"
            else:
                zone = "NORMAL"

        if zone != prev_state:
            if prev_state == "NORMAL" and zone == "LOW":
                self.on_entered_edge_fx(channel_name, self.NORTH_POLE)
                print(f"[{channel_name}] FALLING EDGE: Dropped below {low_enter:.2f}V ({voltage:.2f}V)")

            elif prev_state == "LOW" and zone == "NORMAL":
                self.on_left_edge_fx(channel_name, self.NORTH_POLE)
                print(f"[{channel_name}] RISING EDGE: Recovered above {low_exit:.2f}V ({voltage:.2f}V)")

            elif prev_state == "NORMAL" and zone == "HIGH":
                self.on_entered_edge_fx(channel_name, self.SOUTH_POLE)
                print(f"[{channel_name}] RISING EDGE: Spiked above {high_enter:.2f}V ({voltage:.2f}V)")

            elif prev_state == "HIGH" and zone == "NORMAL":
                self.on_left_edge_fx(channel_name, self.SOUTH_POLE)
                print(f"[{channel_name}] FALLING EDGE: Dropped below {high_exit:.2f}V ({voltage:.2f}V)")

        return zone
