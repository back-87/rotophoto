import time
import struct


class ADS1115:
    def __init__(self, i2c, address=0x48):
        self.i2c = i2c
        self.address = address
        # Single-ended channel mux bits (bits 14:12 of config register):
        # A0 = 0x4000, A1 = 0x5000, A2 = 0x6000, A3 = 0x7000
        self._mux = (0x4000, 0x5000, 0x6000, 0x7000)

    def read_volts(self, channel):
        """Read single-ended voltage on channel 0..3 using +/-6.144V PGA range."""
        # Config: OS=1 (start single conversion) | MUX | PGA=000 (+/-6.144V) | MODE=1 (single-shot) | DR=111 (860 SPS) | COMP_QUE=11 (disable)
        config = 0x8000 | self._mux[channel] | 0x0000 | 0x0100 | 0x00E0 | 0x0003
        self.i2c.writeto_mem(self.address, 0x01, struct.pack(">H", config))

        # At 860 SPS, conversion finishes in ~1.2 ms; poll OS bit (bit 15) until ready
        while True:
            status = struct.unpack(">H", self.i2c.readfrom_mem(self.address, 0x01, 2))[
                0
            ]
            if status & 0x8000:
                break
            time.sleep_us(200)

        raw = struct.unpack(">h", self.i2c.readfrom_mem(self.address, 0x00, 2))[0]
        return raw * (6.144 / 32768.0)
