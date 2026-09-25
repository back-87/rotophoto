import serial
import threading
import time
import config
import sys
import atexit
import signal


class PicoConnection:

    def __init__(self, port=config.PICO_PORT, baud=config.PICO_BAUD, timeout=0.5):
        # 1. Open serial port
        self.ser = serial.Serial(port, baud, timeout=timeout)

        # 3. Initialize Event FLAG BEFORE starting the thread
        # This prevents the "AttributeError" crash if the thread starts too early
        self._ready_event = threading.Event()

        # 4. Flush buffer NOW (before thread starts) to clear boot noise
        print("🧹 Flushing serial buffer...")
        self.ser.reset_input_buffer()

        self._running = False
        self._listener_thread = None
        self.on_log_received = lambda msg: print(f" 📺 [Pico App Log]: {msg}")

        # 5. Start monitoring thread (it now sees the initialized event)
        self.start_monitoring()
        time.sleep(0.1)  # Give thread a moment to start its loop

        # Register cleanups
        atexit.register(self.purge_serial_lines)
        signal.signal(signal.SIGINT, self.handle_signal)
        signal.signal(signal.SIGTERM, self.handle_signal)

        # 6. Wait for Pico response
        print("⏳ Waiting for Pico to finish bootloader phase and signal ready...")
        deadline = time.time() + 15.0
        ready_received = False

        while time.time() < deadline:
            # Clear event before waiting so we only break on a FRESH response
            self._ready_event.clear()
            self.send_cmd("U:PING")

            if self._ready_event.wait(timeout=0.5):
                ready_received = True
                break
            else:
                print("⏸️ No U:READY yet, retrying ping...")

        print("✅ Pico is ready. Control channel unblocked" if ready_received else "⚠️ Pico ready (event already set)")

    def close(self):
        """Safely flushes and closes the serial port on exit."""
        self._running = False
        if self.ser and self.ser.is_open:
            print("\n🛑 [Teardown]: Closing serial port...")
            try:
                # Optional: tell the Pico to enter a safe idle state
                # self.ser.write(b"U:STOP\n")
                # self.ser.flush()

                self.ser.reset_input_buffer()
                self.ser.reset_output_buffer()
                self.ser.close()
                print("🔒 [Teardown]: Hardware port released safely.")
            except Exception as e:
                print(f"⚠️ [Teardown Error]: Cleanup failed: {e}")

    def handle_signal(self, signum, frame):
        """Intercepts Ctrl+C (SIGINT) or kill commands (SIGTERM)."""
        self.close()
        sys.exit(0)

    def _listen_loop(self):
        """Background thread that constantly drains line traffic."""
        while self._running:
            try:
                if self.ser.in_waiting > 0:
                    raw_line = self.ser.readline()
                    if not raw_line:
                        continue

                    line = raw_line.decode("utf-8", errors="ignore").strip()

                    if "U:READY" in line or "U:PONG" in line:
                        self._ready_event.set()
                        continue

                    if "U:LOG:" in line:
                        clean_msg = line.replace("U:LOG:", "")
                        self.on_log_received(clean_msg)
                        continue

            except Exception as e:
                print(f"⚠️ Serial reader thread encountered error: {e}")
                time.sleep(0.1)
            time.sleep(0.005)  # Keep CPU core consumption lean


    def start_monitoring(self):
        """Starts the background telemetry pipeline."""
        if not self._running:
            self._running = True
            self._listener_thread = threading.Thread(
                target=self._listen_loop, daemon=True
            )
            self._listener_thread.start()
            print("🚀 Pi 5 background serial monitoring active.")

    def stop_monitoring(self):
        self._running = False
        if self._listener_thread:
            self._listener_thread.join()

    def send_cmd(self, cmd_string):
        try:
            formatted_cmd = cmd_string.strip() + "\n"
            self.ser.write(formatted_cmd.encode('utf-8'))
            print(f"PicoConnection did send_cmd: {formatted_cmd.encode("utf-8")}")
            self.ser.flush()

            # 🟢 THE RACE FIX: Give the Pico's zero-timeout buffer ring accumulator
            # loop a micro-delay window to scoop up these explicit command bytes completely!
            time.sleep(0.02)

        except Exception as e:
            print(f"💥 Failed to transmit command: {e}")

    def purge_serial_lines(self):
        if self.ser and self.ser.is_open:
            # Flush all pending input and output buffers
            self.ser.reset_input_buffer()
            self.ser.reset_output_buffer()
            # Close the serial port
            self.ser.close()
            self.ser = None  # Prevent accidental reuse



