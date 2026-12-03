# vim: set expandtab:
# -*- coding: utf-8 -*-
#
# Copyright (c) 2023 MandySoft
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

__author__ = "Tomas Mandys"
__copyright__ = "Copyright (C) 2023 MandySoft"
__licence__ = "MIT"
__version__ = "0.3"

from digie35.digie35core import *
import logging
import time
import datetime
from timeit import default_timer
from threading import Timer
import math

## @package digie35board
# Board and adapter Support


## Adapter for Nikon SA-21 with unipolar 5V stepper motor
class NikonStepperMotorAdapter(StepperMotorAdapter):

    _STEPPER_MOTOR_PHASES = (0b0001, 0b0011, 0b0010, 0b0110, 0b0100, 0b1100, 0b1000, 0b1001)
    _SPEED_TO_FREQ = (13, 33, 130, 333)  # 1000 when extra 18V power for adapter
    _ACCELERATION = 0
    #_STEPS_PER_HOLE = 1100/10  # measured
    #_STEPS_PER_MM = _STEPS_PER_HOLE/StepperMotorAdapter._PERFORATION_HOLE_DISTANCE
    # 3stage gear box with plactic wheels between stepper and axis
    _STEPS_PER_REVOLUTION = 40
    _GEAR_1_1 = 18
    _GEAR_1_2 = 76
    _GEAR_2_1 = 18
    _GEAR_2_2 = 44
    _GEAR_3_1 = 17
    _GEAR_3_2 = 44
    _WHEEL_DIAMETER_IN_MM = 15
    _BACKLASH_COMPENSATION = 15   # TODO: somehow configure, this is harcoded value for testing
    _FRONT_SENSOR_DISTANCE = 43.75 # mm  FRONT-MIDDLE
    _REAR_SENSOR_DISTANCE = 45.60 # mm  MIDDLE-REAR    FRONT-REAR 89.2mm
    # calculated value is 22.67
    _STEPS_PER_MM = 1 / (_WHEEL_DIAMETER_IN_MM * 3.14159 * _GEAR_1_1 * _GEAR_2_1 * _GEAR_3_1 / _GEAR_1_2 / _GEAR_2_2 / _GEAR_3_2 / _STEPS_PER_REVOLUTION)


    def __init__(self, xboard):
        super().__init__(xboard)
        self._backlash["compensation"] = self._BACKLASH_COMPENSATION
        self._sensor_distance = {
            "front": self._FRONT_SENSOR_DISTANCE,
            "rear": self._REAR_SENSOR_DISTANCE,
        }
        self._motor_phase = 0

    def _initialize_io_map(self):
        super()._initialize_io_map()
        self._motor_gpio = (self._xboard._io_map["in_out_3"]["num"], self._xboard._io_map["in_out_2"]["num"], self._xboard._io_map["in_out_4"]["num"], self._xboard._io_map["in_out_1"]["num"])
        logging.getLogger().debug(f"Motor gpios: %s", self._motor_gpio)

    def get_steps_per_mm(self):
        return self._STEPS_PER_MM

    def _get_stepper_params(self, speed):
        return (self._SPEED_TO_FREQ[abs(speed)-1], self._ACCELERATION)

    def _do_set_motor_gpio(self, outputs):
        for i in range(0, 4):
            self._xboard._set_gpio(self._motor_gpio[i], ((1<<i) & outputs) != 0)
        # logging.getLogger().debug(f"Motor phase: {outputs:b}")

    def _do_step_impl(self):
        if self._motor_current_dir > 0:
            self._motor_phase = (self._motor_phase + 1) % len(self._STEPPER_MOTOR_PHASES)
        else:
            self._motor_phase = (self._motor_phase - 1) % len(self._STEPPER_MOTOR_PHASES)
        self._adjust_motor_position(self._motor_current_dir > 0)
        self._do_set_motor_gpio(self._STEPPER_MOTOR_PHASES[self._motor_phase])

    def _do_on_start(self, direction):
        # TODO: set PWM
        logging.getLogger().debug("STEPPER: do_on_start(%s)", direction)
        self._do_set_motor_gpio(self._STEPPER_MOTOR_PHASES[self._motor_phase])

    def _do_on_stop(self, next_direction):
        logging.getLogger().debug("STEPPER: do_on_stop(%s)", next_direction)
        if next_direction == 0:
            # switch on motor windings current to avoid overheating. TODO: PWM
            self._do_set_motor_gpio(0)

    def _check_adapter_ready(self):
        """
            Check if adapter is ready and closed
        """
        # testing via detect_aot is unreliaoble on pre 1.03 boards
        pass

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        # propagate io used by adapter, we can leave default configuration
        for i in range(1, 5):
            result["in_out_"+str(i)] = {}
        result["sensor_r"] = {}
        result["sensor_f"] = {}
        result["sensor_m"] = {}
        return result

## Development board for Nikon SA-21 adapter with I2C i/o non integrated to any hw box. 10-pin extension connector
class AlphaExtensionBoard(ExtensionBoardWithI2C):

    def _get_connected_adapter_class_impl(self):
        return {
            super().AOT_NAME: NikonStepperMotorAdapter,
        }

    def _get_i2c_configuration(self):
        return super()._get_i2c_configuration() | {
            #"bus_id": 1,
            "addr": {
                "xio": 0b0100011, # PCF8574
            },
        }

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_1"]["num"] = 21
        result["in_out_2"]["num"] = 20
        result["in_out_3"]["num"] = 26
        result["in_out_4"]["num"] = 19
        result |= {
            "xio_int": {
                "dir": "i",
                "type": "gpio",
                "num": 16,
                "hidden": True,
                "pud": "up",
                "trigger": "falling",
            },
            "jack": {
                "dir": "i",
                "type": "xio",
                "num": 4,
                "negative": True,
            },
            "focus": {
                "dir": "o",
                "type": "xio",
                "num": 5,
            },
            "shutter": {
                "dir": "o",
                "type": "xio",
                "num": 6,
            },
            "reserve": {
                "dir": "o",
                "type": "xio",
                "num": 7,
            },
            # we can leave sensor_x default (at xio)
        }
        return result

def pwm_from_exposure(colors: tuple|list, exposure: float, gain: dict, pwm_0ev: dict = {}, num_bits=8, diagnostics=None):
    pwm = {}
    max_val = (1 << num_bits) - 1
    if exposure is None:
        if isinstance(gain, int):
            # RRGGBB, fallback
            for color in reversed(colors):
                pwm[color] = gain & max_val
                if diagnostics is not None:
                    diagnostics[color] = {"requested": pwm[color], "actual": pwm[color], "maximum": max_val,
                                          "clipped": False, "at_limit": pwm[color] == max_val, "at_min": False}
                gain >>= num_bits
        else:
            # gain is pwm value
            for color in colors:
                val = gain.get(color, 0)
                if val is None:
                    val = 0
                val *= max_val
                pwm[color] = max(0, min(max_val, int(val)))
                if diagnostics is not None:
                    diagnostics[color] = {"requested": val, "actual": pwm[color], "maximum": max_val,
                                          "clipped": val > max_val, "at_limit": pwm[color] == max_val,
                                          "at_min": val > 0 and pwm[color] == 0}
    else:
        for color in reversed(colors):
            pwm[color] = pwm_0ev.get(color, 2 ** (num_bits-3)) * (2 ** exposure)   # suppose 5 Ev range, i.e. num_bits - 3
            pwm[color] *= gain.get(color, 1)
            requested = pwm[color]
            pwm[color] = max(0, min(max_val, round(pwm[color])))
            if diagnostics is not None:
                diagnostics[color] = {"requested": requested, "actual": pwm[color], "maximum": max_val,
                                      "clipped": requested > max_val, "at_limit": pwm[color] == max_val,
                                      "at_min": requested > 0 and pwm[color] == 0}
    logging.getLogger().debug(f"pwm_from_exposure({colors}, {exposure}, {gain}, {pwm_0ev}) -> {pwm}")
    return pwm

## Nikon only board for 60mm rig, i.e. metal u-shape box. 10-pin extension connector and powered by 5V
class NikiExtensionBoard(ExtensionBoard):

    def _set_backlight_impl(self, color, exposure, gain, temp):
        if color == None:
            self.set_io_states({"led_white": 0, "led_ir": 0, "psu_led": 0, })
        elif color == "white":
            pwm = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain)
            self.set_io_states({"led_ir": 0, "led_white": pwm[color] / 255, "psu_led": pwm[color] > 0, })
        elif color == "ir":
            pwm = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain)
            self.set_io_states({"led_white": 0, "led_ir": pwm[color] / 255, "psu_led": pwm[color] > 0, })
        else:
            raise ValueError(f"Color '{color}' is not supported")

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "backlight_control": True,
            "white_backlight": True,
            "sleep": True,
        }
        return result

    def _get_connected_adapter_class_impl(self):
        return {
            super().AOT_NAME: NikonStepperMotorAdapter,
        }

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_1"]["num"] = 21
        result["in_out_2"]["num"] = 20
        result["in_out_3"]["num"] = 26
        result["in_out_4"]["num"] = 19
        result |= {
            "focus": {
                "dir": "o",
                "type": "gpio",
                "num": 25,
            },
            "shutter": {
                "dir": "o",
                "type": "gpio",
                "num": 24,
            },
            "psu_led": {
                "dir": "o",
                "type": "gpio",
                "num": 16,
            },
            "led_white": {
                "dir": "o",
                "type": "pwm",
                "num": 1,
                "gpio": 13,
            },
            "led_ir": {
                "dir": "o",
                "type": "pwm",
                "num": 0,
                "gpio": 12,
                #"min_duty_cycle": 0,
            },
            "sleep_button": {
                "dir": "i",
                "type": "gpio",
                "num": 3,
                "pud": "up",
                "trigger": "both",
                "negative": True,
                "hidden": False,
            },
        }
        sensor_gpios = {
            "sensor_r": 6,
            "sensor_f": 5,
            "sensor_m": 7,
            "detect_aot": 8,
        }
        for name in list(sensor_gpios):
            result[name] |= {
                "type": "gpio",
                "negative": True,
                "num": sensor_gpios[name],
                "trigger": "both",
            }

        return result

class GulpBoardMemory(SerialEeprom):
    # EEPROM 256 bytes
    HEADER_ADDR = 0
    HEADER_SIZE = 128
    CUSTOM_ADDR = HEADER_SIZE
    CUSTOM_SIZE = 128

    # (name, type: [string, STRING, datetime, int...signed, number], size, descr, [default value, [options]] )
    HEADER_MAP = [
        (None, "number", 2, "Magic"),
        (None, None, 6, "Reserved"),
        ("system_id", "STRING", 8, "System id", "DIGIE35"),
        ("adapter_id", "STRING", 8, "Adapter id used to identify plugged-in adapter", None, lambda: [cls.ID for cls in registered_boards]),
        ("board_id", "STRING", 8, "Board id", "GULP"),
        ("version", "number", 2, "Board version in decimal form 'xxyy' corresponding to xx.yy"), # no default value not to overwrite easily value
        ("serial_number", "number", 8, "Unique serial number"), # dtto
        ("human_name", "string", 16, "Human readable board name, e.g. Digie35", "Digie35"),
        ("manufacturer", "string", 8, "Manufacturer name", "2P"),
        ("pcb_by", "string", 3, "PCB manufacturer nick"),
        ("pcb_stamp", "number", 2, "PCB stamp ('YY9WW' or 'YYDDD')"),
        ("pcba_smd_by", "string", 3, "PCBA SMD by nick"),
        ("pcba_smd_stamp", "number", 2, "PCBA SMD stamp ('YY9WW' or 'YYDDD')"),
        ("pcba_tht_by", "string", 3, "PCBA SMD by nick"),
        ("pcba_tht_stamp", "number", 2, "PCBA SMD stamp ('YY9WW' or 'YYDDD')"),
        ("tested1_by", "string", 3, "Tested phase 1 by nick"),
        ("tested1_stamp", "number", 2, "Tested phase 1 stamp ('YY9WW' or 'YYDDD')"),
        ("tested2_by", "string", 3, "Tested phase 2 by nick"),
        ("tested2_stamp", "number", 2, "Tested phase 2 stamp ('YY9WW' or 'YYDDD')"),
        #("dt_param", "datetime", 8, "Datetime example"),
    ]

    CUSTOM_MAP  = []
    MAGIC = 0xAA55

    def get_version(self):
        return self.read_number(32, 2)

    def get_id_version(self):
        w = self.read_number(0, 2)
        if w == self.MAGIC:
            adapter_id = self.read_string(16, 8)
            version = self.get_version()
            #logging.getLogger().debug("adapter_id: %s, ver: %s", (adapter_id, version))
            if adapter_id == None or version == None:
                return None
            return (adapter_id, version)
        else:
            return None

    def _read_datetime(self, addr):
        arr = self.read_array(addr, 6)
        if arr[0] < 30 and arr[1] >= 1 and arr[1] <= 12 and arr[2] >= 1 and arr[2] <= 31 and arr[3] < 24 and arr[4] < 60 and arr[5] < 60:
            return datetime.datetime(2000+arr[0], arr[1], arr[2], arr[3], arr[4], arr[5])
        else:
            return None

    def _write_datetime(self, addr, dt):
        if dt != None:
            arr = [
                dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second
            ]
            if arr[0] < 2000:
                arr[0] = 0
            else:
                arr[0] = arr[0] - 2000
        else:
            arr = [0, 0, 0, 0, 0, 0]
        self.write_array(addr, arr)

    def reset(self, addr, len):
        arr = []
        for i in range(0, len):
            arr.append(0xFF)
        self.write_array(addr, arr)

    def erase(self):
        self.reset(self.HEADER_ADDR, self.HEADER_SIZE)
        self.reset(self.CUSTOM_ADDR, self.CUSTOM_SIZE)

    def read_data(self, addr, map):
        res  = {}
        for item in map:
            if item[0] != None:
                if item[1].upper() == "STRING":
                    res[item[0]] = self.read_string(addr, item[2])
                elif item[1] == "int":
                    res[item[0]] = self.read_number(addr, item[2], True)
                elif item[1] == "number":
                    res[item[0]] = self.read_number(addr, item[2])
                elif item[1] == "datetime":
                    res[item[0]] = self._read_datetime(addr)
            addr += item[2]
        return res

    def write_data(self, addr, map, data):
        for item in map:
            if item[0] != None and item[0] in data:
                if item[1] == "STRING":
                    self.write_string(addr, data[item[0]].upper(), item[2])
                elif item[1] == "string":
                    self.write_string(addr, data[item[0]], item[2])
                elif item[1] in ["int", "number"]:
                    self.write_number(addr, data[item[0]], item[2])
                elif item[1] == "datetime":
                    self._write_datetime(addr, data[item[0]])
            addr += item[2]

    def read_header(self):
        return self.read_data(self.HEADER_ADDR, self.HEADER_MAP)

    def write_header(self, hdr):
        self.write_number(0, self.MAGIC, self.HEADER_MAP[0][2])
        self.write_data(self.HEADER_ADDR, self.HEADER_MAP, hdr)

    def read_custom(self):
        return self.read_data(self.CUSTOM_ADDR, self.CUSTOM_MAP)

    def write_custom(self, data):
        return self.write_data(self.CUSTOM_ADDR, self.CUSTOM_MAP, data)

class GulpAdapterMemory(GulpBoardMemory):

    def create_adapter_memory(self, adapter_class):
        res = adapter_class.BOARD_MEMORY_CLASS(self._mainboard, self._i2c_addr, self._page_size)
        return res

    def get_adapter_custom(self, adapter):
        adapter_memory = self.create_adapter_memory(type(adapter))
        res = adapter_memory.read_custom()
        logging.getLogger().debug("%s custom data: %s", type(adapter).__name__, res)
        return res

## Add to inheritance for all AOT adapter. It enabvles to implement light box internally in Adapte
class GulpLightSupportMixin:
    LightAdapterClass: type | None = None

## To get memory instance from xboard instance
class GulpAdapterMemorySelectorMixin:
    def get_memory(self):
        pass

class GulpAdapterAotMemorySelectorMixin:
    def get_memory(self):
        return self._xboard._aot_memory

class GulpAdapterLightMemorySelectorMixin:
    def get_memory(self):
        return self._xboard._light_memory

class GulpAdapterAotLightMemorySelectorMixin:
    def get_memory(self):
        return self._xboard._aot_light_memory

## Adapter for Nikon SA-21 with unipolar 5V stepper motor
class GulpNikonStepperMotorAdapterMemory(GulpAdapterMemory):

    # TODO: speed is higher for v102, board_tool does not work with version so all options are here
    CUSTOM_MAP = [
        ("backlash_compensation", "int", 2, "Backlash compensation", NikonStepperMotorAdapter._BACKLASH_COMPENSATION),
        ("speed1", "number", 2, "Speed1 in mm/100/sec", int(100*NikonStepperMotorAdapter._SPEED_TO_FREQ[0]/NikonStepperMotorAdapter._STEPS_PER_MM)),
        ("speed2", "number", 2, "Speed2 in mm/100/sec", int(100*NikonStepperMotorAdapter._SPEED_TO_FREQ[1]/NikonStepperMotorAdapter._STEPS_PER_MM)),
        ("speed3", "number", 2, "Speed3 in mm/100/sec", int(100*NikonStepperMotorAdapter._SPEED_TO_FREQ[2]/NikonStepperMotorAdapter._STEPS_PER_MM)),
        ("speed4", "number", 2, "Speed4 in mm/100/sec", int(100*NikonStepperMotorAdapter._SPEED_TO_FREQ[3]/NikonStepperMotorAdapter._STEPS_PER_MM)),
        ("acceleration", "int", 2, "Max.acceleration mm/100/sec^2", 5000),
    ]

class GulpNikonStepperMotorAdapter(NikonStepperMotorAdapter, GulpLightSupportMixin, GulpAdapterAotMemorySelectorMixin):
    ID = "NIKON"
    BOARD_MEMORY_CLASS = GulpNikonStepperMotorAdapterMemory

    def __init__(self, xboard):
        super().__init__(xboard)
        custom = self.get_memory().get_adapter_custom(self)
        self._backlash["compensation"] = custom["backlash_compensation"]
        arr = []
        for i in range(1, 5):
            speed = custom["speed"+str(i)]
            if speed != None:
                arr.append(speed/100*NikonStepperMotorAdapter._STEPS_PER_MM)
            else:
                arr.append(None)
        self._SPEED_TO_FREQ = (arr[0], arr[1], arr[2], arr[3])
        if custom["acceleration"] > 0:
            self._ACCELERATION = custom["acceleration"]/100*NikonStepperMotorAdapter._STEPS_PER_MM

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["psu_sensor"] = {}
        return result

class GulpNikonStepperMotorAdapter_0103(GulpNikonStepperMotorAdapter):

    def __init__(self, xboard):
        super().__init__(xboard)
        caps = self._xboard.get_capabilities()
        self._aot_detection = caps["aot_detection"]

    def _do_on_start(self, direction):
        super()._do_on_start(direction)
        self._xboard.set_io_state("nikon_psu", 1)

    def _do_on_stop(self, next_direction):
        super()._do_on_stop(next_direction)
        if next_direction == 0:
            self._xboard.set_io_state("nikon_psu", 0)

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_5"] = {
            "name": "nikon_psu",
        }
        return result

    def _check_adapter_ready(self):
        """
            Check if adapter is ready
        """
        if not self._is_drive_plugged():
            raise DigitizerError("Adapter is not detected")

    def get_capabilities(self):
        result = super().get_capabilities()
        result["motorized"] = self._is_drive_plugged()
        return result

    def _is_drive_plugged(self):
        return not self._aot_detection or self._xboard.get_io_state("detect_aot")


## Motorized adapter with 24V bipolar stepper motor controlled by STEP/DIR interface
class GulpStepperMotorAdapterMemory(GulpAdapterMemory):
    DRIVER_A4988 = 0
    DRIVER_DRV8825 = 1
    DRIVER_TMC2208_COMP = 2
    DRIVER_TMC2208_UART = 3

    CUSTOM_MAP = [
        ("driver", "number", 1, "Driver", DRIVER_TMC2208_COMP, {DRIVER_A4988: "A4988", DRIVER_DRV8825: "DRV8825", DRIVER_TMC2208_COMP: "TMC2208 (compatible)", DRIVER_TMC2208_UART: "TMC2208 (UART mode TBD)",}),
        ("gear1", "number", 1, "Wheel 1 teeth numberx", 12, [12, 16, 20]),
        ("gear2", "number", 1, "Wheel 2 teeth number", 20, [12, 16, 20]),
        ("steps_per_revolution", "number", 2, "Steeper number of steps per revolution", 200),
        ("microstepping", "number", 1, "Microstepping", 2, {0: "full", 1: "half", 2: "/4", 3: "/8", 4: "/16"}),  # for hight speed frequency is to high so think about reasonable MS
        ("wheel_diameter", "number", 2, "Wheel diameter in mm/100", 1280),
        ("speed1", "number", 2, "Speed1 in mm/100/sec", 100),
        ("speed2", "number", 2, "Speed2 in mm/100/sec", 600),
        ("speed3", "number", 2, "Speed3 in mm/100/sec", 1500),
        ("speed4", "number", 2, "Speed4 in mm/100/sec", 3000),
        ("acceleration", "int", 2, "Max.acceleration mm/100/sec^2", 5000),
        ("front_sensor_distance", "int", 2, "Front sensor distance", 4500),
        ("rear_sensor_distance", "int", 2, "Rear sensor distance", 4900),
        ("backlash_compensation", "int", 2, "Backlash compensation", -1),
        ("selenoid", "number", 1, "Flattening press driven by selenoinds, (1 = sequence, 2=one pulse)", 1),
        ("reverse_dir", "number", 1, "Reverse sense of motor rotation", 0),
        ("sensing_resistor", "number", 2, "Sensing resistor in milliohms", 100),
        ("run_current", "number", 2, "Motor run current in mA RMS (0 = potentiometer)", 850),
        ("hold_current", "number", 2, "Motor hold current in mA RMS (0 = run current)", 400),

    ]

class GulpStepperMotorAdapter(StepperMotorAdapter, GulpLightSupportMixin, GulpAdapterAotMemorySelectorMixin):
    ID = "STEPPER"
    BOARD_MEMORY_CLASS = GulpStepperMotorAdapterMemory

    #_GEAR1 = 16
    #_GEAR2 = 20
    #_WHEEL_DIAMETER_IN_MM = 12
    #_STEPS_PER_REVOLUTION = 200
    #_SPEED_IN_MM_PER_SECS = (5, 30, 40, 70)
    #_MICROSTEPPING = 3
    #_STEPS_PER_MM = 1 / (_WHEEL_DIAMETER_IN_MM * 3.14159 * _GEAR1 / _GEAR2 / _STEPS_PER_REVOLUTION) * (1 << _MICROSTEPPING)
    #_BACKLASH_COMPENSATION = -1

    def __init__(self, xboard):
        super().__init__(xboard)
        custom = self.get_memory().get_adapter_custom(self)
        self._DRIVER = custom["driver"]
        self._MICROSTEPPING = custom["microstepping"]
        match self._DRIVER:
            case GulpStepperMotorAdapterMemory.DRIVER_TMC2208_COMP:
                # TMC driver in legacy mode has range 1/2 - 1/16
                if self._MICROSTEPPING == 0:
                    self._MICROSTEPPING = 1
            case GulpStepperMotorAdapterMemory.DRIVER_TMC2208_UART:
                # range 1/1 - 1/256
                if self._MICROSTEPPING > 8:
                    self._MICROSTEPPING = 8
                run_current = custom.get("run_current", 0)
                self._tmc_analog_current = run_current in (None, 0, 0xffff)
                self._tmc_vsense = 0
                self._tmc_toff = 3  # fallback if the driver is already disabled
                irun = ihold = 31
                if not self._tmc_analog_current:
                    sensing_resistor = custom.get("sensing_resistor", 0)
                    if sensing_resistor in (None, 0, 0xffff):
                        raise DigitizerError("TMC software current requires a sensing resistor value")
                    hold_current = custom.get("hold_current", 0)
                    if hold_current in (None, 0, 0xffff):
                        hold_current = run_current
                    hold_current = min(hold_current, run_current)
                    # Datasheet section 9: I_RMS = (CS+1)/32 * V_FS / (Rsense+0.030) / sqrt(2).
                    resistance = sensing_resistor / 1000 + 0.030
                    # Prefer the 180 mV range when it can supply the requested current.
                    self._tmc_vsense = int(run_current / 1000 <= 0.180 / resistance / math.sqrt(2))
                    voltage = 0.180 if self._tmc_vsense else 0.325
                    scale = 32 * math.sqrt(2) * resistance / (1000 * voltage)
                    irun = max(0, min(31, round(run_current * scale) - 1))
                    ihold = max(0, min(irun, round(hold_current * scale) - 1))
                # IHOLD_IRUN is write-only. In analog mode both scales are full;
                # a hold current in mA cannot be calculated without knowing VREF.
                self._tmc_ihold_irun = (4 << 16) | (irun << 8) | ihold
            case _:
                # range 1/1 - 1/8
                if self._MICROSTEPPING > 3:
                    self._MICROSTEPPING = 3
        try:
            self._STEPS_PER_MM = 1/ (custom["wheel_diameter"]/100 * 3.14159 * custom["gear1"] / custom["gear2"] / custom["steps_per_revolution"]) * (1<<self._MICROSTEPPING)
            logging.getLogger().debug("wheel diameter: %s, circ: %s, dist per motor rev: %s, dist per step: %s, dist per mstep: %s, " %
                                  (custom["wheel_diameter"]/100, custom["wheel_diameter"]/100*3.14159,
                                   custom["wheel_diameter"]/100 * 3.14159 * custom["gear1"] / custom["gear2"],
                                   custom["wheel_diameter"]/100 * 3.14159 * custom["gear1"] / custom["gear2"] / custom["steps_per_revolution"],
                                   custom["wheel_diameter"]/100 * 3.14159 * custom["gear1"] / custom["gear2"] / custom["steps_per_revolution"] / (1<<self._MICROSTEPPING),
                                  ))
        except:
            # when wrong value in EEPROM
            self._STEPS_PER_MM = 1
            pass
        self._backlash["compensation"] = custom["backlash_compensation"]
        self._sensor_distance = {
            "front": custom["front_sensor_distance"]/100,
            "rear": custom["rear_sensor_distance"]/100,
        }
        self._SPEED_IN_MM_PER_SECS = (custom["speed1"]/100, custom["speed2"]/100, custom["speed3"]/100, custom["speed4"]/100)
        self._ACCELERATION_IN_MM_PER_SECS2 = custom["acceleration"]/100
        self._SELENOID = custom["selenoid"]
        self._REVERSE_DIR = custom["reverse_dir"] == 1

        logging.getLogger().debug("driver: %s, ms: %s, steps_per_mm: %s, speed: %s, interval#0: %s" % (self._DRIVER, self._MICROSTEPPING, self.get_steps_per_mm(), self._SPEED_IN_MM_PER_SECS, self._get_stepper_params(1)))

    def _initialize_io_map(self):
        super()._initialize_io_map()
        self._step_output_num = self._xboard._io_map["stepper_step"]["num"]
        self._xboard.set_io_state("stepper_sleep", True)

    def reset(self):
        super().reset()
        self._xboard.set_io_state("stepper_sleep", True)

    def get_steps_per_mm(self):
        return self._STEPS_PER_MM

    def _get_stepper_params(self, speed):
        freq = self._SPEED_IN_MM_PER_SECS[abs(speed)-1] * self.get_steps_per_mm() * 2 # step signal has has half freq
        return (freq, self._ACCELERATION_IN_MM_PER_SECS2 * self.get_steps_per_mm() * 2)

    def _tmc_22xx_cal_crc(self, buf):
        # Polynomial 0x07, initial CRC 0; process each byte LSB first.
        crc = 0
        for byte in buf:
            for _ in range(8):
                feedback = (crc >> 7) ^ (byte & 1)
                crc = ((crc << 1) ^ (0x07 if feedback else 0)) & 0xff
                byte >>= 1
        return crc

    def _tmc_22xx_write_read(self, register, value=None, mask=None):
        """Mask uses register bit positions; masked writes need a readable register.

        The caller must serialize a masked read/modify/write pair. Transport
        handles echo/timeouts; IFCNT verification belongs to the calling code.
        """
        if not isinstance(register, int) or not 0 <= register <= 0x7f:
            raise ValueError("TMC register must be in range 0x00..0x7f")
        if value is not None and (not isinstance(value, int) or not 0 <= value <= 0xffffffff):
            raise ValueError("TMC value must be an unsigned 32-bit integer")
        if mask is not None:
            if value is None:
                raise ValueError("TMC mask is only valid for writes")
            if not isinstance(mask, int) or not 0 <= mask <= 0xffffffff:
                raise ValueError("TMC mask must be an unsigned 32-bit integer")
        if value is not None:
            if register == 0x04:
                raise ValueError("TMC OTP programming is not supported")
            if mask is not None:
                old_val = self._tmc_22xx_write_read(register)
                value = (value & mask) | (old_val & ~mask)
            buf = bytearray((0x05, 0x00, register | 0x80))
            buf.extend(value.to_bytes(4, "big"))
        else:
            buf = bytearray((0x05, 0x00, register))
        buf.append(self._tmc_22xx_cal_crc(buf))
        reply = self._xboard._mainboard.uart_write_read(bytes(buf), 0 if value is not None else 8)
        if value is not None:
            return None
        if reply is None or len(reply) != 8:
            raise DigitizerError("UART error (expected 8-byte TMC reply)")
        if reply[0] != 0x05 or reply[1] != 0xff or reply[2] != register:
            raise DigitizerError("UART error (wrong TMC reply header/register)")
        if reply[7] != self._tmc_22xx_cal_crc(reply[:7]):
            raise DigitizerError("UART error (wrong CRC)")
        return int.from_bytes(reply[3:7], "big")

    def _do_on_start(self, direction):
        #logging.getLogger().debug("STEPPER: do_on_start: %s", dir)
        match self._DRIVER:
            case GulpStepperMotorAdapterMemory.DRIVER_TMC2208_COMP:
                # MS1 MS0 ... 00=1/8, 01=1/2, 10=1/4, 11=1/16
                self._xboard.set_io_state("stepper_ms0", self._MICROSTEPPING in (1, 4))
                self._xboard.set_io_state("stepper_ms1", self._MICROSTEPPING in (2, 4))
            case GulpStepperMotorAdapterMemory.DRIVER_TMC2208_UART:
                # CHOPCONF: MRES=8 is fullstep, MRES=0 is 1/256; DEDGE=0 (rising edge only).
                self._tmc_22xx_write_read(0x6C, (8 - self._MICROSTEPPING) << 24, (0xF << 24) | (1 << 29))
                # GCONF.mstep_reg_select: use MRES instead of the MS pins.
                self._tmc_22xx_write_read(0x00, 1 << 7, 1 << 7)
            case _:
                self._xboard.set_io_state("stepper_ms0", (self._MICROSTEPPING & 0x1) != 0)
                self._xboard.set_io_state("stepper_ms1", (self._MICROSTEPPING & 0x2) != 0)
        self._xboard.set_io_state("stepper_dir", direction <= 0 if not self._REVERSE_DIR else direction > 0)
        # self._xboard._set_io_state("stepper_step", False)
        self._xboard.set_io_state("stepper_sleep", False)
        self._motor_home_pos = 0  # motor should be in home position

    def _do_on_stop(self, next_direction):
        powered_on_stop = self._DRIVER in (GulpStepperMotorAdapterMemory.DRIVER_TMC2208_COMP, GulpStepperMotorAdapterMemory.DRIVER_TMC2208_UART)
        if powered_on_stop:
            # driver has standstill power reduction so we can leave it powered when film is detected
            if self._film_sensing["state"]["controlled"]:
                return

        #logging.getLogger().debug("STEPPER: do_on_stop(%s)", next_direction)
        if next_direction == 0:
            # driver goes to sleep and stops feeding windings so axis turns likely to nearest full step
            # or turns when wake up. So we need round motor position to home position
            # A4988 and DRV8825 have home when both winding has 70% current, angle 45°
            # TMCxxxx driver has standstill power down so we do not care about position
            if self._MICROSTEPPING != 0 and not powered_on_stop:
                home_pos = 1 << (self._MICROSTEPPING - 1)   # Allegro has home index it half and seems it is the most stable index for our reasons
                logging.getLogger().debug("Homing: %s" % (self._motor_home_pos))
                while self._motor_home_pos != home_pos:
                    self._do_step_impl()
                    time.sleep(self._motor_job._interval.total_seconds())
            # now we can smoothly switch of current
            self._xboard.set_io_state("stepper_sleep", True)
            # a pause to allow motor stabilize, when microstepping there is movement between poles when switched off
            # there might be picture shift because of e-shutter. Maybe also inertia has a role
            time.sleep(0.15)
            # logging.getLogger().debug("STEPPER: motor decayed")

    def _do_step_impl(self):
        #logging.getLogger().debug("do step")
        state = self._xboard._get_gpio(self._step_output_num)
        if not state:  # step proceed on 0->1 edge
            self._adjust_motor_position(self._motor_current_dir > 0)
            if self._MICROSTEPPING > 0:
                steps_per_full = 1 << self._MICROSTEPPING
                if self._motor_current_dir > 0:
                    if self._motor_home_pos < steps_per_full - 1:
                        self._motor_home_pos += 1
                    else:
                        self._motor_home_pos = 0
                else:
                    if self._motor_home_pos > 0:
                        self._motor_home_pos -= 1
                    else:
                        self._motor_home_pos = steps_per_full - 1

        self._xboard._set_gpio(self._step_output_num, not state)

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result |= {
            "in_out_3": {
                "name": "stepper_ms0",
            },
            "in_out_4": {
                "name": "stepper_ms1",
            },
            "in_out_6": {
                "name": "stepper_step",
            },
            "in_out_2": {
                "name": "stepper_dir",
            },
            "in_out_1": {
                "name": "stepper_sleep",
                "negative": True,
            },
            "in_out_5": {
                "name": "stepper_vref",
                "unused": True,
            },
         }
        result["psu_sensor"] = {}
        result["sensor_r"] = {}
        result["sensor_f"] = {}
        result["sensor_m"] = {}
        return result


class GulpStepperMotorAdapter_0101(GulpStepperMotorAdapter):

    def reset(self):
        super().reset()
        self._xboard.set_io_state("stepper_step", False)
        self._xboard.set_io_state("stepper_enable", False)

    def _do_on_start(self, direction):
        super()._do_on_start(direction)
        self._xboard.set_io_state("stepper_enable", True)

    def _do_on_stop(self, next_direction):
        super()._do_on_stop(next_direction)
        if next_direction == 0:
            self._xboard.set_io_state("stepper_step", False)
            self._xboard.set_io_state("stepper_enable", False)

    def _set_stepper_sleep(self, name, val):
        chopconf = self._tmc_22xx_write_read(0x6C)
        if chopconf & 0xF:
            self._tmc_toff = chopconf & 0xF
        # Keep outputs off while changing the current reference and scaling.
        self._tmc_22xx_write_read(0x6C, chopconf & ~0xF)
        if self._tmc_22xx_write_read(0x6C) & 0xF:
            raise DigitizerError("TMC could not disable motor outputs")
        if val:
            return

        ifcnt = self._tmc_22xx_write_read(0x02) & 0xff
        self._tmc_22xx_write_read(0x6C, self._tmc_vsense << 17, 1 << 17)
        # pdn_disable=1, external Rsense, and VREF or internal current reference.
        self._tmc_22xx_write_read(0x00, (1 << 6) | int(self._tmc_analog_current), (1 << 6) | 3)
        self._tmc_22xx_write_read(0x10, self._tmc_ihold_irun)
        self._tmc_22xx_write_read(0x11, 20)  # TPOWERDOWN: about 0.44 s at 12 MHz
        # Includes write-only registers; echo alone does not acknowledge a write.
        if ((self._tmc_22xx_write_read(0x02) - ifcnt) & 0xff) != 4:
            raise DigitizerError("TMC current configuration was not accepted")
        self._tmc_22xx_write_read(0x6C, self._tmc_toff, 0xF)

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_1"] = {
            "name": "stepper_enable",
            "negative": True,
        }
        if self._DRIVER == GulpStepperMotorAdapterMemory.DRIVER_TMC2208_UART:
            result["in_out_3"] = {
                "type": "uart",
                "name": "stepper_tx",
                "dir": "o",
                "echo": True,
            }
            result["in_out_5"] = {
                "type": "uart",
                "name": "stepper_rx",
                "dir": "i",
            }
            result["in_out_4"] = {
                "name": "stepper_ms1",
                "unused": True,
            }
            result["in_out_sleep"] = {
                "type": "virtual",
                "name": "stepper_sleep",
                "setter": self._set_stepper_sleep,
                "init": True,
                "adapter_only": True,
            }
        else:
            result["in_out_4"] = {
                "name": "stepper_ms0",
            }
            result["in_out_5"] = {
                "name": "stepper_ms1",
            }
            result["in_out_3"] = {
                "name": "stepper_sleep",
                "negative": True,
            }
        return result

class GulpStepperMotorAdapter_0103(GulpStepperMotorAdapter_0101):
    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_1"]["negative"] = False  # there is transistor which negates
        return result

class GulpStepperMotorAdapter_0105(GulpStepperMotorAdapter_0103):
    _FLATTENING_TIMER = "stepper.flattening"

    def __init__(self, xboard):
        super().__init__(xboard)
        self._flattening_state = None
        self._last_flattening_change = None
        self.props.set("FP_AUTO", False)  # control press
        self.props.set("FP_TRUST_INTERVAL", 30.0)  # do not believe flattening state forever
        self.props.set("FP_PRESS_DELAY", 10.0)   # wait some time till press down when stopped
        self.props.set("FP_BACKLIGHT_OFF", False)  # switch off light to reduce power load at 24V
        self.props.set("FP_SELENOID_PULSE_SEQUENCE_MS", (90, 60, 40, 50, 40, ))  # selenoid timing, depends on RC time constant, use oscilloscope to tune, aim is Vds=0V, ie.open max.current
        self.props.set("FP_SELENOID_PULSE_MS", (250, ))  # fallback for drivers without capacitor

    def close(self):
        self._xboard._cancel_timer(self._FLATTENING_TIMER)
        super().close()

    def flatten_plane(self, enable):
        enable = int(enable) > 0
        #logging.getLogger().debug("Flatten_plane(%s)" % (enable))
        self._xboard._cancel_timer(self._FLATTENING_TIMER)
        if enable != self._flattening_state:
            if enable and self._motor_current_dir != 0:
                raise DigitizerError("Film transport is in progress")
            self._do_pull_selenoid(enable)

    def _do_on_start(self, direction):
        if self.props.get("FP_AUTO"):
            if self._flattening_state or self._last_flattening_change == None or default_timer() - self._last_flattening_change > self.props.get("FP_TRUST_INTERVAL"):
                self._xboard._cancel_timer(self._FLATTENING_TIMER)
                self._do_pull_selenoid(False)
        super()._do_on_start(direction)

    def _do_on_stop(self, next_direction):
        super()._do_on_stop(next_direction)
        if next_direction == 0:
            if self.props.get("FP_AUTO"):
                delay = self.props.get("FP_PRESS_DELAY")
                if delay == 0:
                    self._xboard._cancel_timer(self._FLATTENING_TIMER)
                    self._do_pull_selenoid(True)
                elif delay > 0:
                    self._xboard._add_and_start_timer(self._FLATTENING_TIMER, Timer(delay, self._flatten_on_handler))

    def _flatten_on_handler(self, *args, **kwargs):
        self._do_pull_selenoid(True)
        self._xboard._finalize_timer(self._FLATTENING_TIMER)

    def _precise_sleep(self, sec):
        target = time.perf_counter_ns() + sec*1e+9
        while target > time.perf_counter_ns():
            pass

    def _tmc_22xx_restore_index(self, target, step_state, chopconf):
        # Keep the solenoid direction selected: correction pulses also reach it.
        ioin = self._tmc_22xx_write_read(0x06)
        if not ioin & 1:  # physical ENN must disable the motor bridges
            raise DigitizerError("Cannot restore TMC index while motor is enabled")
        if chopconf & ((1 << 28) | (1 << 29)):
            raise DigitizerError("TMC index restore requires INTPOL=0 and DEDGE=0")
        gconf = self._tmc_22xx_write_read(0x00)
        if gconf & (1 << 7):  # mstep_reg_select
            mres = (chopconf >> 24) & 0xf
            if mres > 8:
                raise DigitizerError("Invalid TMC microstep resolution")
            increment = 1 << mres
        else:
            # First solenoid operation can precede UART microstep configuration.
            # MS2/MS1 = 00: /8, 01: /2, 10: /4, 11: /16.
            increment = (32, 128, 64, 16)[(ioin >> 2) & 3]
        decreasing = bool(ioin & (1 << 9)) ^ bool(gconf & (1 << 3))
        current = self._tmc_22xx_write_read(0x6A)
        delta = ((current - target) if decreasing else (target - current)) % 1024
        count, remainder = divmod(delta, increment)
        if remainder:
            raise DigitizerError(f"TMC index {target} is unreachable from {current} at increment {increment}")
        # At most one electrical period. Each complete cycle has one rising edge
        # and restores STEP, regardless of its original level or IO inversion.
        for _ in range(count):
            self._xboard.set_io_state("stepper_step", not step_state)
            self._precise_sleep(0.00001)
            self._xboard.set_io_state("stepper_step", step_state)
            self._precise_sleep(0.00001)
        actual = self._tmc_22xx_write_read(0x6A)
        if actual != target:
            raise DigitizerError(f"TMC index restore failed: expected {target}, received {actual}")

    def _do_pull_selenoid(self, down):
        # logging.getLogger().debug("pull_selenoid(%s / %s)" % (down, self._SELENOID))
        if self._SELENOID:

            save_enable = self._xboard.get_io_state("stepper_enable")
            save_step = self._xboard.get_io_state("stepper_step")
            save_dir = self._xboard.get_io_state("stepper_dir")
            # Solenoid PWM also advances the driver's index, even in fullstep.
            stepper_index = None
            saved_intpol = 0

            color = self._xboard.get_current_backlight_color() if self.props.get("FP_BACKLIGHT_OFF") else None
            try:
                self._xboard.set_io_state("stepper_enable", False)
                self._xboard.set_io_state("stepper_step", False)  # start sequence always the same way
                if self._DRIVER == GulpStepperMotorAdapterMemory.DRIVER_TMC2208_UART:
                    if not self._tmc_22xx_write_read(0x06) & 1:
                        raise DigitizerError("Motor ENN is not disabled before solenoid operation")
                    chopconf = self._tmc_22xx_write_read(0x6C)
                    if chopconf & (1 << 29):
                        raise DigitizerError("Solenoid index restore requires TMC DEDGE=0")
                    # Freeze interpolation before saving MSCNT; otherwise it can
                    # continue advancing between UART reads and correction pulses.
                    saved_intpol = chopconf & (1 << 28)
                    if saved_intpol:
                        self._tmc_22xx_write_read(0x6C, 0, 1 << 28)
                        chopconf = self._tmc_22xx_write_read(0x6C)
                        if chopconf & (1 << 28):
                            raise DigitizerError("Failed to disable TMC interpolation")
                    stepper_index = self._tmc_22xx_write_read(0x6A)
                if color != None:
                    self._xboard.set_backlight()

                self._xboard.set_io_state("stepper_dir", not down)
                pulse_timing = self.props.get("FP_SELENOID_PULSE_SEQUENCE_MS") if self._SELENOID == 1 else self.props.get("FP_SELENOID_PULSE_MS")
                #logging.getLogger().debug(f"pull_selenoid({down}), SEQUENCE: {pulse_timing}")
                level = True
                for pulse_width in pulse_timing:
                    self._xboard.set_io_state("stepper_step", level)
                    self._precise_sleep(pulse_width/1000)
                    level = not level

                self._xboard.set_io_state("stepper_step", save_step)
                if stepper_index is not None:
                    self._tmc_22xx_restore_index(stepper_index, save_step, chopconf)
                    if saved_intpol:
                        self._tmc_22xx_write_read(0x6C, saved_intpol, 1 << 28)
                        if not self._tmc_22xx_write_read(0x6C) & saved_intpol:
                            raise DigitizerError("Failed to restore TMC interpolation")
                    if self._tmc_22xx_write_read(0x6A) != stepper_index:
                        raise DigitizerError("TMC index changed after restoring interpolation")

                self._xboard.set_io_state("stepper_dir", save_dir)  # revert direction later not to move with wrong selenoid
                self._xboard.set_io_state("stepper_enable", save_enable)
            except Exception:
                # Do not energize the motor at an unverified electrical position.
                # Stop solenoid drive before changing its direction.
                self._flattening_state = None
                self._last_flattening_change = None
                self._xboard.set_io_state("stepper_enable", False)
                self._xboard.set_io_state("stepper_step", False)
                self._xboard.set_io_state("stepper_dir", save_dir)
                if saved_intpol:
                    try:
                        self._tmc_22xx_write_read(0x6C, saved_intpol, 1 << 28)
                    except Exception:
                        logging.getLogger().exception("Could not restore TMC interpolation after solenoid failure")
                raise
            finally:
                if color != None:
                    save_bl_auto_off = self._xboard.props.get("BL_AUTO_OFF_ENABLE")
                    self._xboard.props.set("BL_AUTO_OFF_ENABLE", False)
                    try:
                        self._xboard.set_backlight(color=color, revert=True)
                    finally:
                        self._xboard.props.set("BL_AUTO_OFF_ENABLE", save_bl_auto_off)

            self._last_flattening_change = default_timer()
        self._flattening_state = down

    def get_capabilities(self):
        result = super().get_capabilities()
        result["flattening"] = int(self._SELENOID > 0)
        return result


## Manual sledge adapter with own preview light box

class GulpManualAdapterMemory(GulpAdapterMemory):

    CUSTOM_MAP = [
        ("max_backlight", "number", 1, "Max.backlight pwm, (0..100)", 64),
    ]

class GulpManualAdapter(Adapter, GulpLightSupportMixin, GulpAdapterAotMemorySelectorMixin):
    ID = "MANUAL"
    BOARD_MEMORY_CLASS = GulpManualAdapterMemory

    def __init__(self, xboard):
        super().__init__(xboard)
        custom = self.get_memory().get_adapter_custom(self)
        self._max_backlight = custom["max_backlight"]
        self._save_backlight_color = self._xboard.get_current_backlight_color()
        if self._save_backlight_color == None or self._save_backlight_color == "preview":
            self._save_backlight_color = "white"
        self._xlight = self._save_backlight_color == "preview"
        self._last_sensor_states = None
        self._shot_ready = False

    def get_state(self, force=False):
        result = {
            "frame_ready": self._shot_ready,
        }
        return result

    def on_gpio_change(self, source):
        """
            Sensor state has changed
        """
        logging.getLogger().debug("%s" % __name__)
        super().on_gpio_change(source)
        self._xboard._get_xio(True)
        input_names = ["sensor_f", "sensor_r", "sensor_m"]
        inputs = self._xboard.get_io_states(input_names)
        logging.getLogger().debug("sensor states: %s" % inputs)
        if inputs == self._last_sensor_states:
            return
        self._last_sensor_states = inputs
        # TODO: adjust backlight

        color = self._xboard.get_current_backlight_color()
        is_backlight = color != None and color != "preview"
        is_preview = color == "preview"
        if is_backlight and not inputs["sensor_f"]:
            # backlight till front sensor
            self._save_backlight_color = color
            self._xboard.set_backlight()
        elif is_preview and inputs["sensor_f"] and not inputs["sensor_r"]:
            # moving back interrupts front sensor first but it may be interrupted by film strip so wait for rear sensor is off
            self._xboard.set_backlight()
        elif not is_preview and not is_backlight and not inputs["sensor_f"] and inputs["sensor_r"] and not inputs["sensor_m"]:
            # also sensor_m because finger over ra sensor can unintetionally switch on preview during movement
            self._xboard.set_backlight(color="preview", revert=True)
        elif not is_preview and not is_backlight and inputs["sensor_f"] and not inputs["sensor_m"]: # and not inputs["sensor_r"]:
            self._xboard.set_backlight(color=self._save_backlight_color, revert=True)
        if not self._shot_ready and inputs["sensor_f"] and not inputs["sensor_m"] and not inputs["sensor_r"]:
            self._shot_ready = True
        elif self._shot_ready and not (inputs["sensor_f"] and not inputs["sensor_m"]):
            self._shot_ready = False

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "preview_backlight": True,
            "preview_backlight_control": True,
        }
        return result

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["led_preview"] = {}
        result["psu_sensor"] = {}
        result["sensor_r"] = {}
        result["sensor_f"] = {}
        result["sensor_m"] = {}
        result["led_preview"]["max_duty_cycle"] = self._max_backlight / 100
        return result

    def close(self):
        color = self._xboard.get_current_backlight_color()
        if color == "preview":
            self._xboard.set_backlight()

## Light control board
class GulpLightAdapterMemory(GulpAdapterMemory):
    LED_WHITE = 1
    LED_IR = 2
    LED_RGB = 3
    LED_RGBW = 4
    LED_RGBAW = 5

    CUSTOM_MAP = [
        ("led1", "number", 1, "LED connected to slot 1", LED_WHITE, {0: "None", 1: "White"}),
        ("led2", "number", 1, "LED connected to slot 2", 0, {0: "None", 2: "IR"}),
        ("led3", "number", 1, "LED connected to slot 3", 0, {0: "None", 3: "RGB", 4: "RGBW", 5: "RGBAW"}),
    ]

# PCA9634 8-bit 8 channel PWM driver
class PCA9634Driver:
    def __init__(self, xboard, i2c_addr):
        self._xboard = xboard
        self._i2c_addr = i2c_addr
        self._initialized = False
        self._check_init()

    def _check_init(self):
        if self._initialized:
            return
        data = [
            0, # MODE1
            0b00010101, # MODE2 Mode register 2    (totem, /oe..hi-Z)
            0, 0, 0, 0, 0, 0, 0, 0, # PWM brightness 0-7
            0xFF, # GRPPWM group duty cycle control
            0xFF, # GRPFREQ group frequency (not used)
            0x0, # LEDOUT0 LED output state 0
            0x0, # LEDOUT1 LED output state 1
        ]
        try:
            self._write_to_driver(0, data)
            data2 = self._xboard._mainboard.i2c_write_read(self._i2c_addr, [0x80 | 0], len(data))
            data2[0] = data2[0] & 0x7F
            self._initialized = data2 == data
            if not self._initialized:
                logging.getLogger().debug(f"PCA9634({self._i2c_addr:#x})  read: {data2} {data}")
                raise DigitizerError(f"PCA9634 initialization failed: {data2}")
        except:
            pass

    def _write_to_driver(self, addr, data):
        buf = [0x80 | addr] + data
        logging.getLogger().debug(f"PCA9634 ({self._i2c_addr:#x}) write: {buf}")
        self._xboard._mainboard.i2c_write_read(self._i2c_addr, buf, 0)

    # 8 channels, 8-bit value
    def set_pwm(self, pwm):
        self._check_init()
        try:
            self._write_to_driver(0x02, pwm)  # PWM addr
            # enable/disable drivers
            out = 0
            for i in (range(0, len(pwm))):
                out = out << 2
                if pwm[len(pwm)-i-1] > 0:
                    out |= 0b10
            self._write_to_driver(0x0C, [out & 0xFF, out >> 8])  # LED driver output state registers
        except:
            self._initialized = False
            raise

class GulpLightAdapter(Adapter):
    # ID = "LIGHT"
    BOARD_MEMORY_CLASS = GulpLightAdapterMemory

    def __init__(self, xboard):
        super().__init__(xboard)
        self._close_flag = False

    def set_backlight(self, color=None, exposure=None, gain={}, temp=None):
        pass

    def close(self):
        self._close_flag = True
        self._xboard.set_backlight()

    def ev_to_pwm(ev, pwm_mid=32, pwm_min=1, pwm_max=255):
        pwm = pwm_mid * (2 ** ev)
        pwm = round(pwm)
        return max(pwm_min, min(pwm, pwm_max))

    def pwm_to_ev(pwm, pwm_mid=32):
        return math.log2(pwm / pwm_mid)

class GulpGeneralLight8xPWMAdapter(GulpLightAdapter):

    def __init__(self, xboard, pca_i2c_address):
        super().__init__(xboard)
        custom = self.get_memory().get_adapter_custom(self)
        self._led = (
            custom["led1"],
            custom["led2"],
            custom["led3"]
        )
        self._driver = PCA9634Driver(xboard, pca_i2c_address)
        self._default_pwm_0ev = {}

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "white_backlight": self._led[0] == GulpLightAdapterMemory.LED_WHITE or self._led[2] in [GulpLightAdapterMemory.LED_RGBW, GulpLightAdapterMemory.LED_RGBAW, ],
            "ir_backlight": self._led[1] == GulpLightAdapterMemory.LED_IR,
            "rgb_backlight": self._led[2] in [GulpLightAdapterMemory.LED_RGB, GulpLightAdapterMemory.LED_RGBW, GulpLightAdapterMemory.LED_RGBAW, ],
            "temperature_backlight": self._led[2] == GulpLightAdapterMemory.LED_RGBAW,
            "rgbaw_backlight": self._led[2] == GulpLightAdapterMemory.LED_RGBAW,
            "backlight_control": True,
        }
        return result

    def get_backlight_pwm_status(self, color=None, exposure=None, gain={}, temp=None):
        """Logical channel PWM before any white/amber temperature split."""
        status = {}
        if color:
            pwm_from_exposure(color.split("+"), exposure, gain, self._default_pwm_0ev, diagnostics=status)
        return status

    # calc white+amver pwm  by temperature
    def _calc_temperature_pwm(self, pwm, temp, min_temp = 3000, max_temp = 5000):
        if not temp:
            pwm2 = pwm
        elif temp <= min_temp:
            pwm2 = 0
        elif temp >= max_temp:
            pwm2 = pwm
        else:
            pwm2 = int(round((temp - min_temp) / (max_temp - min_temp) * pwm))
        return (pwm2, pwm-pwm2)

    def set_backlight(self, color=None, exposure=None, gain={}, temp = None):
        if exposure is not None:
            logging.getLogger().debug(f"set_backlight({color}, {exposure}, {gain}, {temp})")
        # 0 .. res / general on/off in v0103
        # 1 .. white (standalone)
        # 2 .. ir/preview
        # 3 .. white
        # 4 .. red
        # 5 .. green
        # 6 .. blue
        # 7 .. amber
        pwm = [0, 0, 0, 0, 0, 0, 0, 0]
        if color is None:
            pass
        elif color == "white":
            pwm2 = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain, pwm_0ev=self._default_pwm_0ev)
            if self._led[0] == GulpLightAdapterMemory.LED_WHITE:
                pwm[1] = pwm2[color]
            elif self._led[2] == GulpLightAdapterMemory.LED_RGBW:
                pwm[3] = pwm2[color]
            elif self._led[2] == GulpLightAdapterMemory.LED_RGBAW:
                pwm[3], pwm[7] = self._calc_temperature_pwm(pwm2[color], temp)
        elif color in ["ir", "preview"]:
            pwm2 = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain, pwm_0ev=self._default_pwm_0ev)
            pwm[2] = pwm2[color]
        elif color in ["red+green+blue", "white+red+green+blue", "amber+white+red+green+blue"]:
            pwm2 = pwm_from_exposure(colors=color.split("+"), exposure=exposure, gain=gain, pwm_0ev=self._default_pwm_0ev)
            pwm[4] = pwm2["red"]
            pwm[5] = pwm2["green"]
            pwm[6] = pwm2["blue"]
            pwm[7] = pwm2.get("amber", 0)
            if color == "white+red+green+blue" and self._led[2] == GulpLightAdapterMemory.LED_RGBAW:
                pwm[3], pwm[7] = self._calc_temperature_pwm(pwm2.get("white", 0), temp)
            elif self._led[2] in [GulpLightAdapterMemory.LED_RGBW, GulpLightAdapterMemory.LED_RGBAW, ]:
                pwm[3] = pwm2.get("white", 0)
            elif self._led[0] == GulpLightAdapterMemory.LED_WHITE:
                pwm[1] = pwm2.get("white", 0)
        else:
            raise ValueError(f"Unknown color: {color}")
        try:
            self._driver.set_pwm(pwm)
        except:
            if not self._close_flag:
                # ignore error when destroying adapter, might have no power or so
                raise

class GulpLight8xPWMAdapter(GulpGeneralLight8xPWMAdapter, GulpAdapterLightMemorySelectorMixin):
    ID = "LGHT8PWM"

    def __init__(self, xboard):
        super().__init__(xboard, 0x6C)

class GulpLight8xPWMAdapter_0103(GulpLight8xPWMAdapter):
    # channel #0 is used for general on/off because default output level is 5V after power cycle.
    # Class code will switch off which is what we need.
    pass

class GulpAotLight8xPWMAdapter(GulpGeneralLight8xPWMAdapter, GulpAdapterAotLightMemorySelectorMixin):
    ID = "ALGH8PWM"

    def __init__(self, xboard):
        super().__init__(xboard, 0x6D)

# light implemented directly on manual120 adapter
class GulpManual120Light8xPWMAdapter(GulpGeneralLight8xPWMAdapter, GulpAdapterAotMemorySelectorMixin):

    def __init__(self, xboard):
        super().__init__(xboard, 0x6D)
        self._default_pwm_0ev = {"white": 255 / 2 ** 2.5, }

# external light box as regular AOT adapter
class GulpLightBoxAdapter(Adapter, GulpLightSupportMixin):
    ID = "LGHTBOX"
    BOARD_MEMORY_CLASS = GulpLightAdapterMemory
    LightAdapterClass = GulpManual120Light8xPWMAdapter

    TRIGGER_SENSOR = "sensor_m"

    def __init__(self, xboard):
        super().__init__(xboard)
        self._trigger_handler = ButtonHandler(self.on_trigger)

    def on_trigger(self, event_type):
        logging.getLogger().debug(f"{__name__}: event: {event_type}")
        self._xboard._call_notify_callback("input", params={"action": "TRIGGER", "event": event_type, })
        pass

    def on_gpio_change(self, source):
        """
            Sensor state has changed
        """
        self._trigger_handler.raw_change(self._xboard.get_io_state(self.TRIGGER_SENSOR))

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "external_trigger": True,
        }
        return result

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result[self.TRIGGER_SENSOR] = {}
        result["psu_sensor"] = {}
        return result

## Manual sledge adapter for middle format with own full&preview light boxes
class GulpManual120AdapterMemory(GulpAdapterMemory, GulpLightSupportMixin):

    CUSTOM_MAP = GulpLightAdapterMemory.CUSTOM_MAP + [
    ]

class GulpManual120Adapter(Adapter, GulpLightSupportMixin, GulpAdapterAotMemorySelectorMixin):
    ID = "MAN120"
    BOARD_MEMORY_CLASS = GulpManual120AdapterMemory
    LightAdapterClass = GulpManual120Light8xPWMAdapter

    def __init__(self, xboard):
        super().__init__(xboard)
        custom = self.get_memory().get_adapter_custom(self)
        self._save_backlight_color = self._xboard.get_current_backlight_color()
        if self._save_backlight_color == None or self._save_backlight_color == "preview":
            self._save_backlight_color = "white"
        self._xlight = self._save_backlight_color == "preview"
        self._last_sensor_states = None
        self._shot_ready = False

    def get_state(self, force=False):
        result = {
            "frame_ready": self._shot_ready,
        }
        return result

    def on_gpio_change(self, source):
        """
            Sensor state has changed
        """
        logging.getLogger().debug("%s" % __name__)
        super().on_gpio_change(source)
        self._xboard._get_xio(True)
        input_names = ["sensor_f", "sensor_r", "sensor_m"]
        inputs = self._xboard.get_io_states(input_names)
        logging.getLogger().debug("sensor states: %s" % inputs)
        if inputs == self._last_sensor_states:
            return
        self._last_sensor_states = inputs
        # TODO: adjust backlight

        color = self._xboard.get_current_backlight_color()
        is_backlight = color != None and color != "preview"
        is_preview = color == "preview"
        if is_backlight and inputs["sensor_m"] and inputs["sensor_r"]:
            # backlight till not middle sensor
            self._save_backlight_color = color
            self._xboard.set_backlight()
        elif is_preview and inputs["sensor_m"] and inputs["sensor_f"]:
            self._xboard.set_backlight()
        elif not is_preview and not is_backlight and not inputs["sensor_f"] and inputs["sensor_r"] and not inputs["sensor_m"]:
            self._xboard.set_backlight(color="preview", revert=True)
        elif not is_preview and not is_backlight and inputs["sensor_f"] and not inputs["sensor_r"] and not inputs["sensor_m"]:
            self._xboard.set_backlight(color=self._save_backlight_color, revert=True)
        if not self._shot_ready and inputs["sensor_f"] and not inputs["sensor_m"] and not inputs["sensor_r"]:
            self._shot_ready = True
        elif self._shot_ready and inputs["sensor_m"]:
            self._shot_ready = False

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "preview_backlight": True,
            "preview_backlight_control": True,
        }
        return result

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["led_preview"] = {}
        result["psu_sensor"] = {}
        result["sensor_r"] = {}
        result["sensor_f"] = {}
        result["sensor_m"] = {}
        return result


## First board with 20-pin header, powered by 24V. Hotplug AOT (adapter-on-top) adapters
class GulpExtensionBoardMemory(GulpBoardMemory):
    LED_WHITE = 1
    LED_IR = 2
    LED_RGB = 3

    CUSTOM_MAP = [
        ("led1", "number", 1, "LED connected to slot 1", LED_WHITE, {0: "none", LED_WHITE: "white", LED_IR: "IR"}),
        ("led2", "number", 1, "LED connected to slot 2", 0, {0: "none", LED_IR: "IR", LED_RGB: "RGB"}),
        ("pwr_button", "number", 1, "Sleep button input: 0 = GPIO4, 1 = Raspberry Pi 5 power button (onboard or externally wired)", 1),

    ]

class GulpExtensionBoard(ExtensionBoardWithI2C):
    XBOARD_MEMORY_ADDR = 0b1010100 # 24LCxx EEPROM on main board
    LIGHT_NAME = "light"
    BOARD_MEMORY_CLASS = GulpExtensionBoardMemory
    ID = "MAIN"

    def __init__(self, mainboard, callback):
        # we need memory instance early during initialization
        i2c = self._get_i2c_configuration()
        self._xboard_memory = self.BOARD_MEMORY_CLASS(mainboard, i2c["addr"]["main_eeprom"], i2c["eeprom_page_size"])
        self._aot_memory = GulpAdapterMemory(mainboard, i2c["addr"]["aot_eeprom"], i2c["eeprom_page_size"])
        self._light_memory = GulpAdapterMemory(mainboard, i2c["addr"]["light_eeprom"], i2c["eeprom_page_size"])
        self._aot_light_memory = GulpAdapterMemory(mainboard, i2c["addr"]["aot_light_eeprom"], i2c["eeprom_page_size"])
        self._custom_data = self._xboard_memory.read_custom()
        super().__init__(mainboard, callback)

    def get_xboard_class_by_version(version):
        if version == None:
            raise DigitizerError("X-board version is not defined")
        if version >= 103:
            res = GulpExtensionBoard_0103
        elif version >= 102:
            res = GulpExtensionBoard_0102
        elif version >= 101:
            res = GulpExtensionBoard_0101
        else:
            res = GulpExtensionBoard
        logging.getLogger().debug(f"Version {version} resolved as {res}")
        return res

    def get_xboard_class(mainboard):
        eeprom = GulpExtensionBoardMemory(mainboard, GulpExtensionBoard.XBOARD_MEMORY_ADDR, 1)
        # TODO: test board_id == GULP ??
        ver = eeprom.get_version()
        return GulpExtensionBoard.get_xboard_class_by_version(ver)

    def _set_backlight_impl(self, color, exposure, gain, temp):

        led_off = {"led_white": 0, "led_ir": 0, "led_preview": 0, "led_pwm": 0, }
        if color == None:
            self.set_io_states(led_off)
        elif color in ["white", "ir", "preview"]:
            pwm = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain)
            self.set_io_states(led_off | {"led_"+color: pwm[color] > 0, "led_pwm": pwm[color] / 255, })
        else:
            raise ValueError(f"Color '{color}' is not supported")

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "sleep": True,
            "hot_plug": True,
        }
        if not result["backlight_control"]:
            # do board light only when not managed by light adapter
            result |= {
                "backlight_control": True,
                "white_backlight": GulpExtensionBoardMemory.LED_WHITE in [self._custom_data["led1"], self._custom_data["led2"]],
                "ir_backlight": GulpExtensionBoardMemory.LED_IR in [self._custom_data["led1"], self._custom_data["led2"]],
            }
        return result

    def get_adapter_class_by_name(id_ver):
        id = id_ver[0]
        ver = id_ver[1]
        if id == GulpNikonStepperMotorAdapter.ID:
            if ver >= 103:
                res = GulpNikonStepperMotorAdapter_0103
            else:
                res = GulpNikonStepperMotorAdapter
        elif id == GulpStepperMotorAdapter.ID:
            if ver >= 105:
                res = GulpStepperMotorAdapter_0105
            elif ver >= 103:
                res = GulpStepperMotorAdapter_0103
            elif ver >= 101:
                res = GulpStepperMotorAdapter_0101
            else:
                res = GulpStepperMotorAdapter
        elif id == GulpManualAdapter.ID:
            res = GulpManualAdapter
        elif id == GulpManual120Adapter.ID:
            res = GulpManual120Adapter
        elif id == GulpLightBoxAdapter.ID:
            res = GulpLightBoxAdapter
        elif id == GulpLight8xPWMAdapter.ID:
            if ver >= 103:
                res = GulpLight8xPWMAdapter_0103
            else:
                res = GulpLight8xPWMAdapter
        elif id == GulpAotLight8xPWMAdapter.ID:
            res = GulpAotLight8xPWMAdapter
        else:
            res = None
        logging.getLogger().debug("Id: %s resolved as %s" % (id_ver, res))
        return res

    def _get_connected_adapter_class_impl(self):
        adapters = {}
        adapter_class = None
        light_class = None
        try:
            logging.getLogger().debug("%s checking hotplug adapter" % (__name__))
            id_ver = self._aot_memory.get_id_version()
            logging.getLogger().debug("got: id_ver:%s" % (id_ver, ))
            if id_ver != None:
                adapter_class = GulpExtensionBoard.get_adapter_class_by_name(id_ver)
                adapters[super().AOT_NAME] = adapter_class
                light_class = adapter_class.LightAdapterClass

        except OSError:
            pass
        if not light_class and adapter_class:   # aot light requires an adapter (at least to have 24V when adapter detection is implemented at board)
            # check light adapter or AOT
            try:
                logging.getLogger().debug("%s checking aot light adapter" % (__name__))
                id_ver = self._aot_light_memory.get_id_version()
                logging.getLogger().debug("got: id_ver: %s" % (id_ver, ))
                if id_ver != None:
                    light_class = GulpExtensionBoard.get_adapter_class_by_name(id_ver)
            except OSError:
                pass
        if not light_class:
            # check internal light adapter
            try:
                logging.getLogger().debug("%s checking light adapter" % (__name__))
                id_ver = self._light_memory.get_id_version()
                logging.getLogger().debug("got: id_ver: %s" % (id_ver, ))
                if id_ver != None:
                    light_class = GulpExtensionBoard.get_adapter_class_by_name(id_ver)
            except OSError:
                pass
        if light_class:
            adapters[self.LIGHT_NAME] = light_class
        return adapters

    def _get_i2c_configuration(self):
        return super()._get_i2c_configuration() | {
            "bus_id": 1,
            "addr": {
                "rtc": 0b1101111, # MCP79400
                "rtc_eeprom": 0b1010111, # MCP79400 EEPROM
                "main_eeprom": self.XBOARD_MEMORY_ADDR,
                "aot_eeprom": 0b1010101, # 24LCxx EEPROM on adapter board
                "light_eeprom": 0b1010110, # 24LCxx EEPROM on light adapter board (connected to 10-pin header not intended as plugin)
                "aot_light_eeprom": 0b1010111, # 24LCxx EEPROM on external light board (connected to aot 20-pin connector)
            },
            "eeprom_page_size": 8,
        }

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_1"]["num"] = 21
        result["in_out_2"]["num"] = 20
        result["in_out_3"]["num"] = 26
        result["in_out_4"]["num"] = 19
        result |= {
            "focus": {
                "dir": "o",
                "type": "gpio",
                "num": 25,
            },
            "shutter": {
                "dir": "o",
                "type": "gpio",
                "num": 24,
            },
            "led_white": {
                "dir": "o",
                "type": "gpio",
                "num": 17,
                "init": 0,
            },
            "led_ir": {
                "dir": "o",
                "type": "gpio",
                "num": 27,
                "init": 0,
            },
            "led_preview": {
                "dir": "o",
                "type": "gpio",
                "num": 22,
                "init": 0,
                "unused": True,
            },
            "led_pwm": {
                "dir": "o",
                "type": "pwm",
                "init": 0,
                "num": 1,
                "gpio": 13,
            },
            "psu_sensor": {
                "dir": "o",
                "type": "gpio",
                "num": 18,
                "init": 1,
                "unused": True,
            },
            "xio_int": {
                "dir": "i",
                "type": "gpio",
                "num": 16,
                "hidden": True,
                "pud": "up",
                "trigger": "falling",
                "unused": True,
            },
            "sleep_button": {
                "dir": "i",
                "type": "gpio",
                "num": 4,
                "pud": "up",
                "trigger": "both",
                "negative": True,
                "hidden": False,
            },
            "in_out_5": {
                "dir": "o",
                "type": "gpio",
                "num": 23,
                "hidden": True,
                "unused": True,
            },
            "in_out_6": {    # x_pwm
                "dir": "o",
                "type": "gpio",
                "num": 12,
                "hidden": True,
                "unused": True,
            },
        }
        sensor_gpios = {
            "sensor_r": 6,
            "sensor_f": 5,
            "sensor_m": 7,
            "detect_aot": 8,
        }
        for name in list(sensor_gpios):
            result[name] |= {
                "type": "gpio",
                "negative": True,
                "num": sensor_gpios[name],
                "trigger": "both",
                "unused": True,
            }
        return result

# Board with RGB support
class GulpExtensionBoard_0101(GulpExtensionBoard):

    def _set_backlight_impl(self, color, exposure, gain, temp):
        led_off = {"led_white": 0, "led_ir": 0, "led_preview": 0, "led_pwm": 0, "led_red": 0, "led_green": 0, "led_blue": 0, }
        if color is None:
            self.set_io_states(led_off)
        else:
            # there is only one PWM for all LEDs so gain is useless
            pwm = pwm_from_exposure(colors=("x", ), exposure=exposure, gain={})
            intensity = pwm["x"] / 255
            match color:
                case "white":
                    if self._white_as_rgb:
                        self.set_io_states(led_off | {"led_red": intensity > 0, "led_green": intensity > 0, "led_blue": intensity > 0, "led_pwm": intensity, })
                    else:
                        self.set_io_states(led_off | {"led_white": intensity > 0, "led_pwm": intensity, })
                case "ir":
                    self.set_io_states(led_off | {"led_ir": intensity > 0, "led_pwm": intensity, })
                case "preview":
                    self.set_io_states(led_off | {"led_preview": intensity, })
                case "red":
                    self.set_io_states(led_off | {"led_red": intensity > 0, "led_pwm": intensity, })
                case "green":
                    self.set_io_states(led_off | {"led_green": intensity > 0, "led_pwm": intensity, })
                case "blue":
                    self.set_io_states(led_off | {"led_blue": intensity > 0, "led_pwm": intensity, })
                case "red+green":
                    self.set_io_states(led_off | {"led_red": intensity > 0, "led_green": intensity > 0, "led_pwm": intensity, })
                case "red+blue":
                    self.set_io_states(led_off | {"led_red": intensity > 0, "led_blue": intensity > 0, "led_pwm": intensity, })
                case "green+blue":
                    self.set_io_states(led_off | {"led_green": intensity > 0, "led_blue": intensity > 0, "led_pwm": intensity, })
                case "red+green+blue":
                    self.set_io_states(led_off | {"led_red": intensity > 0, "led_green": intensity > 0, "led_blue": intensity > 0, "led_pwm": intensity, })
                case _:
                    raise ValueError(f"Color '{color}' is not supported")
        logging.getLogger().debug(f"LED: {self.get_io_states(list(led_off))}, wrgb: {self._white_as_rgb}")

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_3"]["num"] = 14
        result |= {
            "led_red": {
                "dir": "o",
                "type": "gpio",
                "num": 27,
                "init": 0,
            },
            "led_green": {
                "dir": "o",
                "type": "gpio",
                "num": 22,
                "init": 0,
            },
            "led_blue": {
                "dir": "o",
                "type": "gpio",
                "num": 10,
                "init": 0,
            },
            "led_preview": {
                "dir": "o",
                "type": "pwm",
                "num": 0,
                "init": 0,
                "gpio": 12,
                "freq": 5000,
            },
            "in_out_5": {
                "dir": "o",
                "type": "gpio",
                "num": 15,
                "hidden": True,
                "unused": True,
            },
        }
        if GulpExtensionBoardMemory.LED_IR == self._custom_data["led2"]:
            result["led_ir"]["num"] = result["led_red"]["num"]
            result["led_red"]["unused"] = True
        elif GulpExtensionBoardMemory.LED_IR == self._custom_data["led1"]:
            result["led_ir"]["num"] = result["led_white"]["num"]
            result["led_white"]["unused"] = True
        else:
            result["led_ir"]["unused"] = True
        self._white_as_rgb = GulpExtensionBoardMemory.LED_WHITE != self._custom_data["led1"] and GulpExtensionBoardMemory.LED_RGB == self._custom_data["led2"]

        return result

    def get_capabilities(self):
        result = super().get_capabilities()
        result |= {
            "rgb_backlight": self._custom_data["led2"] == GulpExtensionBoardMemory.LED_RGB,
        }
        return result

# Board with external light control board and adapter detection signal
class GulpExtensionBoard_0102(GulpExtensionBoard):
    def __init__(self, mainboard, callback):
        super().__init__(mainboard, callback)

    def _set_backlight_impl(self, color, exposure, gain, temp):
        logging.getLogger().debug(f"_set_backlight_impl({color}, {exposure}, {gain}")
        led_off = {"led_white": 0, "led_preview": 0, }
        light_adapter = self.get_adapter(self.LIGHT_NAME)
        if light_adapter != None:
            if color == "preview" and not light_adapter.get_capability("preview_backlight"):
                light_adapter.set_backlight()
                pwm = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain)
                self.set_io_states(led_off | {"led_preview": pwm[color] / 255, })
            else:
                light_adapter.set_backlight(color=color, exposure=exposure, gain=gain, temp=temp)
                self.set_io_states(led_off)
        else:
            if color == None:
                self.set_io_states(led_off)
            elif color in ["white", "preview"]:
                pwm = pwm_from_exposure(colors=(color, ), exposure=exposure, gain=gain)
                self.set_io_states(led_off | {"led_"+color: pwm[color] / 255, })
            else:
                raise ValueError(f"Color '{color}' is not supported")

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result["in_out_3"]["num"] = 14
        result["led_ir"]["unused"] = True
        result |= {
            "led_white": {
                "dir": "o",
                "type": "pwm",
                "init": 0,
                "num": 1,
                "gpio": 13,
                "freq": 100000,
            },
            "led_indicator": {
                "dir": "o",
                "type": "gpio",
                "num": 17,
                "init": 0,
            },
            "led_preview": {
                "dir": "o",
                "type": "pwm",
                "num": 0,
                "init": 0,
                "gpio": 12,
                "freq": 30000,
            },
            "in_out_5": {
                "dir": "o",
                "type": "gpio",
                "num": 15,
                "hidden": True,
                "unused": True,
            },
        }
        return result

class GulpExtensionBoard_0103(GulpExtensionBoard_0102):
    PLUG_DELAY = 0.7

    def __init__(self, mainboard, callback):
        super().__init__(mainboard, callback)
        self.set_io_state("xpwr", 1)
        self._last_detect_aot = self.get_io_state("detect_aot")

    def _get_io_configuration(self):
        result = super()._get_io_configuration()
        result |= {
            "xpwr": {
                "dir": "o",
                "type": "gpio",
                "init": 0,
                "num": 27,
                "hidden": True,
            },
        }
        result["detect_aot"]["negative"] = False
        result["detect_aot"]["unused"] = False
        if self._custom_data["pwr_button"] and self._mainboard.is_rpi5():
            result |= {
                "sleep_button": {
                    "dir": "i",
                    "type": "input_device",
                    "id_name": "pwr_button",  # input device id in OS, see /proc/bus/input/devices
                    "num": "KEY_POWER",   # 116
                    "trigger": "both",
                    "hidden": False,
                },
            }
        return result

    def on_gpio_change(self, source):
        """
            detect adapter change
        """
        super().on_gpio_change(source)
        if not self._initialized:
            return
        if self._last_detect_aot != self.get_io_state("detect_aot"):
            self._last_detect_aot = self.get_io_state("detect_aot")
            if self._last_detect_aot:
                # take some time to get power and also partial connector plug is an issue
                time.sleep(self.PLUG_DELAY)
            self.check_connected_adapter()
            self._call_notify_callback("hotplug")


    def get_capabilities(self):
        result = super().get_capabilities()
        result["aot_detection"] = True
        return result


global registered_boards
registered_boards = [
    GulpExtensionBoard,
    GulpNikonStepperMotorAdapter,
    GulpStepperMotorAdapter,
    GulpManualAdapter,
    GulpManual120Adapter,
    GulpLight8xPWMAdapter,
    GulpAotLight8xPWMAdapter,
    GulpLightBoxAdapter,
]
