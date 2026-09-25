from machine import Pin
import time
import machine  # 🟢 Import machine for soft resets
import tmc2209

adc_monitor = None


def init_hall_sensors(log_fx=print):
    global adc_monitor

    adc_monitor = ADC_Monitor()

    adc_monitor.on_entered_edge_fx = on_entered_edge
    adc_monitor.on_left_edge_fx = on_left_edge
    adc_monitor.start()


def on_entered_edge(analog_channel, magnet_polarity):
    if analog_channel == "A0":
        if magnet_polarity == ADC_Monitor.SOUTH_POLE:
            print("ON ENTERED EDGE OF ***SAFETY*** beyond landscape")
        else:
            print("ON ENTERED EDGE OF ***SAFETY*** beyond portrait")
    elif analog_channel == "A1":
        if magnet_polarity == ADC_Monitor.NORTH_POLE:
            print("ON ENTERED EDGE OF rotation magnet portrait")
        else:
            print("ON ENTERED EDGE OF rotation magnet landscape")


def on_left_edge(analog_channel, magnet_polarity):
    if analog_channel == "A0":
        if magnet_polarity == ADC_Monitor.SOUTH_POLE:
            print("ON LEFT EDGE OF ***SAFETY*** beyond landscape")
        else:
            print("ON LEFT EDGE OF ***SAFETY*** beyond portrait")
    elif analog_channel == "A1":
        if magnet_polarity == ADC_Monitor.NORTH_POLE:
            print("ON LEFT EDGE OF rotation magnet portrait")
        else:
            print("ON LEFT EDGE OF rotation magnet landscape")


init_hall_sensors()
