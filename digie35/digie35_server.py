#!/usr/bin/env python3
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
__version__ = "0.9"

import argparse
from digie35.power_button import find_shutdown_helper
from digie35.camera_actions import PROFILE_ENTRY_ACTIONS, validate_camera_action_steps
from digie35.camera_parameters import camera_value, logical_value, logical_catalog

import yaml
import logging
import asyncio
import websockets
import json
import time
import gphoto2 as gp
import locale
import os
import datetime
import re
import inspect
import requests
import gc
import traceback

import websockets.legacy
import websockets.legacy.framing
import digie35.digie35core as digie35core
import digie35.digie35board as digie35board
from digie35.camera_profiles import CameraProfiles
from digie35.camera_mappings import CameraMappings
import importlib
import subprocess
import stat
import errno
import digie35.mjpgserver as mjpgserver
from digie35.gallery_settings import GallerySettings
from digie35.hdmi_preview import HdmiPreview
from digie35.storage import LocalStorage, default_storage_directory
from digie35.file_templates import FileTemplates
from digie35.color_profiles import ColorProfiles, BacklightCalibration
from digie35.white_balance import WhiteBalance
from digie35.led_presets import LedPresets
import netifaces
import shutil
import signal
import sys
from threading import Lock, Thread, get_native_id
from lxml import etree
from simpleeval import simple_eval
import numpy as np

RPI_FLAG = True
try:
    import digie35.digie35rpi
except ImportError:
    RPI_FLAG = False
    print("RPi stuff not found. RPi support disabled")

ws_lock = Lock()

class CameraControlError(Exception):
    pass

class CameraWrapper:
    _DESCRIPTION_FILENAME = ".description.txt"
    _SETTINGS_FILENAME = ".settings.yaml"
    _INTERTHREAD_CAPTURE_TIMEOUT = 0.050  # probably not needed, issou with Sony USB preview does not solve
    _MIN_PICTURE_FILE_SIZE = 100000
    _XMP_EXTENSION = ".xmp"
    _XMP_NO_PRESET = "--no preset--"
    _FILE_TEMPLATE_EXTENSION = ".ftpl.yaml"
    _LINK_EXTENSION = ".lnk"
    _MAX_TRIGGER_TIMEOUT = 5000 # ms (int!), max.timeout to wait for event where trigger
    _PREVIEW_SUBDIR = ".previews"
    _PREVIEW_SUFFIX = ".preview.jpg"
    _PREVIEW_SUFFIX_2 = ".preview.json"

    _FLATTEN_TIMEOUT = 0.2
    _WIRE_FOCUS_TIMEOUT = 0.500
    _WIRE_SHUTTER_TIMEOUT = 0.300

    def __init__(self, frame_buffer, snapshot_list, **kwargs):
        #logging.getLogger().debug("CameraWrapper(%s)" % (kwargs))
        self._capture_lock = Lock()
        self._capture_lock_release_clock = 0
        self._capture_lock_thread_id = 0
        self._camera_lock = Lock()
        self._camera_counter = 0
        self._camera_preview = False
        self._camera_id = None
        # This catalogue is a snapshot created when a camera is opened.  Keep
        # it as a list: libgphoto2 drivers may expose multiple widgets with
        # the same short name (and, in a few cases, even the same path).
        # It will later be the source for the camera-profile editor.
        self._camera_config_catalog = []
        self._camera_config_list = {}
        # Enumerating PTP widgets is slow on some cameras. Cache successful
        # and failed capability entries per camera until explicitly refreshed.
        self._camera_config_catalog_cache = {}
        self._capture_in_progress = False
        self._camera_action = None
        if kwargs["fifopath"] != None:
            self._fifopath = os.path.abspath(os.path.expandvars(kwargs["fifopath"]))
        else:
            self._fifopath = None
        self._preview_delay = float(kwargs["preview_delay"])/1000
        self._frame_buffer = frame_buffer
        self._hdmi_preview = None
        self._preview_port = kwargs.get("previewPort", 8408)
        self._snapshot_list = snapshot_list
        self._template_id = ""

        proj_dir = os.path.abspath(os.path.expandvars(kwargs["proj_dir"]))
        l = proj_dir.split("*")
        if len(l) > 2:
            raise CameraControlError("Wrong path, too many asterisks")
        if len(l) == 1:
            self._media_dir = None
            if not os.path.isdir(proj_dir):
                raise CameraControlError(f"Wrong directory path '%s'" % proj_dir)
            self._cur_proj_dir = proj_dir
            mjpgserver.set_base_dir(proj_dir)
            logging.getLogger().debug("Projdir: %s" % self._cur_proj_dir)
        else:
            self._media_dir = l[0]
            self._volume_dir = l[1].strip("/")
            self._cur_volume = None
            self._cur_proj_dir = None
            logging.getLogger().debug("Mediadir: %s, volumedir: %s" % (self._media_dir, self._volume_dir))

        self._preset_dir = os.path.abspath(os.path.expandvars(kwargs["preset_dir"]))
        self._file_template_dir = os.path.abspath(os.path.expandvars(kwargs["file_template_dir"]))

    def _dump(self, obj, indent = 2, recursion=0):
        logging.getLogger().debug("obj: %s" % (type(obj)))

        if isinstance(obj, object):
            result = {}

            for attr in dir(obj):
                if hasattr(obj, attr):
                    if attr[:2] == "__" or attr == "this":
                        continue
                    val = getattr(obj, attr)
                    if hasattr(val, "__dict__"):
                        if recursion > 3:
                            continue
                        result[attr] = self._dump(val, indent+2, recursion+1)
                    else:
                        result[attr] = getattr(obj, attr)
            return json.dumps(result, indent=4, sort_keys=True, default=str)
        elif isinstance(obj, list):
            result = []
            for i in obj:
                result.append(self.dump, obj, indent, recursion)
            return result
        else:
            return obj

    def _acquire_capture_lock(self, info = "", level = logging.DEBUG):
        self._capture_lock.acquire()
        logging.getLogger().log(level, "capture_lock.acquire(%s) %s" % (info, get_native_id()))
        if self._capture_lock_thread_id != get_native_id():
            while time.perf_counter() - self._capture_lock_release_clock < self._INTERTHREAD_CAPTURE_TIMEOUT:
                #logging.getLogger().debug("interthread delay: %s-%s<%s" % (time.perf_counter(), self._capture_lock_release_clock, self._INTERTHREAD_CAPTURE_TIMEOUT))
                pass
        self._capture_lock_thread_id = get_native_id()

    def _release_capture_lock(self, info = "", level = logging.DEBUG):
        self._capture_lock_release_clock = time.perf_counter()
        self._capture_lock.release()
        logging.getLogger().log(level, "capture_lock.release(%s) %s" % (info, get_native_id()))

    def _usb_connect(self):
        # proceed Sony camera connection
        camera = gp.Camera()
        try:
            camera.init()
        except:
            pass
        else:
            camera.exit()

    def _create_camera(self, camera_id):
        logging.getLogger().debug("gp.PortInfoList()")
        port_info_list = gp.PortInfoList()
        port_info_list.load()
        #logging.getLogger().debug("port_info_list: %s" % self._dump(port_info_list))
        for idx in range(port_info_list.count()):
            obj = port_info_list.get_info(idx)
            logging.getLogger().debug("port_info_list[%s]: %s/%s/%s" % (idx, obj.get_name(), obj.get_path(), obj.get_type()))
        logging.getLogger().debug("gp.CameraAbilitiesList()")
        abilities_list = gp.CameraAbilitiesList()
        abilities_list.load()
        #logging.getLogger().debug("abilities_list: %s" % self._dump(abilities_list))
        #for idx in range(abilities_list.count()):
        #    obj = abilities_list.get_abilities(idx)
        #    logging.getLogger().debug("abilities_list[%s]: %s" % (idx, self._dump(obj)))

        camera_list = abilities_list.detect(port_info_list)
        #logging.getLogger().debug("camera_list: %s" % self._dump(camera_list))
        for idx in range(camera_list.count()):
            obj = camera_list[idx]
            #logging.getLogger().debug("camera_list[%s]: %s" % (idx, self._dump(obj)))
            logging.getLogger().debug("camera_list[%s]: %s/%s" % (idx, camera_list.get_name(idx), camera_list.get_value(idx)))
        if len(camera_list) < 1:
            raise CameraControlError('No camera detected')
        port_path = camera_id.split("|", 1)[0]
        model = next((camera_list.get_name(i) for i in range(camera_list.count())
                      if camera_list.get_value(i) == port_path), None)
        if model is None:
            raise CameraControlError("Selected camera is not connected: %s" % camera_id)
        camera = gp.Camera()
        logging.getLogger().debug(f"choose camera: %s" % camera_id)
        idx = port_info_list.lookup_path(port_path)
        logging.getLogger().debug("camera.set_port_info([%s])" % idx)
        camera.set_port_info(port_info_list[idx])
        idx = abilities_list.lookup_model(model)
        logging.getLogger().debug("camera.set_abilities([%s])" % idx)
        logging.getLogger().debug("camera.set_abilities(): %s" % self._dump(abilities_list[idx]))
        camera.set_abilities(abilities_list[idx])
        self._camera = camera
        self._camera_abilities = abilities_list[idx]
        self._camera_model = model

    def _reinit_camera(self):
        logging.getLogger().debug("Reinitializing: %s" % (self._camera_id))
        count = 0
        model = self._camera_id.split("|")[1]
        while True:
            logging.getLogger().debug("gp.Camera.autodetect()")
            cameras = gp.Camera.autodetect()
            logging.getLogger().debug("Reinit #%d" % (count))
            for n, (name, value) in enumerate(cameras):
                logging.getLogger().debug("Checking %s:%s" % (name, value))
                if name == model:
                    logging.getLogger().debug("Found current camera %s as %s" % (name, value))
                    self._usb_connect()
                    save_camera = self._camera
                    try:
                        self._camera = None
                        self._create_camera(value)
                        logging.getLogger().debug("camera.init()")
                        self._camera.init()
                        if self._camera_counter > 0:
                            logging.getLogger().debug("camera.exit()")
                            gp.gp_camera_exit(save_camera)
                        del save_camera
                    except:
                        if self._camera != None:
                            del self._camera
                        self._camera = save_camera
                        # it is too early to broken camera appear on USB bus with new name
                        break
                    self._camera_id = "|".join([value, name])
                    return
            count += 1
            if count > 2:
                raise CameraControlError(f"Cannot reinit camera: %s" % model)
            time.sleep(0.2*count)

    def _read_camera_config_catalog(self, force=False):
        """Read the complete libgphoto2 configuration catalogue.

        The snapshot is made while the camera is open, so a later websocket
        request never has to guess whether a widget is writable or what values
        are accepted. Some proprietary widgets can fail independently; retain
        those catalogue entries with an error instead of failing the camera.
        """
        if not force and self._camera_id in self._camera_config_catalog_cache:
            self._camera_config_catalog, self._camera_config_list = self._camera_config_catalog_cache[self._camera_id]
            logging.getLogger().debug("Using cached %d camera configuration items for %s", len(self._camera_config_catalog), self._camera_id)
            return
        logging.getLogger().debug("gp.gp_camera_list_config()")
        config_list = gp.check_result(gp.gp_camera_list_config(self._camera))
        catalog = []
        lookup = {}
        occurrences = {}

        for index in range(len(config_list)):
            config_id = config_list.get_name(index)
            occurrence = occurrences.get(config_id, 0)
            occurrences[config_id] = occurrence + 1
            entry = {
                "id": config_id,
                "occurrence": occurrence,
            }

            try:
                widget = self._camera.get_single_config(config_id)
                entry["name"] = widget.get_name()
                entry["label"] = widget.get_label()
                entry["type"] = widget.get_type()
                entry["type_name"] = self._camera_widget_type_name(entry["type"])
                entry["readonly"] = bool(widget.get_readonly())
                entry["value"] = self._camera_config_value(widget.get_value())

                try:
                    entry["info"] = widget.get_info()
                except Exception:
                    pass

                try:
                    entry["choices"] = [
                        self._camera_config_value(widget.get_choice(choice_index))
                        for choice_index in range(widget.count_choices())
                    ]
                except Exception:
                    pass

                try:
                    minimum, maximum, increment = widget.get_range()
                    entry["range"] = {
                        "minimum": self._camera_config_value(minimum),
                        "maximum": self._camera_config_value(maximum),
                        "increment": self._camera_config_value(increment),
                    }
                except Exception:
                    pass
            except Exception as e:
                entry["error"] = str(e)
                logging.getLogger().debug(
                    "Cannot read camera configuration item %s: %s", config_id, e)

            catalog.append(entry)
            # Preserve the legacy short lookup used by capturetarget.  The
            # first occurrence matches the old list-to-dict behaviour.
            if config_id not in lookup:
                lookup[config_id] = entry

        self._camera_config_catalog = catalog
        self._camera_config_list = lookup
        if self._camera_id:
            self._camera_config_catalog_cache[self._camera_id] = (catalog, lookup)
        logging.getLogger().debug("Read %d camera configuration items", len(catalog))

    @staticmethod
    def _camera_config_value(value):
        """Return a value which can be serialized through the websocket."""
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        return str(value)

    @staticmethod
    def _camera_widget_type_name(widget_type):
        return {
            gp.GP_WIDGET_WINDOW: "window",
            gp.GP_WIDGET_SECTION: "section",
            gp.GP_WIDGET_TEXT: "text",
            gp.GP_WIDGET_RANGE: "range",
            gp.GP_WIDGET_TOGGLE: "toggle",
            gp.GP_WIDGET_RADIO: "radio",
            gp.GP_WIDGET_MENU: "menu",
            gp.GP_WIDGET_BUTTON: "button",
            gp.GP_WIDGET_DATE: "date",
        }.get(widget_type, "unknown")

    @staticmethod
    def _camera_brand(model, camera_id):
        identity = "%s %s" % (model or "", camera_id or "")
        identity = identity.lower()
        if "sony" in identity or "ilce" in identity:
            return "sony"
        if "canon" in identity or "eos" in identity:
            return "canon"
        if "nikon" in identity:
            return "nikon"
        if "panasonic" in identity or "lumix" in identity or "dc-" in identity:
            return "panasonic"
        return None

    @staticmethod
    def _load_default_camera_profile():
        profile_path = os.path.join(
            os.path.dirname(__file__), "camera_profiles", "parameters.yaml")
        with open(profile_path, encoding="utf-8") as profile_file:
            return yaml.safe_load(profile_file)

    def _match_default_camera_profile(self, use_camera=True):
        """Match the built-in logical settings to this camera's widget IDs."""
        profile = self._load_default_camera_profile()
        brand = self._camera_brand(self._camera_model, self._camera_id) if use_camera else None
        by_id = {}
        for item in self._camera_config_catalog if use_camera else []:
            by_id.setdefault(item["id"], item)

        matched_parameters = []
        for parameter_id, parameter in profile["parameters"].items():
            mappings = parameter.get("mapping", {})
            mapping = mappings.get(brand) or mappings.get("default")
            item = None
            if mapping:
                # Drivers have used both short widget names ("aperture") and
                # full paths for the same setting.  Keep both in the built-in
                # profile and select the first one actually exposed by this
                # camera instead of guessing from a model name.
                mapping = dict(mapping)
                candidates = mapping.get("ids", [mapping.get("id")])
                for candidate in candidates:
                    item = by_id.get(candidate) or by_id.get(candidate.rsplit("/", 1)[-1]) if candidate else None
                    if item is not None:
                        mapping["id"] = item["id"]
                        break
            matched_parameters.append({
                "id": parameter_id,
                "label": parameter["label"],
                "group": parameter.get("group", "advanced"),
                "default": parameter.get("default", {}),
                "overrides": parameter.get("overrides", {}),
                "mapping": mapping,
                "available": item is not None,
                "camera_parameter": item,
            })

        return {
            "schema_version": profile["schema_version"],
            "profile_version": profile["profile_version"],
            "id": profile["id"],
            "label": profile["label"],
            "brand": brand,
            "parameters": matched_parameters,
        }

    def get_camera_config_catalog(self):
        """Return the last catalogue snapshot without opening the camera."""
        return list(self._camera_config_catalog)

    def get_metering_values(self):
        """Return only logical parameters selected for the Metering overlay.

        Raw gphoto2 configuration is intentionally not returned here: its
        complete catalogue is large and would make every capture response slow.
        """
        matched = self._match_default_camera_profile()
        displayed = {
            parameter["id"] for parameter in matched["parameters"]
            if parameter.get("default", {}).get("display")
        }
        # Older profiles display raw widget IDs, while newer profiles use
        # logical IDs. Send both representations of the same measured values.
        raw = [parameter["camera_parameter"] for parameter in matched["parameters"]
               if parameter["id"] in displayed and parameter.get("camera_parameter")]
        logical = [item for item in logical_catalog(matched) if item["id"] in displayed]
        return [
            {key: item[key] for key in ("id", "occurrence", "value", "kind") if key in item}
            for item in raw + logical
            if "value" in item
        ]

    def _read_metering_values(self):
        """Refresh only built-in parameters marked for Metering/Display.

        Capability metadata remains cached. This reads the current value of
        just the small Display set after an action, rather than enumerating
        the complete gphoto2 configuration catalogue.
        """
        matched = self._match_default_camera_profile()
        for parameter in matched["parameters"]:
            if not parameter.get("default", {}).get("display"):
                continue
            item = parameter.get("camera_parameter")
            if not item or item.get("error"):
                continue
            try:
                widget = self._camera.get_single_config(item["id"])
                item["value"] = self._camera_config_value(widget.get_value())
            except Exception as error:
                logging.getLogger().debug(
                    "Cannot refresh metering item %s: %s", item["id"], error)
        return self.get_metering_values()

    def read_metering(self, camera_id):
        """Read current Display/Metering values without changing camera state."""
        if not camera_id:
            raise CameraControlError("Select a camera before reading metering")
        if self._capture_in_progress:
            raise CameraControlError("Capture in progress")
        self._acquire_capture_lock("read_metering")
        try:
            self._open_camera(camera_id)
            return {"metering": self._read_metering_values()}
        finally:
            self._close_camera()
            self._release_capture_lock("read_metering")

    def get_camera_config(self):
        """Return the last raw-widget snapshot plus the built-in profile match.

        The snapshot is collected whenever a camera is opened.  It remains
        valid for profile editing after that short-lived gphoto2 session has
        been released, so opening the profile dialog must not require a live
        preview or acquire the camera again.
        """
        if not self._camera_config_catalog or not self._camera_id:
            raise CameraControlError(
                "Camera configuration is not available. Select a camera first.")
        return {
            "camera": {
                "id": self._camera_id,
                "model": self._camera_model,
                "brand": self._camera_brand(self._camera_model, self._camera_id),
            },
            "parameters": self.get_camera_config_catalog(),
            "logical_parameters": logical_catalog(self._match_default_camera_profile()),
            "default_profile": self._match_default_camera_profile(),
        }

    def refresh_camera_config(self, camera_id):
        """Read a fresh configuration snapshot from the selected camera.

        ``get_camera_config`` returns the cached snapshot so profile editing
        does not need a live gphoto2 session.  This explicit operation is for
        observing changes made on the camera body or by Live View.
        """
        if not camera_id:
            raise CameraControlError("Select a camera before refreshing its configuration")
        if self._capture_in_progress:
            raise CameraControlError("Capture in progress")
        self._acquire_capture_lock("camera_config_refresh")
        try:
            self._open_camera(camera_id)
            # Refresh the complete widget tree even when Live View holds the
            # session open: mode-dependent choices can otherwise stay cached.
            self._camera.get_config()
            self._read_camera_config_catalog(force=True)
            return self.get_camera_config()
        finally:
            self._close_camera()
            self._release_capture_lock("camera_config_refresh")

    @staticmethod
    def _profile_mode_setting(parameter, mode):
        """Return the setting applicable to one profile parameter and mode."""
        modes = parameter.get("modes", {})
        # ``focusing`` was the first persisted name for the temporary
        # manual-focusing state.  The UI now calls it ``focus`` but existing
        # profiles must continue to apply and check it rather than silently
        # falling back to Default.
        if mode == "focus":
            return modes.get("focus") or modes.get("focusing") or modes.get("default")
        return modes.get(mode) or modes.get("default")

    def check_camera_profile(self, profile, camera_id, mode="shooting"):
        """Read and compare all enabled profile checks from the camera."""
        if not camera_id:
            raise CameraControlError("Select a camera before checking its profile")
        if self._capture_in_progress:
            raise CameraControlError("Capture in progress")
        self._acquire_capture_lock("profile_check")
        try:
            self._open_camera(camera_id)
            return self._check_camera_profile_open(profile, mode)
        finally:
            self._close_camera()
            self._release_capture_lock("profile_check")

    def _resolve_logical_parameter(self, parameter, value, profile, for_check=False):
        self._read_camera_config_catalog()
        definitions = self._match_default_camera_profile()["parameters"]
        definition = next((item for item in definitions if item["id"] == parameter["id"]), None)
        raw = definition.get("camera_parameter") if definition else None
        if not raw or raw.get("error"):
            raise CameraControlError("No supported camera parameter for " + parameter["id"])
        for other in profile.get("parameters", {}).values():
            if other is parameter:
                continue
            if other.get("kind") == "logical":
                match = next((item for item in definitions if item["id"] == other["id"]), {})
                other_id = (match.get("camera_parameter") or {}).get("id")
            else:
                other_id = other.get("id", "").rsplit("/", 1)[-1]
            if other_id == raw["id"]:
                raise CameraControlError("Duplicate profile parameter for " + raw["id"])
        mapping = definition.get("mapping") or {}
        if for_check and isinstance(mapping.get("values", {}).get(str(value)), list):
            return raw["id"], value, mapping
        return raw["id"], camera_value(mapping, value, raw), mapping

    def _profile_parameter_supported(self, parameter):
        """Check availability before issuing any individual camera request."""
        if parameter.get("kind") == "logical":
            definitions = self._match_default_camera_profile()["parameters"]
            definition = next((item for item in definitions if item["id"] == parameter.get("id")), {})
            raw = definition.get("camera_parameter")
            return bool(raw and not raw.get("error"))
        name = parameter.get("id", "").rsplit("/", 1)[-1]
        return any(item.get("id", "").rsplit("/", 1)[-1] == name
                   and item.get("occurrence", 0) == parameter.get("occurrence", 0)
                   for item in self._camera_config_catalog)

    def _check_camera_profile_open(self, profile, mode):
        report = {"profile_id": profile.get("id"), "profile_name": profile.get("name", ""),
                  "mode": mode, "checked": [], "mismatches": [], "errors": []}
        if mode == "off":
            # Disconnect restores settings; inherited checks must not verify them.
            return dict(report, ok=True, blocking=[])
        self._read_camera_config_catalog()
        for parameter in profile.get("parameters", {}).values():
            setting = self._profile_mode_setting(parameter, mode)
            if not setting or not setting.get("check"):
                continue
            if not self._profile_parameter_supported(parameter):
                continue
            item = {"id": parameter.get("id"),
                    "occurrence": parameter.get("occurrence", 0),
                    "label": parameter.get("label") or parameter.get("id"),
                    "expected": self._camera_config_value(setting.get("value")),
                    "blocking": bool(setting.get("blocking"))}
            try:
                name, expected, mapping = item["id"], item["expected"], None
                if parameter.get("kind") == "logical":
                    name, expected, mapping = self._resolve_logical_parameter(parameter, item["expected"], profile, for_check=True)
                    item["kind"] = "logical"
                widget = self._camera.get_single_config(name)
                item["actual"] = self._camera_config_value(widget.get_value())
                matches = str(item["actual"]) == str(expected)
                if name.rsplit("/", 1)[-1] == "exposurecompensation":
                    actual, expected = float(item["actual"]), float(expected)
                    if not (-float("inf") < actual < float("inf") and -float("inf") < expected < float("inf")):
                        raise ValueError("Exposure compensation is not a finite number")
                    matches = actual == expected
                if mapping is not None:
                    aliases = mapping.get("values", {}).get(str(item["expected"]))
                    if isinstance(aliases, list):
                        matches = any(str(item["actual"]).casefold() == str(alias).casefold() for alias in aliases)
                    item["actual"] = logical_value(mapping, item["actual"])
                if matches:
                    report["checked"].append(item)
                else:
                    report["mismatches"].append(item)
            except Exception as error:
                item["error"] = str(error)
                report["errors"].append(item)
        report["ok"] = not report["mismatches"] and not report["errors"]
        report["blocking"] = [item for item in report["mismatches"] + report["errors"]
                              if item["blocking"]]
        return report

    def apply_camera_profile(self, profile, camera_id, mode):
        """Apply only parameter values and checks; never enter another mapping."""
        if not camera_id:
            raise CameraControlError("Select a camera before applying its profile")
        if self._capture_in_progress:
            raise CameraControlError("Capture in progress")
        self._acquire_capture_lock("profile_apply")
        try:
            self._open_camera(camera_id)
            return self._apply_camera_profile_open(profile, mode)
        finally:
            self._close_camera()
            self._release_capture_lock("profile_apply")

    def _set_profile_value(self, name, widget, value, mode):
        """Retry busy responses only for absolute profile settings."""
        for attempt in range(21):
            widget.set_value(value)
            try:
                self._camera.set_single_config(name, widget)
                return
            except gp.GPhoto2Error as error:
                if error.code != gp.GP_ERROR_CAMERA_BUSY or attempt == 20:
                    raise
                logging.getLogger().debug("Camera profile %s: %s busy, retry %d/20", mode, name, attempt + 1)
                time.sleep(0.1)

    def _apply_camera_profile_open(self, profile, mode):
        report = {"profile_id": profile.get("id"), "profile_name": profile.get("name", ""),
                  "mode": mode, "set": [], "unchanged": [], "errors": []}
        self._read_camera_config_catalog()
        for parameter in profile.get("parameters", {}).values():
            setting = self._profile_mode_setting(parameter, mode)
            if not setting or not setting.get("set"):
                continue
            if not self._profile_parameter_supported(parameter):
                continue
            item = {"id": parameter.get("id"), "label": parameter.get("label") or parameter.get("id"),
                    "value": self._camera_config_value(setting.get("value"))}
            try:
                name = item["id"].rsplit("/", 1)[-1]
                if parameter.get("kind") == "logical":
                    name, item["value"], _ = self._resolve_logical_parameter(parameter, item["value"], profile)
                    item["kind"] = "logical"
                widget = self._camera.get_single_config(name)
                if widget.get_readonly():
                    raise CameraControlError("Camera parameter is read-only")
                item["actual"] = self._camera_config_value(widget.get_value())
                if str(item["actual"]) == str(item["value"]):
                    report["unchanged"].append(item)
                    continue
                logging.getLogger().info(
                    "Camera profile %s: %s (%s) %r -> %r",
                    mode, item["label"], item["id"], item["actual"], item["value"])
                self._set_profile_value(name, widget, item["value"], mode)
                report["set"].append(item)
                logging.getLogger().debug("Camera profile %s: %s applied", mode, name)
            except Exception as error:
                item["error"] = str(error)
                report["errors"].append(item)
                logging.getLogger().exception("Camera profile %s: %s failed", mode, item["id"])
                # Collect failures while still attempting the other profile values.
        report["check"] = self._check_camera_profile_open(profile, mode)
        self._read_camera_config_catalog()
        report["metering"] = self.get_metering_values()
        return report

    def enter_camera_profile(self, profile, camera_id, mode, mapping=None):
        action = PROFILE_ENTRY_ACTIONS.get(mode)
        if action not in (mapping or {}).get("actions", {}):
            return self.apply_camera_profile(profile, camera_id, mode)
        result = self.run_camera_action(camera_id, mapping, action, profile=profile, profile_mode=mode)
        report = next(step["profile"] for step in result["steps"] if "profile" in step)
        report["actions"] = [{"mapping_id": mapping.get("id"), "action": action}]
        report["metering"] = result["metering"]
        return report

    def begin_camera_profile_transaction(self, profile, camera_id, mode="calibration"):
        """Temporarily apply a profile and retain only values it actually changed."""
        if not camera_id:
            raise CameraControlError("Select a camera before calibration")
        if self._capture_in_progress:
            raise CameraControlError("Capture in progress")
        if not any(parameter.get("modes", {}).get(mode, {}).get(action)
                   for parameter in profile.get("parameters", {}).values()
                   for action in ("set", "check")):
            raise CameraControlError("Camera profile has no explicit Calibration settings")
        transaction = {"camera_id": camera_id, "profile_id": profile.get("id"),
                       "mode": mode, "changes": []}
        try:
            self._acquire_capture_lock("profile_transaction_begin")
            try:
                self._open_camera(camera_id)
                for parameter in profile.get("parameters", {}).values():
                    setting = self._profile_mode_setting(parameter, mode)
                    if not setting or not setting.get("set"):
                        continue
                    item = {"id": parameter.get("id"), "label": parameter.get("label") or parameter.get("id"),
                            "value": self._camera_config_value(setting.get("value"))}
                    try:
                        if parameter.get("kind") == "logical":
                            item["id"], item["value"], _ = self._resolve_logical_parameter(parameter, item["value"], profile)
                        name = item["id"].rsplit("/", 1)[-1]
                        widget = self._camera.get_single_config(name)
                        if widget.get_readonly():
                            raise CameraControlError("Camera parameter is not available or writable")
                        original = self._camera_config_value(widget.get_value())
                        if str(original) == str(item["value"]):
                            continue
                        transaction["changes"].append(dict(item, original=original, applied=item["value"]))
                        logging.getLogger().info("Camera profile %s: %s (%s) %r -> %r",
                                                 mode, item["label"], name, original, item["value"])
                        self._set_profile_value(name, widget, item["value"], mode)
                    except Exception as error:
                        item["error"] = str(error)
                        transaction.setdefault("errors", []).append(item)
                        logging.getLogger().exception("Camera calibration parameter %s failed", item["id"])
                self._read_camera_config_catalog()
            finally:
                self._close_camera()
                self._release_capture_lock("profile_transaction_begin")
            check = self.check_camera_profile(profile, camera_id, mode)
            transaction["check"] = check
            failures = []
            for item in transaction.get("errors", []):
                failures.append(f'{item["label"]} ({item["id"]}): could not set {item["value"]!r}: {item["error"]}')
            for item in check["mismatches"]:
                failures.append(f'{item["label"]}: actual {item["actual"]!r}, expected {item["expected"]!r}')
            for item in check["errors"]:
                failures.append(f'{item["label"]}: unable to verify (expected {item["expected"]!r}): {item["error"]}')
            if failures:
                raise CameraControlError("Calibration profile check failed: " + "; ".join(failures))
        except Exception as error:
            restore = self.restore_camera_profile_transaction(transaction)
            raise CameraControlError(str(error) +
                ("; original settings restored" if restore["restored"] else "; restoration failed")) from error
        return transaction

    def restore_camera_profile_transaction(self, transaction):
        """Best-effort conditional restore; never overwrite a later manual edit."""
        result = {"restored": True, "restored_parameters": [], "unchanged_parameters": [],
                  "warning": None}
        changes = transaction.get("changes", []) if transaction else []
        if not changes:
            return result
        try:
            self._acquire_capture_lock("profile_transaction_restore")
            try:
                self._open_camera(transaction["camera_id"])
                for item in reversed(changes):
                    try:
                        name = item["id"].rsplit("/", 1)[-1]
                        widget = self._camera.get_single_config(name)
                        actual = self._camera_config_value(widget.get_value())
                        if str(actual) != str(item["applied"]):
                            result["unchanged_parameters"].append(item["label"])
                            continue
                        self._set_profile_value(name, widget, item["original"], "restore")
                        result["restored_parameters"].append(item["label"])
                    except Exception as error:
                        result["restored"] = False
                        result.setdefault("errors", []).append({"label": item["label"], "error": str(error)})
                self._read_camera_config_catalog()
            finally:
                self._close_camera()
                self._release_capture_lock("profile_transaction_restore")
        except Exception as error:
            result["restored"] = False
            result.setdefault("errors", []).append({"error": str(error)})
        if not result["restored"]:
            result["warning"] = "Camera settings could not be fully restored; the camera may have been disconnected or switched off."
        return result

    def run_camera_action(self, camera_id, mapping, action, profile=None, profile_mode=None, mode=None):
        """Run one named camera-mapping action without capturing."""
        if not camera_id:
            raise CameraControlError("Select a camera before running an action")
        if not isinstance(action, str) or not action:
            raise CameraControlError("Camera action is required")
        if self._capture_in_progress:
            raise CameraControlError("Capture in progress")
        steps = mapping.get("actions", {}).get(action, {}).get("steps", [])
        modes = mapping.get("actions", {}).get(action, {}).get("modes")
        if modes is not None and ("mf" if mode == "focus" else mode) not in modes:
            raise CameraControlError("Camera action %s is not available in mode %s" % (action, mode))
        validate_camera_action_steps(action, steps)
        if not isinstance(steps, list) or not any("comment" not in step for step in steps):
            raise CameraControlError("The selected mapping has no executable %s action" % action)
        profile_steps = sum(isinstance(step, dict) and step.get("apply_profile") is True for step in steps)
        if action in PROFILE_ENTRY_ACTIONS.values():
            if profile_steps != 1 or profile is None or PROFILE_ENTRY_ACTIONS.get(profile_mode) != action:
                raise CameraControlError("Entry action requires one Apply profile parameters step and a matching target mode")
        elif profile_steps:
            raise CameraControlError("Apply profile parameters is only supported in profile entry actions")
        self._acquire_capture_lock()
        self._capture_in_progress = True
        self._camera_action = action.replace("_", "-")
        self._broadcast_capture_status_from_event()
        phase = "opening camera"
        try:
            self._open_camera(camera_id)
            try:
                performed = []
                for index, step in enumerate(steps, 1):
                    phase = f"step {index}/{len(steps)}: {step!r}"
                    if not isinstance(step, dict):
                        raise CameraControlError("Invalid camera-action step")
                    if "comment" in step:
                        # Documentation-only mapping step.  It deliberately
                        # performs no PTP operation and is not reported as one.
                        continue
                    if step.get("apply_profile") is True:
                        report = self._apply_camera_profile_open(profile, profile_mode)
                        performed.append({"profile": report})
                        continue
                    if "delay_ms" in step:
                        delay_ms = step["delay_ms"]
                        if not isinstance(delay_ms, (int, float)) or isinstance(delay_ms, bool):
                            raise CameraControlError("Camera-action delay must be a number")
                        time.sleep(min(max(delay_ms, 0), 10000) / 1000)
                        performed.append({"delay_ms": delay_ms})
                        continue
                    identifier, value = step.get("id"), step.get("value")
                    if not isinstance(identifier, str) or not identifier or value is None:
                        raise CameraControlError("Camera action setting must have a parameter and value")
                    try:
                        widget = self._camera.get_single_config(identifier.rsplit("/", 1)[-1])
                    except gp.GPhoto2Error as error:
                        if step.get("optional"):
                            continue
                        raise CameraControlError(
                            f"Camera parameter is not available: {identifier}") from error
                    if widget.get_readonly():
                        if step.get("optional"):
                            continue
                        raise CameraControlError(f"Camera parameter is read-only: {identifier}")
                    candidates = value if isinstance(value, list) else [value]
                    widget_type = widget.get_type()
                    choices = ([widget.get_choice(i) for i in range(widget.count_choices())]
                               if widget_type in (gp.GP_WIDGET_RADIO, gp.GP_WIDGET_MENU) else None)
                    supported = False
                    for candidate in candidates:
                        if widget_type in (gp.GP_WIDGET_RANGE, gp.GP_WIDGET_TOGGLE):
                            try:
                                candidate = float(candidate)
                            except (TypeError, ValueError):
                                continue
                            if widget_type == gp.GP_WIDGET_TOGGLE:
                                if candidate not in (0, 1):
                                    continue
                                candidate = int(candidate)
                            else:
                                minimum, maximum, increment = widget.get_range()
                                if not minimum <= candidate <= maximum:
                                    continue
                        if choices is not None and candidate not in choices:
                            continue
                        value = candidate
                        supported = True
                        break
                    if not supported:
                        if step.get("optional"):
                            continue
                        raise CameraControlError(f"No supported value for camera parameter {identifier}: {candidates!r}")
                    logging.getLogger().debug(
                        "Camera action %s: %s (widget_type=%r, value=%r [%s], choices=%r)",
                        action, phase, widget_type, value, type(value).__name__, choices)
                    widget.set_value(value)
                    self._camera.set_single_config(identifier.rsplit("/", 1)[-1], widget)
                    performed.append({"id": identifier, "value": value})
                phase = "refreshing configuration after all steps"
                self._read_camera_config_catalog()
                # Metering mappings may first make the camera update its
                # exposure calculation.  Read only the display parameters
                # afterwards; the catalog itself is intentionally cached.
                metering = (self._read_metering_values()
                            if action == "meter_exposure"
                            else self.get_metering_values())
                return {
                    "mapping_id": mapping.get("id"),
                    "action": action,
                    "steps": performed,
                    "metering": metering,
                }
            finally:
                self._close_camera()
        except Exception as error:
            message = f"Camera action {action}, {phase}: {error}"
            logging.getLogger().exception(message)
            raise CameraControlError(message) from error
        finally:
            self._camera_action = None
            self._capture_in_progress = False
            self._broadcast_capture_status_from_event()
            self._release_capture_lock()

    def _open_camera(self, camera_id):
        #logging.getLogger().debug("open_camera:camera.acquire")
        self._camera_lock.acquire()
        try:
            if self._camera_counter == 0:
                self._create_camera(camera_id)
                self._camera_id = camera_id
                logging.getLogger().debug("camera.init()")
                try:
                    self._camera.init()
                except Exception as e:
                    # usbid might differ because of reinint (client knows original id)
                    logging.getLogger().error(e, exc_info=True)
                    self._reinit_camera()
                try:
                    # The metadata cache already identifies this physical camera.
                    # Do not retrieve its complete PTP configuration tree again:
                    # Nikon Z bodies make that operation take several seconds.
                    if self._camera_id in self._camera_config_catalog_cache:
                        self._read_camera_config_catalog()
                        self._get_battery_single()
                        self._camera_counter += 1
                        return

                    # Some EOS drivers populate proprietary widgets only when
                    # the complete configuration tree is first requested.
                    # Read that tree before enumerating individual widgets;
                    # otherwise the first open may expose only a short list
                    # and a close/reopen mysteriously exposes more settings.
                    camera_config = self._camera.get_config()
                    self._read_camera_config_catalog()
                    # get the camera model (or from abilities.model)
                    logging.getLogger().debug("gp.gp_widget_get_child_by_name(camera_config, 'cameramodel')")
                    xx = gp.gp_widget_get_child_by_name(camera_config, 'cameramodel')
                    yy = type(xx)
                    logging.getLogger().debug("type: %s, %s, %s" % (yy, xx[0], xx[1]))
                    OK, camera_model = gp.gp_widget_get_child_by_name(camera_config, 'cameramodel')
                    if OK < gp.GP_OK:
                        OK, camera_model = gp.gp_widget_get_child_by_name(camera_config, 'model')
                    if OK >= gp.GP_OK:
                        logging.getLogger().debug("camera_model.get_value()")
                        self._camera_model = camera_model.get_value()
                    else:
                        self._camera_model = ""
                    logging.getLogger().debug("Camera: %s" % (self._camera_model))
                    self._get_battery(camera_config)
                except Exception as e:
                    self._camera.exit()
                    del self._camera
                    raise e
            else:
                if camera_id != self._camera_id:
                    CameraControlError("Camera is used. Cannot change camera")
                # camera_config = self._camera.get_config()
            # self._get_battery(camera_config)

            self._camera_counter += 1
        finally:
            #logging.getLogger().debug("open_camera:camera.release")
            self._camera_lock.release()

    def _close_camera(self):
        #logging.getLogger().debug("close_camera:camera.acquire")
        self._camera_lock.acquire()
        try:
            if self._camera_counter == 0:
                return
            self._camera_counter -= 1
            if self._camera_counter == 0:
                logging.getLogger().debug("camera exit")
                try:
                    gp.check_result(gp.gp_camera_exit(self._camera))
                finally:
                    del self._camera
        finally:
            #logging.getLogger().debug("close_camera:camera.release")
            self._camera_lock.release()

    def list_volumes(self):
        if self._media_dir == None:
            return {
                "volume": self.get_volume_info(),
            }
        else:
            names = os.listdir(self._media_dir)
            names.sort()
            volumes = []
            for name in names:
                dn = os.path.join(self._media_dir, name)
                if os.path.isdir(dn):
                    item = self.get_volume_info(dn)
                    item["name"] = name
                    if name == self._cur_volume:
                        item["active"] = True
                    volumes.append(item)

            return {"volume_list": volumes}

    def set_volume(self, volume):
        if self._media_dir == None:
            raise CameraControlError("Volume set is not enabled")

        if volume != None:
            path = os.path.join(self._media_dir, volume, self._volume_dir)
            if not os.path.isdir(path):
                raise CameraControlError("Directory does not exists '%s'" % path)
            self._cur_volume = volume
            self._cur_proj_dir = path
            mjpgserver.set_base_dir(path)
        else:
            self._cur_volume = None
            self._cur_proj_dir = None
            mjpgserver.set_base_dir(None)

        return self.list_volumes()

    def _get_battery(self, camera_config):
        logging.getLogger().debug("camera_config.get_child_by_name('batterylevel')")
        OK, batterylevel_cfg = gp.gp_widget_get_child_by_name(camera_config, 'batterylevel')
        #OK, batterylevel_cfg = camera_config.get_child_by_name("batterylevel")
        if OK >= gp.GP_OK:
            self._camera_battery = batterylevel_cfg.get_value()
        else:
            self._camera_battery = None

    def _get_battery_single(self):
        """Refresh battery without retrieving the complete configuration tree."""
        try:
            self._camera_battery = self._camera.get_single_config("batterylevel").get_value()
        except Exception:
            self._camera_battery = None

    def list_cameras(self):
        logging.getLogger().debug("gp.Camera.autodetect()")
        #callback_obj = gp.check_result(gp.use_python_logging())
        cameras = gp.Camera.autodetect()
        for n, h in enumerate(cameras):
            logging.getLogger().debug("Camera:%s:%s", n, h)
        result = []
        for n, (name, value) in enumerate(cameras):
            item = {"name": name, "id": "|".join([value, name])}
            if item["id"] == self._camera_id:
                item["current"] = True
                item["battery"]= self._camera_battery
            result.append(item)

        # proceed Sony camera connection
        if self._camera_counter == 0:
            self._camera_lock.acquire()
            try:
                if self._camera_counter == 0:
                    self._usb_connect()
            finally:
                self._camera_lock.release()

        return {"camera_list": result}

    def set_camera(self, camera_id, include_config=False, mapping=None):
        if camera_id != self._camera_id:
            if self._capture_in_progress:
                raise CameraControlError("Cannot switch cameras during capture or a camera action")
            if self._camera_preview:
                self.stop_preview(self._camera_id)
        if camera_id == "":
            self._selected_camera_state = None
            return
        self._open_camera(camera_id)
        try:
            # Keep this in the explicit selection flow, not _open_camera:
            # internal config reads and actions also acquire camera sessions.
            after_open = (mapping or {}).get("actions", {}).get("after_open")
            if after_open and any("comment" not in step for step in after_open.get("steps", [])):
                self.run_camera_action(camera_id, mapping, "after_open")
            result = {"model": self._camera_model, "id": self._camera_id, "battery": self._camera_battery}
            result["config_catalog_count"] = len(self._camera_config_catalog)
            if include_config:
                result["camera_config"] = self.get_camera_config()
            result["device_type"] = self._camera_abilities.device_type
            result["device_status"] = self._camera_abilities.status
            result["library"] = self._camera_abilities.library

            result["capture_preview"] = (self._camera_abilities.operations & gp.GP_OPERATION_CAPTURE_PREVIEW) != 0
            result["capture_image"] = (self._camera_abilities.operations & gp.GP_OPERATION_CAPTURE_IMAGE) != 0
            result["capture_video"] = (self._camera_abilities.operations & gp.GP_OPERATION_CAPTURE_VIDEO) != 0
            result["capture_audio"] = (self._camera_abilities.operations & gp.GP_OPERATION_CAPTURE_AUDIO) != 0
            result["config_support"] = (self._camera_abilities.operations & gp.GP_OPERATION_CONFIG) != 0
            result["trigger_capture"] = (self._camera_abilities.operations & gp.GP_OPERATION_TRIGGER_CAPTURE) != 0
            result["sdcard_capture"] = not re.match(".*ILCE.*", self._camera_model)

            result["file_delete"] = (self._camera_abilities.file_operations & gp.GP_FILE_OPERATION_DELETE) != 0
            result["file_preview"] = (self._camera_abilities.file_operations & gp.GP_FILE_OPERATION_PREVIEW) != 0
            result["file_raw"] = (self._camera_abilities.file_operations & gp.GP_FILE_OPERATION_RAW) != 0
            result["file_audio"] = (self._camera_abilities.file_operations & gp.GP_FILE_OPERATION_AUDIO) != 0
            result["file_exif"] = (self._camera_abilities.file_operations & gp.GP_FILE_OPERATION_EXIF) != 0

            result["folder_delete_all"] = (self._camera_abilities.folder_operations & gp.GP_FOLDER_OPERATION_DELETE_ALL) != 0
            result["folder_put_file"] = (self._camera_abilities.folder_operations & gp.GP_FOLDER_OPERATION_PUT_FILE) != 0
            result["folder_make_dir"] = (self._camera_abilities.folder_operations & gp.GP_FOLDER_OPERATION_MAKE_DIR) != 0
            result["folder_remove_dir"] = (self._camera_abilities.folder_operations & gp.GP_FOLDER_OPERATION_REMOVE_DIR) != 0
        finally:
            self._close_camera()
        self._selected_camera_state = dict(result)
        return result

    def _do_download(self, wire_trigger, started_timestamp, download, delete, project_id, film_id, camera_filepath, target_filename, websocket, client_context, **kwargs):
        try:
            try:
                error = None
                preview_image_name = None
                target = None
                try:
                    try:
                        logging.getLogger().debug(f"Download thread started: %s, target: %s, download: %s, delete: %s" % (camera_filepath, target_filename, download, delete))
                        fname, fext = os.path.splitext(camera_filepath.name)
                        if not download and not wire_trigger:
                            # heuristic to detect the file is in camera memory, capt0000 is likely in ram
                            x = re.search("[0-9]+$", fname)
                            if (x != None and int(x.group(0)) == 0) or re.match("capt[0-9]+", fname):
                                logging.getLogger().debug("Forcing download as image is in RAM (%s)" % (fname))
                                download = True

                        now = started_timestamp.astimezone()
                        now_s = now.strftime("%Y%m%d%H%M%S")

                        # find unique filenamwe not to overwrite file in case of ambiguous filename
                        target_no_ext_1 = os.path.join(self._get_path(project_id, film_id), target_filename)
                        target_no_ext = target_no_ext_1
                        counter = 1
                        fext2 = fext
                        if not download:
                            fext2 += self._LINK_EXTENSION
                        while os.path.exists(target_no_ext + fext2):
                            counter += 1
                            target_no_ext = f"{target_no_ext_1} ({counter})"
                        target = target_no_ext + fext

                        if download:
                            logging.getLogger().info(f"Downloading image to '%s'", target)
                            logging.getLogger().debug("gp_camera_file_get(%s, %s, %s)" % (camera_filepath.folder, camera_filepath.name, gp.GP_FILE_TYPE_NORMAL))
                            camera_file = gp.check_result(gp.gp_camera_file_get(self._camera, camera_filepath.folder, camera_filepath.name, gp.GP_FILE_TYPE_NORMAL))
                            gp.check_result(gp.gp_file_save(camera_file, target))
                            if delete:
                                logging.getLogger().debug(f"Delete image '%s'", camera_filepath.name)
                                gp.check_result(gp.gp_camera_file_delete(self._camera, camera_filepath.folder, camera_filepath.name))
                        else:
                            logging.getLogger().info(f"Image link for '%s'", target)
                            with open(target + self._LINK_EXTENSION, "w") as file:
                                file.write("%s\n%s\n%s\n%s" % (self._camera_id, camera_filepath.folder, camera_filepath.name, now_s))
                        if kwargs.get("preset", False):
                            # generate XMP file with the same name, see https://github.com/adobe/XMP-Toolkit-SDK/blob/main/docs/
                            # https://www.digitalgalen.net/Documents/External/XMP/XMPSpecificationPart2.pdf

                            namespaces = {
                                "x": "adobe:ns:meta/",
                                "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
                                "xmp": "http://ns.adobe.com/xap/1.0/",
                                "dc": "http://purl.org/dc/elements/1.1/",
                                "tiff": "http://ns.adobe.com/tiff/1.0/",
                                "photoshop": "http://ns.adobe.com/photoshop/1.0/",
                            }
                            custom_tree = etree.Element("{%s}xmpmeta" % (namespaces["x"]), nsmap={"x": namespaces["x"]})
                            rdf = etree.SubElement(custom_tree, "{%s}RDF" % (namespaces["rdf"]), nsmap={"rdf": namespaces["rdf"]})
                            now_s2 = now.strftime("%Y-%m-%dT%H:%M:%S")
                            description = etree.SubElement(
                                rdf,
                                "{%s}Description" % (namespaces["rdf"]),
                                attrib={
                                    "{%s}about" % (namespaces["rdf"]) : fname + fext,
                                    "{%s}CreateDate" % (namespaces["xmp"]): now_s2,
                                    "{%s}ModifyDate" % (namespaces["xmp"]): now_s2,
                                },
                                nsmap={
                                    "xmp": namespaces["xmp"],
                                    "dc": namespaces["dc"],
                                    "tiff": namespaces["tiff"],
                                    "photoshop": namespaces["photoshop"],
                                }
                            )
                            orientation = None
                            rotation = kwargs.get("rotation", 0)
                            if kwargs.get("flipped", False):
                                if rotation == 0:
                                    orientation = 2
                                elif rotation == 90:
                                    orientation = 5
                                elif rotation == 180:
                                    orientation = 4
                                elif rotation == 270:
                                    orientation = 7
                            else:
                                if rotation == 0:
                                    orientation = 1
                                elif rotation == 90:
                                    orientation = 6
                                elif rotation == 180:
                                    orientation = 3
                                elif rotation == 270:
                                    orientation = 8
                            if orientation != None:
                                description.set("{%s}Orientation" % (namespaces["tiff"]), "%s" % (orientation))

                            if kwargs.get("negative", None) != None:
                                etree.SubElement(description, "{%s}Source" % (namespaces["photoshop"])).text = "%s film 35mm" % ("negative" if kwargs["negative"] else "positive")

                            description.set("{%s}Identifier" % (namespaces["dc"]), "%s/%s" % (project_id, film_id))

                            # add info about digie35
                            dev_info = {}
                            if digitizer_info != None:
                                dev_info["device"] = "%s v%s #%s" % (digitizer_info["human_name"], digitizer_info["version"], digitizer_info["serial_number"])
                            else:
                                dev_info["device"] = digitizer.__class__.__name__
                            dev_info["adapters"] = ",".join(f"{value.ID}" for key, value in digitizer._adapters.items())

                            color = digitizer.get_current_backlight_color_and_exposure()
                            if color[0] != None:
                                dev_info["bl_color"] = color[0]
                                dev_info["bl_exposure"] = color[1]
                                dev_info["bl_gain"] = color[2]
                            dev_info["preset"] = kwargs["preset"]
                            etree.SubElement(description, "{%s}Instructions" % (namespaces["photoshop"])).text = ";".join(f"{key}:{value}" for key, value in dev_info.items())

                            if isinstance(kwargs["preset"], str) and kwargs["preset"] != self._XMP_NO_PRESET:
                                # data can be optionally in attribute or subelement
                                preset_filepath = os.path.join(self._preset_dir, kwargs["preset"] + self._XMP_EXTENSION)
                                #logging.getLogger().debug(f"XMP preset: '%s'", preset_filepath)
                                preset_tree = etree.parse(preset_filepath).getroot()
                                preset_descriptions = preset_tree.xpath(".//rdf:Description", namespaces=namespaces)
                                if (preset_descriptions):
                                    preset_description = preset_descriptions[0]
                                    # logging.getLogger().debug("Preset Description:\n%s" % (etree.tostring(etree.ElementTree(preset_description), pretty_print=True).decode()))

                                    # merge namespaces, we need clone subelement as seems nsmap cannot be updated
                                    preset_nsmap = preset_description.nsmap
                                    for prefix, uri in description.nsmap.items():
                                        if prefix not in preset_nsmap:
                                            # print(f"Add namespace: {prefix}=\"{uri}\"")
                                            preset_nsmap[prefix] = uri

                                    new_description = etree.SubElement(preset_description.getparent(), preset_description.tag, {}, preset_nsmap)

                                    # copy attributes
                                    for attr, value in description.attrib.items():
                                        # print("set attr: %s = %s" % (attr, value))
                                        new_description.set(attr, value)

                                    # copy subelements
                                    # merge elements
                                    elems = description.xpath("*")
                                    if elems:
                                        for elem in elems:
                                            elem_name = elem.tag
                                            # print("merging elem: %s" % (elem_name))
                                            new_description.append(elem)

                                    # merge preset attributes
                                    for attr, value in preset_description.attrib.items():
                                        if attr not in new_description.attrib:
                                            # print("merging preset attr: %s" % (attr))
                                            elems = new_description.findall(f"{attr}")
                                            if not elems:
                                                new_description.set(attr, value)
                                    # merge preset elements
                                    elems = preset_description.xpath("*")
                                    if elems:
                                        for elem in elems:
                                            elem_name = elem.tag
                                            # print("merging elem: %s" % (elem_name))
                                            if elem_name not in new_description.attrib and not new_description.findall(f"{elem_name}"):
                                                new_description.append(elem)

                                    #logging.getLogger().debug("New Description:\n%s" % (etree.tostring(etree.ElementTree(new_description), pretty_print=True).decode()))
                                    preset_description.getparent().append(new_description)
                                    preset_description.getparent().remove(preset_description)

                                    output_tree = preset_tree
                                else:
                                    output_tree = custom_tree
                            else:
                                output_tree = custom_tree

                            target_xml = etree.tostring(output_tree, pretty_print=True, encoding="utf-8").decode("utf-8")
                            target_xmp = target_no_ext + self._XMP_EXTENSION
                            logging.getLogger().debug(f"XMP file: '%s'", target_xmp)
                            with open(target_xmp, "w", encoding="utf-8") as f:
                                f.write(target_xml)

                        if self._frame_buffer != None:
                            frame = self._frame_buffer.get_latest_frame(started_timestamp - datetime.timedelta(seconds=2))
                            if frame != None:
                                save_preview = kwargs.get("save_preview", False)
                                preview_image_name = os.path.join(project_id, film_id, os.path.basename(target_no_ext)+fext)
                                preview_json =  {
                                    "rotation": kwargs.get("rotation", 0),
                                    "flipped": kwargs.get("flipped", False),
                                    "negative": kwargs.get("negative", False),
                                    "size": len(frame) if frame != None else 0,
                                    "stamp": now_s,
                                    "image_name": preview_image_name,
                                }
                                if not save_preview:
                                    preview_json["cache_only"] = not save_preview
                                self._snapshot_list.add(preview_json["image_name"], {
                                    "json": preview_json,
                                    "frame": frame,
                                })
                                if save_preview:
                                    preview_path = self._get_path(project_id, film_id, True)
                                    if not os.path.isdir(preview_path):
                                        os.makedirs(preview_path)
                                    preview_target = os.path.join(preview_path, os.path.basename(target_no_ext)+fext)

                                    target_jpg = preview_target + self._PREVIEW_SUFFIX
                                    logging.getLogger().debug(f"Preview JPG file: '%s'", target_jpg)
                                    with open(target_jpg, "wb") as f:
                                        f.write(frame)

                                    target_json = preview_target + self._PREVIEW_SUFFIX_2
                                    logging.getLogger().debug(f"Preview JSON file: '%s'", target_json)
                                    with open(target_json, "w", encoding="utf-8") as f:
                                        f.write(json.dumps(preview_json))

                    finally:
                        if not wire_trigger:
                            self._close_camera()
                except Exception as e:
                    logging.getLogger().error(e, exc_info=True)
                    error = repr(e)

                msg = {
                    "cmd": "DOWNLOAD",
                    "payload": {
                        "name": camera_filepath.name,
                        "file_path": target,
                        "volume": self.get_volume_info(),
                    }}
                if preview_image_name != None:
                    msg["payload"]["preview_image_name"] = preview_image_name
                if client_context != None:
                    msg["payload"]["client_context"] = client_context
                if error != None:
                    msg["payload"]["error"] = error
                send_thread = Thread(target=run_send, kwargs={
                    "websocket": websocket,
                    "message": msg
                    })   # to avoid running event loop error, async/await pain
                send_thread.name = "download_notify"
                send_thread.start()
                send_thread.join()
            finally:
                self._capture_in_progress = False
                self._camera_action = None
                self._broadcast_capture_status_from_event()
                self._release_capture_lock()
        except Exception as e:
            # handle all unhandled exceptions
            logging.getLogger().error(e, exc_info=True)

    def capture(self, websocket, wire_trigger, camera_id, project_id, film_id, client_context = None, **kwargs):
        if self._capture_in_progress:  # but not preview capture
            raise CameraControlError("Capture in progress")
        # do not switch off backlight in timer when capturing
        save_bl_auto_off = digitizer.props.get("BL_AUTO_OFF_ENABLE")
        digitizer.props.set("BL_AUTO_OFF_ENABLE", False)
        try:
            color = digitizer.get_current_backlight_color()
            if color == None or color == "preview":
                raise CameraControlError("Backlight is switched off")
            file_template = kwargs.get("file_template", {"template_id": "", "values": {}})
            # prevalidate template values
            tpl2 = self.validate_file_template(file_template["template_id"], file_template["values"], project_id, film_id)
            if tpl2.get("errors", None):
                raise CameraControlError("Filename validation error: %s" % (tpl2["errors"], ))

            self._acquire_capture_lock()
            self._capture_in_progress = True
            self._camera_action = "shoot"
            self._broadcast_capture_status_from_event()
            try:
                adapter = digitizer.get_adapter()
                if issubclass(type(adapter), digie35core.StepperMotorAdapter):
                    if adapter.props.get("FP_AUTO", False):
                        adapter.flatten_plane(True)
                        time.sleep(self._FLATTEN_TIMEOUT)

                started_timestamp = datetime.datetime.now(datetime.timezone.utc)
                self._get_snapshot(kwargs.get("snapshot_url", False))

                logging.getLogger().debug(f"CameraId: {camera_id}, wire_trigger: {wire_trigger}")
                if wire_trigger:
                    digitizer.set_io_states({"focus": 0, "shutter": 0})
                    digitizer.set_io_states({"focus": 1})
                    time.sleep(self._WIRE_FOCUS_TIMEOUT)
                    if not kwargs.get("focus+shutter", False):
                        digitizer.set_io_states({"focus": 0, })
                    digitizer.set_io_states({"shutter": 1})
                    time.sleep(self._WIRE_SHUTTER_TIMEOUT)
                    digitizer.set_io_states({"focus": 0, "shutter": 0})

                    fake_name = "captbywire"
                    class FilePath(object):
                        name = fake_name + ".zzz"  # we need a fake 3 char extension for various places in code
                        folder = ""

                    camera_filepath = FilePath()
                    tpl2 = self.validate_file_template(file_template["template_id"], file_template["values"], project_id, film_id, fake_name, started_timestamp.astimezone())
                    # prevalidated so error should not happen

                    time.sleep(kwargs.get("delay", 0)/1000)
                    download_thread = Thread(target=self._do_download, kwargs=kwargs | {"project_id": project_id, "film_id": film_id, "camera_filepath": camera_filepath, "target_filename": tpl2["filename"], "websocket": websocket, "client_context": client_context, "wire_trigger": wire_trigger, "download": False, "delete": False, "started_timestamp": started_timestamp})
                    download_thread.name = "download"
                    download_thread.start()

                else:
                    self._open_camera(camera_id)
                    try:
                        # Take the metering snapshot immediately before the
                        # shutter operation.  The reply itself arrives later,
                        # but its standalone payload can also be used by a
                        # following Half press or other camera action.
                        metering = []
                        count = 0
                        capturetarget = None
                        while True:
                            capturetarget_cfg = None
                            save_capturetarget = None
                            if 'capturetarget' in self._camera_config_list:
                                # Do not retrieve the complete configuration tree here.
                                # On Nikon Z bodies that costs seconds, while this one
                                # virtual setting is all capture needs.
                                try:
                                    capturetarget_cfg = self._camera.get_single_config("capturetarget")
                                    save_capturetarget = capturetarget_cfg.get_value()
                                    logging.getLogger().debug("savetarget: %s", save_capturetarget)
                                    choice_index = 0 if kwargs.get("delete", True) else 1
                                    target_value = capturetarget_cfg.get_choice(choice_index)
                                    if target_value != save_capturetarget:
                                        logging.getLogger().debug("capturetarget: %s", target_value)
                                        capturetarget_cfg.set_value(target_value)
                                        self._camera.set_single_config("capturetarget", capturetarget_cfg)
                                    else:
                                        save_capturetarget = None
                                except gp.GPhoto2Error as error:
                                    # A listed virtual setting may still be unavailable in
                                    # the active camera mode; capture can continue normally.
                                    logging.getLogger().debug("Cannot read capturetarget: %s", error)
                                    capturetarget_cfg = None
                                    save_capturetarget = None

                            try:
                                if (self._camera_abilities.operations & gp.GP_OPERATION_CAPTURE_IMAGE) != 0:
                                    # first try capture (= trigger+wait_for_event)
                                    logging.getLogger().debug("camera.capture()")
                                    camera_filepath = self._camera.capture(gp.GP_CAPTURE_IMAGE)

                                elif (self._camera_abilities.operations & gp.GP_OPERATION_TRIGGER_CAPTURE) != 0:
                                    logging.getLogger().debug("camera.trigger()")
                                    self._camera.trigger_capture()
                                    ts = time.monotonic()
                                    while True:
                                        event_type, camera_filepath = self._camera.wait_for_event(self._MAX_TRIGGER_TIMEOUT)
                                        if event_type == gp.GP_EVENT_FILE_ADDED:
                                            break
                                        if time.monotonic() - ts > self._MAX_TRIGGER_TIMEOUT / 1000:
                                            raise CameraControlError("No response from camera")
                                break
                            except Exception as e:
                                count += 1
                                if count > 1:
                                    raise e
                                logging.getLogger().error(e, exc_info=True)
                                # self._reinit_camera()

                        metering = self._read_metering_values()
                        logging.getLogger().debug('Camera file path: {0}/{1}'.format(camera_filepath.folder, camera_filepath.name))

                        if save_capturetarget is not None and capturetarget_cfg is not None:
                            logging.getLogger().debug("restore target: %s", save_capturetarget)
                            capturetarget_cfg.set_value(save_capturetarget)
                            self._camera.set_single_config("capturetarget", capturetarget_cfg)

                        fname, fext = os.path.splitext(camera_filepath.name)
                        tpl2 = self.validate_file_template(file_template["template_id"], file_template["values"], project_id, film_id, fname, started_timestamp.astimezone())
                        # prevalidated so error should not happen

                        time.sleep(0.2)   # sometimes when from unknown reason is not stored more file in Sony buffer and we start moving before capture is processed even camera says that is ok

                        # leave asap to allow move commands
                        download_thread = Thread(target=self._do_download, kwargs=kwargs | {"project_id": project_id, "film_id": film_id, "camera_filepath": camera_filepath, "target_filename": tpl2["filename"], "websocket": websocket, "client_context": client_context, "wire_trigger": wire_trigger, "started_timestamp": started_timestamp})
                        download_thread.name = "download"
                        download_thread.start()
                    except Exception as e:
                        logging.getLogger().error(e, exc_info=True)
                        self._close_camera()
                        raise e
            except Exception as e:
                self._capture_in_progress = False
                self._camera_action = None
                self._broadcast_capture_status_from_event()
                self._release_capture_lock("error")
                raise e
        finally:
            digitizer.props.set("BL_AUTO_OFF_ENABLE", save_bl_auto_off)

        return {
            "camera": self._camera_model,
            "name": camera_filepath.name,
            "target_name": tpl2["filename"],
            "folder": camera_filepath.folder,
            "battery": self._camera_battery,
            "metering": metering if not wire_trigger else [],
        }

    def _get_snapshot(self, snapshot_url):
        # Wake an idle HDMI source for capture/analyze, bounded by the snapshot timeout.
        if self._frame_buffer is not None and self._frame_buffer.hdmi_enabled:
            self._frame_buffer.snapshot()


    def _broadcast_capture_status_from_event(self):
        send_thread = Thread(target=self._broadcast_camera_status, kwargs={
            })   # to avoid running event loop error, async/await pain
        send_thread.name = "capture_notify"
        send_thread.start()
        send_thread.join()

    def _broadcast_camera_status(self):
        message = {"cmd": "CAMERA", "payload": {"usbpreview": self._camera_preview,
                  "capturing": self._capture_in_progress, "camera_action": self._camera_action}}
        logging.getLogger().debug("broadcast: %s", message)
        for websocket in ws_control_clients.copy():
            asyncio.run(send(websocket, message))

    def _switch_to_preview_mode(self):
        if self._camera_model == 'unknown':
            # find the capture size class config item
            # need to set this on my Canon 350d to get preview to work at all
            camera_config = self._camera.get_config()
            OK, capture_size_class = gp.gp_widget_get_child_by_name(camera_config, 'capturesizeclass')
            if OK >= gp.GP_OK:
                # set value
                value = capture_size_class.get_choice(2)
                capture_size_class.set_value(value)
                # set config
                self._camera.set_config(camera_config)
        else:
            # put camera into preview mode to raise mirror
            gp.gp_camera_capture_preview(self._camera) # OK, camera_file

        logging.getLogger().debug(f"Started capture view (extended lens/raised mirror) on camera '%s'" % (self._camera_model))

    def _switch_to_capture_mode(self):
        camera_config = self._camera.get_config()
        # https://github.com/gphoto/gphoto2/issues/195
        logging.getLogger().debug("gp.gp_widget_get_child_by_name(camera_config, 'capture')")
        OK, capture = gp.gp_widget_get_child_by_name(camera_config, 'capture')
        if OK >= gp.GP_OK:
            capture.set_value(0)
            self._camera.set_config(camera_config)
        logging.getLogger().debug(f"Stopped capture view (retracted lens/released mirror) on camera (%s)" % (OK))

    def _do_preview(self, fifo):
        try:
            self._camera_preview = True
            try:
                self._broadcast_camera_status()
                try:
                    while not self._stop_preview_flag:
                        # capture preview image
                        self._acquire_capture_lock("", logging.DEBUG-1)
                        try:
                            logging.getLogger().log(logging.DEBUG-1, "gp.gp_camera_capture_preview()")
                            OK, camera_file = gp.gp_camera_capture_preview(self._camera)  # in JPG
                            if OK < gp.GP_OK:
                                logging.getLogger().error(f"Failed to capture preview: %s: %s" % (OK, gp.gp_result_as_string(OK)))
                                # Sony fails to preview without a obvious reason and USB reinit is required
                                self._reinit_camera()
                                continue
                            logging.getLogger().log(logging.DEBUG-1, "camera_file.get_data_and_size()")
                            file_data = camera_file.get_data_and_size()
                            #logging.getLogger().debug(f"%s" % file_data)
                        finally:
                            self._release_capture_lock("", logging.DEBUG-1)


                        data = memoryview(file_data)
                        # logging.getLogger().debug(f"write fifo: %d" % data.nbytes)
                        if fifo != None:
                            try:
                                os.write(fifo, data)
                            except OSError as e:
                                if e.errno == errno.EPIPE:
                                    break
                                elif e.errno == errno.EWOULDBLOCK:
                                    pass
                                else:
                                    logging.getLogger().error(f"Errno: %d" % e.errno)
                                    raise
                        if self._frame_buffer != None:
                            # logging.getLogger().debug(f"Write frame buffer: %s" % len(data))
                            self._frame_buffer.write(data)

                        time.sleep(self._preview_delay)

                finally:
                    if fifo != None:
                        logging.getLogger().debug(f"close FIFO")
                        os.close(fifo)

                self._acquire_capture_lock("2")
                try:
                    self._switch_to_capture_mode()
                finally:
                    self._release_capture_lock("2")

            finally:
                try:
                    self._close_camera()
                except Exception as e:
                    logging.getLogger().error(e, exc_info=True)
                self._camera_preview = False
                if self._hdmi_preview is not None:
                    self._hdmi_preview.start()
                self._broadcast_camera_status()
                logging.getLogger().debug(f"Preview thread terminated")
        except Exception as e:
            # handle all unhandled exceptions
            logging.getLogger().error(e, exc_info=True)

    def start_preview(self, camera_id):
        if not self._camera_preview:
            if self._frame_buffer == None and self._fifopath == None:
                raise CameraControlError(f"Neither FIFO not HTTP server are activated")

            if self._fifopath != None:
                logging.getLogger().debug(f"Check FIFO: %s" % self._fifopath)
                if not os.path.exists(self._fifopath) or not stat.S_ISFIFO(os.stat(self._fifopath).st_mode):
                    raise CameraControlError(f"FIFO '%s' does not exists" % self._fifopath)
                try:
                    logging.getLogger().debug(f"open FIFO: %s" % self._fifopath)
                    fifo = os.open(self._fifopath, os.O_NONBLOCK | os.O_WRONLY)  # os.O_BINARY
                except OSError as e:
                    if e.errno == errno.ENXIO:
                        raise CameraControlError("FIFO server is not running")
                    else:
                        raise
            else:
                fifo = None
            try:
                self._acquire_capture_lock()
                try:
                    self._open_camera(camera_id)
                    try:
                        if self._hdmi_preview is not None:
                            self._hdmi_preview.select_usb()
                        self._switch_to_preview_mode()
                        self._stop_preview_flag = False
                        self._preview_thread = Thread(target=self._do_preview, kwargs={"fifo": fifo})
                        self._preview_thread.name = "preview"
                        self._preview_thread.start()

                    except Exception as e:
                        self._close_camera()
                        raise e
                finally:
                   self._release_capture_lock()
            except:
                if self._hdmi_preview is not None:
                    self._hdmi_preview.start()
                if fifo != None:
                    os.close(fifo)
                raise
        return {
            "camera_id": camera_id,
            "usbpreview": True,
        }

    def stop_preview(self, camera_id):
        if self._camera_preview:
            self._stop_preview_flag = True
            self._preview_thread.join()
        return {
            "camera_id": camera_id,
            "usbpreview": False,
        }

    def _check_id(self, id, fld):
        if id == "":
            raise CameraControlError(f"Empty %s value" % fld)
        reg = re.compile("^[a-zA-Z0-9_\-]+$")
        if not reg.match(id):
            raise CameraControlError(f"Wrong {fld} value: {id}")

    def create_project(self, project_id, project_descr=None, settings=None):
        self._check_project_exists(project_id, True)
        GallerySettings.validate(settings if settings is not None else {})
        if project_descr is not None and not isinstance(project_descr, str):
            raise ValueError("Description must be text")
        path = self._get_path(project_id)
        if not os.path.isdir(path):
            os.mkdir(path)
        return self.update_project(project_id, project_descr, settings)

    def get_project(self, project_id, film_id = None):
        self._check_project_exists(project_id)
        settings = self._gallery_settings(project_id).load()
        result = {"id": project_id, "descr": settings.get("description", ""), "settings": settings}
        if film_id != None:
            path = self._get_path(project_id, film_id)
            if os.path.isdir(path):
                result["film"] = self.get_film(project_id, film_id)
        else:
            filenames = os.listdir(self._get_path(project_id))
            filenames.sort()
            films = []
            for filename in filenames:
                if filename[0] == ".":
                    continue
                path = self._get_path(project_id, filename)
                if os.path.isdir(path):
                    try:
                        films.append(self.get_film(project_id, filename))
                    except Exception as e:
                        logging.getLogger().error("Cannot append film %s/%s: %s", project_id, filename, e)
            result["film_list"] = films
        return result

    def update_project(self, project_id, project_descr=None, settings=None):
        self._check_project_exists(project_id)
        self._gallery_settings(project_id).update(settings, project_descr)
        return self.get_project(project_id)

    def delete_project(self, project_id):
        self._check_project_exists(project_id)
        self._gallery_settings(project_id).delete_empty_directory()
        return {"status": "OK"}

    def list_projects(self):
        filenames = os.listdir(self._get_path(""))
        logging.getLogger().debug(f"LIST PROJ: %s", filenames)
        filenames.sort()
        projects = []
        for filename in filenames:
            if filename[0] == ".":
                continue
            path = self._get_path(filename)
            if os.path.isdir(path):
                if os.path.isfile(os.path.join(path, self._DESCRIPTION_FILENAME)) or os.path.isfile(os.path.join(path, self._SETTINGS_FILENAME)):
                    try:
                        projects.append(self.get_project(filename))
                    except Exception as e:
                        logging.getLogger().error("Cannot add project %s: %s", filename, e)
        return {"project_list": projects}

    def create_film(self, project_id, film_id, film_descr=None, settings=None):
        self._check_film_exists(project_id, film_id, True)
        GallerySettings.validate(settings if settings is not None else {})
        if film_descr is not None and not isinstance(film_descr, str):
            raise ValueError("Description must be text")
        path = self._get_path(project_id, film_id)
        os.mkdir(path)
        return self.update_film(project_id, film_id, film_descr, settings)

    def update_film(self, project_id, film_id, film_descr=None, settings=None):
        self._check_film_exists(project_id, film_id)
        self._gallery_settings(project_id, film_id).update(settings, film_descr)
        return self.get_film(project_id, film_id)

    def delete_film(self, project_id, film_id):
        self._check_film_exists(project_id, film_id)
        self._gallery_settings(project_id, film_id).delete_empty_directory()
        return {"status": "OK"}

    def get_film(self, project_id, film_id):
        self._check_film_exists(project_id, film_id)
        settings = self._gallery_settings(project_id, film_id).load()
        result = {"id": film_id, "descr": settings.get("description", ""), "settings": settings}
        path = self._get_path(project_id, film_id)
        filenames = os.listdir(path)
        picture_files = {}
        for filename in filenames:
            if filename[0] == ".":
                continue
            filepath = os.path.join(path, filename)
            if os.path.isfile(filepath):
                fname, fext = os.path.splitext(filename)
                if fext == self._XMP_EXTENSION:
                    continue
                is_link = fext == self._LINK_EXTENSION
                if is_link:
                    # just placehorder to file in camera
                    if fname in list(picture_files):
                        # real picture also exists
                        continue
                else:
                    fname = filename
                if len(fname) > 4 and fname[len(fname)-4] == "." and (is_link or os.path.getsize(filepath) > self._MIN_PICTURE_FILE_SIZE):   # expected 3 char extension and minimal size to filter out potential metadata or so
                    picture_files[fname] = {"name": fname}
                    picture_files[fname].update({
                        "modified": os.path.getmtime(filepath),
                        "camera_only": is_link,
                        "xmp": os.path.isfile(os.path.join(path, os.path.splitext(fname)[0] + self._XMP_EXTENSION)),
                        "preview_json": os.path.isfile(os.path.join(self._get_path(project_id, film_id, True), fname + self._PREVIEW_SUFFIX_2)),
                    })
                    if not is_link:
                        picture_files[fname] |= {"size": os.path.getsize(filepath)}
                    preview_filepath = os.path.join(self._get_path(project_id, film_id, True), fname + self._PREVIEW_SUFFIX)
                    # logging.getLogger().debug("Preview filepath: %s" % (preview_filepath))
                    if os.path.isfile(preview_filepath):
                        picture_files[fname] |= {"preview": True}
        pictures = []
        for key in list(picture_files):
            pictures.append(picture_files[key])
        pictures.sort(key=lambda x: x.get("name"))
        result["captured"] = pictures
        return result

    def delete_captures(self, project_id, film_id, names, volume, request_id=None):
        """Delete only listed film captures and their local companions, never camera files."""
        result = {"deleted": [], "errors": {}, "request_id": request_id}
        try:
            from pathlib import Path
            if volume != (self._cur_volume if self._media_dir is not None else True):
                raise CameraControlError("Storage changed; refresh the film before deleting")
            if self._capture_in_progress:
                raise CameraControlError("Cannot delete while capturing")
            for part in (project_id, film_id):
                if not isinstance(part, str) or not part or part in (".", "..") or any(c in part for c in "/\\:"):
                    raise CameraControlError("Invalid film path")
            root = Path(self._cur_proj_dir).resolve()
            for directory in (root / project_id, root / project_id / film_id,
                              root / self._PREVIEW_SUBDIR, root / self._PREVIEW_SUBDIR / project_id,
                              root / self._PREVIEW_SUBDIR / project_id / film_id):
                if directory.is_symlink():
                    raise CameraControlError("Refusing to delete through a symbolic link")
            folder = Path(self._get_path(project_id, film_id)).resolve()
            previews = Path(self._get_path(project_id, film_id, True)).resolve()
            if not folder.is_relative_to(root) or not previews.is_relative_to(root):
                raise CameraControlError("Invalid film path")
            captures = {item["name"]: item for item in self.get_film(project_id, film_id)["captured"]}
            if not isinstance(names, list) or not names or any(not isinstance(n, str) or n not in captures or any(c in n for c in "/\\:") for n in names):
                raise CameraControlError("Invalid capture selection; refresh the film")
            remaining = set(captures)
            for name in dict.fromkeys(names):
                try:
                    stem = os.path.splitext(name)[0]
                    targets = [previews / (name + self._PREVIEW_SUFFIX), previews / (name + self._PREVIEW_SUFFIX_2)]
                    if not any(other != name and os.path.splitext(other)[0] == stem for other in remaining):
                        targets.append(folder / (stem + self._XMP_EXTENSION))
                    targets.extend([folder / (name + self._LINK_EXTENSION), folder / name])
                    for target in targets:
                        if target.is_symlink() or not target.resolve().is_relative_to(root):
                            raise CameraControlError("Refusing to delete a symbolic link")
                        if target.exists() and not target.is_file():
                            raise CameraControlError("Expected a regular file")
                    for target in targets:
                        target.unlink(missing_ok=True)
                    if self._snapshot_list:
                        self._snapshot_list.remove(f"{project_id}/{film_id}/{name}")
                    remaining.discard(name)
                    result["deleted"].append(name)
                except (OSError, CameraControlError) as error:
                    result["errors"][name] = str(error)
        except (OSError, CameraControlError) as error:
            result["error"] = str(error)
        return result

    def move_captures(self, project_id, film_id, target_project, target_film, names, volume, request_id=None):
        from digie35.film_files import move_film_files
        result = {"moved": [], "request_id": request_id}
        try:
            if volume != (self._cur_volume if self._media_dir is not None else True):
                raise CameraControlError("Storage changed; refresh the film")
            if self._capture_in_progress:
                raise CameraControlError("Cannot move while capturing")
            self._check_id(project_id, "project")
            self._check_id(film_id, "film")
            self._check_id(target_project, "target project")
            self._check_id(target_film, "target film")
            self._check_film_exists(target_project, target_film)
            captures = {item["name"]: item for item in self.get_film(project_id, film_id)["captured"]}
            result["moved"] = move_film_files(self._cur_proj_dir, project_id, film_id,
                                                target_project, target_film, names, captures)
            if self._snapshot_list:
                for name in result["moved"]:
                    self._snapshot_list.remove(f"{project_id}/{film_id}/{name}")
                    self._snapshot_list.remove(f"{target_project}/{target_film}/{name}")
        except (OSError, ValueError, CameraControlError) as error:
            result["error"] = str(error)
        return result

    def list_presets(self):

        result = [self._XMP_NO_PRESET]
        filenames = os.listdir(self._preset_dir)
        filenames.sort()
        for filename in filenames:
            if filename[0] == ".":
                continue
            filepath = os.path.join(self._preset_dir, filename)
            if os.path.isfile(filepath):
                fname, fext = os.path.splitext(filename)
                if fext == self._XMP_EXTENSION:
                    result.append(fname)
        return result

    def load_file_template(self, template_id):
        if not template_id:
            return None
        return FileTemplates.validate(file_templates.get(template_id)["text"])

    def list_file_templates(self):
        return {item["id"]: item["name"] for item in file_templates.list()["templates"]}

    def get_file_template_options(self, template_id):
        result = {"template_id": template_id, "parts": {}}
        tpl = self.load_file_template(template_id)   # allow refresh in cache from file
        if template_id != "":
            for part_id in list(tpl.get("parts", {})):
                part = tpl["parts"][part_id]
                editable = part.get("editable", True);
                if part.get("enabled", True) and editable:
                    part_type = part.get("type")
                    part2 = {"type": part_type}
                    if part.get("multi", False):
                        part2["multi"] = True
                    if "name" in part:
                        part2["name"] = part["name"]
                    if part_type == "string":
                        if "regex" in part:
                            part2["regex"] = part["regex"]
                        max_length = part.get("max_length", 0)
                        if max_length > 0:
                            part2["max_length"] = max_length
                    elif part_type == "number":
                        if "min" in part:
                            part2["min"] = part["min"]
                        if "max" in part:
                            part2["max"] = part["max"]
                    elif part_type == "bool":
                        part2["values"] = {
                            str(part.get("false_value", "0")): part.get("false_str", part.get("false_value", "0")),
                            str(part.get("true_value", "1")): part.get("true_str", part.get("true_value", "1")),
                        }
                    elif part_type == "counter":
                        pass
                    elif part_type == "datetime":
                        pass
                    elif part_type == "enum":
                        values = []
                        for val in part.get("values", []):
                            if val.get("enabled", True) and val.get("value") != None:
                                values.append({"id": val["value"], "name": val.get("name", val["value"])})
                        if values:
                            part2["values"] = values
                    else:
                        raise CameraControlError("Wrong template type: %s" % (part_type))
                    if "description" in part:
                        part2["description"] = part["description"]
                    if not editable is True:
                        if not editable in ["film", "capture"]:
                            raise CameraControlError("Wrong editable type: %s" % (editable))
                        part2["container"] = editable
                    result["parts"][part_id] = part2
        return result

    def _make_default_values(self, parts, values):
        result = values.copy()   # to avoid undefined variables in expressions
        for part_id in list(parts):
            if not part_id in values:
                part = parts[part_id]
                part_type = part.get("type")
                if part_type in ("number", "counter", "bool"):
                    result[part_id] = 0
                elif part_type == "enum":
                    result[part_id] = ""  # None dislikes
                else:
                    result[part_id] = ""
        return result

    def validate_file_template(self, template_id, values, project_id, film_id, camera_filename="capt0000", now = datetime.datetime.now()):
        parts2 = {}
        actions = []
        errors = {}
        result = {"template_id": template_id}
        use_default = True

        if template_id != "":
            tokens = {
                "project_id": project_id,
                "film_id": film_id,
                "camera_filename": camera_filename,
            }
            tpl = self.load_file_template(template_id)
            filename = ""
            for part_id in list(tpl.get("parts", {})):
                part = tpl["parts"][part_id]
                part_type = part.get("type")
                editable = part.get("editable", True)
                required = part.get("required", True)
                if not part.get("enabled", True):
                    continue
                eval_str = part.get("if")
                if eval_str:
                    b = False
                    try:
                        b = simple_eval(eval_str, names=self._make_default_values(tpl.get("parts", {}), values))
                    except Exception as e:
                        logging.getLogger().error(e)

                    if editable:
                        parts2.setdefault(part_id, {})["enabled"] = b
                    if not b:
                        continue

                part_str = ""
                if part_type == "datetime":
                    if not editable or not part_id in values or values[part_id].upper() == "NOW":
                        values[part_id] = now.strftime(part.get("format", "%Y%m%d%H%M%S"))
                    part_str = values[part_id]
                elif part_type == "string":
                    if not editable or not part_id in values:
                        values[part_id] = part.get("value", "") if not editable or required else None
                    if values[part_id] != None:
                        values[part_id] = values[part_id].format(**tokens | values)
                        regex = part.get("regex", "")
                        if regex != "":
                            if not re.fullmatch(regex, values[part_id]):
                                errors[part_id] = "Invalid string '%s'" % values[part_id]
                                continue
                        max_length = part.get("max_length", 0)
                        part_str = values[part_id][:max_length] if max_length > 0 else values[part_id]
                        values[part_id] = part_str
                elif part_type == "number":
                    # Capture validates twice; the first pass normalizes numbers
                    # to int in this same values dictionary.
                    number = values.get(part_id)
                    valid_number = type(number) is int or (
                        isinstance(number, str) and re.fullmatch(r"[+-]?\d+", number) is not None
                    )
                    if not editable or not valid_number:
                        values[part_id] = part.get("value") if not editable or required else None
                    if values[part_id] != None:
                        mn = part.get("min", -sys.maxsize - 1)
                        mx = part.get("max", sys.maxsize)
                        try:
                            values[part_id] = int(values[part_id])
                        except:
                            values[part_id] = 0
                        values[part_id] = min(max(mn, values[part_id]), mx)
                        part_str = str(abs(values[part_id])).zfill(part.get("digits", 0))
                        if (values[part_id] < 0):
                            part_str = "-" + part_str
                elif part_type == "bool":
                    if not editable or not part_id in values:
                        values[part_id] = 0
                    part_str = str(part.get("true_value", 1) if values[part_id] else part.get("false_value", 0))
                elif part_type == "enum":
                    if not editable or not part_id in values:
                        values[part_id] = part.get("value") if not editable or required else None
                    if values[part_id] != None:
                        found = False
                        for val in part.get("values", []):
                            if val.get("enabled", True) and val.get("value") == values[part_id]:
                                found = True
                                part_str = val.get("value")
                                break
                        if not found:
                            errors[part_id] = "Invalid option '%s'" % values[part_id]
                            continue

                        part_str = values[part_id]
                elif part_type == "counter":
                    mn = max(part.get("min", 1), 0)

                    if not editable or not part_id in values:
                        cnt = part.get("value", mn) if not editable or required else None
                    else:
                        try:
                            values[part_id] = int(values[part_id])
                        except:
                            values[part_id] = 0
                        cnt = max(values[part_id], mn)
                    if cnt != None:
                        if project_id != "" and film_id != "":
                            film = self.get_film(project_id, film_id)
                            regex = part.get("regex")
                            if not regex:
                                errors[part_id] = "Missing regex to get count from filename '%s'" % part_id
                                continue
                            ids = []
                            for capture in film["captured"]:
                                fname, fext = os.path.splitext(capture["name"])
                                match = re.search(regex, fname)
                                if match:
                                    n = int(match.group(1))
                                    if n >= cnt:
                                        ids.append(n)
                            ids = sorted(set(ids))   # make unique
                            for id in ids:
                                if id > cnt:
                                    # free slot found
                                    break
                                elif id == cnt:
                                    cnt += 1

                        values[part_id] = cnt
                        parts2.setdefault(part_id, {})["value"] = cnt
                        part_str = str(cnt).zfill(part.get("digits", 0))

                if part.get("used_in_pattern", True):
                    use_default = False
                    if part_str != "":
                        part_str = part.get("prefix", "") + part_str + part.get("suffix", "")
                    elif required:
                        errors[part_id] = "Missing value '%s'" % part_id
                        continue

                    filename += part_str

            if filename != "":
                if filename != os.path.basename(filename):
                    errors["*"] = "Vulnerable file template result (%s)" % (filename)

            for effect_id in list(tpl.get("effects", {})):
                effect = tpl["effects"][effect_id]
                b = True
                eval_str = effect.get("if")
                if eval_str:
                    b = False
                    try:
                        b = simple_eval(eval_str, names=self._make_default_values(tpl.get("parts", {}), values))
                    except Exception as e:
                        logging.getLogger().error(e)
                if b:
                    for action in effect.get("actions", []):
                        if "value" in action:
                            try:
                                action["value"] = simple_eval(action["value"], names=values)
                            except:
                                pass
                        actions.append(action)


        if use_default:
            filename = camera_filename + "_" + now.strftime("%Y%m%d%H%M%S")

        result["parts"] = parts2
        result["filename"] = filename
        result["actions"] = actions
        if errors:
            result["errors"] = errors
        return result


    def _get_path(self, project_id, film_id = "", preview = False):
        if self._cur_proj_dir == None:
            raise CameraControlError("Target directory is not specified")
        path = self._cur_proj_dir
        if preview:
            path = os.path.join(path, self._PREVIEW_SUBDIR)

        if project_id != "":
            path = os.path.join(path, project_id)
            if film_id:
                path = os.path.join(path, film_id)
        return path

    def _gallery_settings(self, project_id, film_id=""):
        return GallerySettings(self._get_path(project_id, film_id),
                               self._SETTINGS_FILENAME, self._DESCRIPTION_FILENAME)

    def _check_project_exists(self, project_id, neg = False):
        self._check_id(project_id, "project_id")
        path = self._get_path(project_id)
        if os.path.isdir(path):
            if neg:
                if os.path.isfile(os.path.join(path, self._DESCRIPTION_FILENAME)) or os.path.isfile(os.path.join(path, self._SETTINGS_FILENAME)):
                    raise CameraControlError(f"Project '%s' already exists" % project_id)
        else:
            if not neg:
                raise CameraControlError(f"Project '%s' does not exists" % project_id)

    def _check_film_exists(self, project_id, film_id, neg = False):
        self._check_project_exists(project_id)
        self._check_id(film_id, "film_id")
        path = self._get_path(project_id, film_id)
        if os.path.isdir(path):
            if neg:
                raise CameraControlError(f"Film '%s/%s' already exists" % (project_id, film_id))
        else:
            if not neg:
                raise CameraControlError(f"Film '%s/%s' does not exists" % (project_id, film_id))

    def get_volume_info(self, dir=None):
        if dir == None:
            dir = self._cur_proj_dir
        process = subprocess.Popen(["findmnt", "-J", "-o", "TARGET,SOURCE,PARTLABEL,SIZE,AVAIL,USE%", "--target", dir],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True)
        stdout, stderr = process.communicate()

        logging.getLogger().debug(f"targetinfo: %s" % stdout)
        if stderr != "":
            raise CameraControlError(f"findmnt error: %s" % stderr)
        if stdout == "":
            raise CameraControlError(f"Cannot get info about: %s" % dir)
        info = json.loads(stdout)
        logging.getLogger().debug(f"targetinfo: %s" % info)
        return info["filesystems"][0]

    def analyze_archived_preview(self, image_name):
        """Analyze the saved source JPEG and atomically update its sidecar."""
        from pathlib import Path
        import tempfile
        if "digie35image" not in globals():
            raise CameraControlError("Image analyzer is disabled")
        if not isinstance(image_name, str) or len(image_name.split("/")) != 3 or "\\" in image_name:
            raise CameraControlError("Invalid preview name")
        if any(part in ("", ".", "..") for part in image_name.split("/")):
            raise CameraControlError("Invalid preview name")
        root = Path(self._get_path("", preview=True)).resolve()
        image_path = (root / (image_name + ".preview.jpg")).resolve()
        info_path = (root / (image_name + ".preview.json")).resolve()
        if not image_path.is_relative_to(root) or not info_path.is_relative_to(root):
            raise CameraControlError("Invalid preview path")
        if not image_path.is_file() or not info_path.is_file():
            raise CameraControlError("A saved preview and its metadata are required; this preview may only be cached")
        analyzer = digie35image.ImageAnalysis(image_path.read_bytes())
        analyzer.analyze()
        vision = analyzer.get_result()
        with info_path.open(encoding="utf-8") as source:
            metadata = json.load(source)
        metadata["vision"] = vision
        content = json.dumps(metadata, ensure_ascii=False, indent=2, cls=digie35image.NumpyEncoder)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=info_path.parent, delete=False) as target:
                temporary = target.name
                target.write(content)
            os.replace(temporary, info_path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
        cached = self._snapshot_list.get(image_name) if self._snapshot_list else None
        if cached is not None:
            cached["json"] = json.loads(content)
        return {"image_name": image_name, "vision": vision}

    def analyze(self, **kwargs):
        if not "digie35image" in globals():
            raise CameraControlError(f"Image analyzer is disabled")
        started_timestamp = datetime.datetime.now(datetime.timezone.utc)
        self._get_snapshot(kwargs.get("snapshot_url", False))
        frame = self._frame_buffer.get_latest_frame(started_timestamp - datetime.timedelta(seconds=2))
        if not frame:
            raise CameraControlError(f"No image to analyze")
        analyzer = digie35image.ImageAnalysis(frame)
        analyzer.analyze()
        result = analyzer.get_result()
        logging.getLogger().debug(f"Analyze result: %s" % result)
        return result

    def analyze_focus(self, **kwargs):
        """Measure focus in a user-selected source-preview region."""
        if not "digie35image" in globals():
            raise CameraControlError("Image analyzer is disabled")
        started_timestamp = datetime.datetime.now(datetime.timezone.utc)
        self._get_snapshot(kwargs.get("snapshot_url", False))
        frame = self._frame_buffer.get_latest_frame(started_timestamp - datetime.timedelta(seconds=2))
        if not frame:
            raise CameraControlError("No image to analyze")
        analyzer = digie35image.ImageAnalysis(frame)
        try:
            result = analyzer.analyze_focus(kwargs.get("position"), kwargs.get("size", 96))
        except ValueError as error:
            raise CameraControlError(str(error)) from error
        # The browser uses this to discard a response for a point that has
        # since moved or been cleared.
        if "request" in kwargs:
            result["request"] = kwargs["request"]
        logging.getLogger().debug("Focus analysis result: %s", result)
        return result



WS_PROTOCOL_VERSION = "0.2"

VERSION_INFO = {
    "program": "camera_control",
    "version": __version__,
    "ws_protocol": WS_PROTOCOL_VERSION,
    "libphoto2": gp.gp_library_version(gp.GP_VERSION_SHORT),
    "libphoto2_port": gp.gp_port_library_version(gp.GP_VERSION_SHORT),
    "python-libphoto2": gp.__version__,
}

def get_lan_ip():
    """Use the same address for the browser QR code and preview placeholder."""
    try:
        ifaces = netifaces.interfaces()
        for iface in ("eth0", "wlan0"):
            if iface in ifaces:
                addresses = netifaces.ifaddresses(iface).get(netifaces.AF_INET, [])
                if addresses:
                    return addresses[0]["addr"]
    except (OSError, ValueError):
        pass
    return None


def check_motorized_command(**kwargs):
    digitizer.check_capability("motorized")
    if issubclass(type(digitizer.get_adapter()), digie35core.StepperMotorAdapter):
        if digitizer.get_capability("flattening"):
            digitizer.get_adapter().props.set("FP_AUTO", kwargs.get("flattening", False))

def safe_call(func, **kwargs):
    # pass as many params as func have to avoid "got an unexpected keyword argument" error
    sig = inspect.signature(func)
    accepted_params = {
        name for name, param in sig.parameters.items() if param.kind in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY)
    }
    logging.getLogger().debug("safe_call(%s), accepted: %s" % (kwargs, accepted_params))
    filtered_args = {key: value for key, value in kwargs.items() if key in accepted_params}
    logging.getLogger().debug("filtered: %s" % (filtered_args))
    return func(**filtered_args)

global ws_control_clients
ws_control_clients = set()
camera_selection = {"profile_id": "", "mapping_id": "", "mode": "mf", "auto_mapping": True}

async def ws_control_handler(websocket, path):
    global VERSION_INFO
    global camera
    # print("ws_control_handler")
    ws_control_clients.add(websocket)
    try:
        PARAM_DELIMITER = ":"
        log = logging.getLogger()
        log.debug("path: %s", path)
        while True:
            try:
                data = await websocket.recv()
                log.debug(f"ws: {data}")

                l = data.split(PARAM_DELIMITER, 1)
                cmd = l[0]
                if (len(l) > 1):
                    params = json.loads(l[1])
                else:
                    params = {}
                cmd = cmd.upper()
                if "client_context" in params:
                    client_context = params["client_context"]
                    if not cmd in ["CAPTURE", "MOVE_BY", ]:
                        del params["client_context"]
                else:
                    client_context = None
                reply = ""
                reply_status = False
                try:
                    if white_balance.session and cmd in ("STOP", "BYE"):
                        session = white_balance.session
                        white_balance.end(session["owner"], session["token"])
                    if white_balance.session and not (
                        cmd.startswith(("WB_", "LIST_", "GET"))
                        or cmd in ("HELLO", "VERBOSE", "ANALYZE", "ANALYZE_FOCUS", "LED_PRESET_LIST", "COLOR_PROFILE_LIST", "COLOR_PROFILE_GET")
                    ):
                        raise ValueError("White balance is running; cancel it before changing hardware")
                    if backlight_calibration.session and cmd in ("STOP", "BYE"):
                        session = backlight_calibration.session
                        backlight_calibration.end(session["owner"], session["token"])
                    if backlight_calibration.session and not (
                        cmd.startswith(("COLOR_PROFILE_", "CALIBRATION_", "LIST_", "GET"))
                        or cmd in ("HELLO", "VERBOSE", "ANALYZE", "ANALYZE_FOCUS", "LED_PRESET_LIST")
                    ):
                        raise ValueError("Backlight calibration is running; cancel it before changing hardware")
                    match cmd:
                        case "WB_BEGIN":
                            if camera._capture_in_progress:
                                raise ValueError("Wait for capture to finish before white balance")
                            if not params.get("camera_id") or params["camera_id"] != camera._camera_id:
                                raise ValueError("Select the connected camera before white balance")
                            reply = white_balance.begin(websocket, params.get("profile_id"), params["camera_id"], params.get("enable_gains"))
                        case "WB_STEP":
                            reply = white_balance.step(websocket, params.get("token"), params.get("rgb"))
                        case "WB_END":
                            session = white_balance.session
                            if session and session["owner"] is websocket:
                                if params.get("token") and params["token"] != session["token"]:
                                    raise ValueError("White balance session expired")
                                reply = white_balance.end(websocket, session["token"], params.get("commit") is True, params.get("keep_partial") is True)
                            else:
                                completed = white_balance.completed.get(websocket)
                                if completed and completed["token"] == params.get("token"):
                                    if params.get("commit") and completed["result"]["restored"]:
                                        raise ValueError("White balance was cancelled or expired; original gains were restored")
                                    reply = completed["result"]
                                elif params.get("commit"):
                                    raise ValueError("White balance session expired")
                                else:
                                    reply = {"restored": True}
                        case "LED_PRESET_LIST":
                            reply = led_presets.listing()
                        case "LED_PRESET_SAVE":
                            reply = led_presets.save(params.get("name"), params.get("settings"), params.get("id"), params.get("light"))
                        case "LED_PRESET_DELETE":
                            reply = led_presets.delete(params.get("id"))
                        case "COLOR_PROFILE_LIST":
                            reply = color_profiles.list()
                        case "COLOR_PROFILE_CHECK":
                            reply = color_profiles.check_name(params.get("name"))
                        case "COLOR_PROFILE_GET":
                            reply = color_profiles.get(params.get("id"))
                        case "COLOR_PROFILE_SAVE":
                            reply = backlight_calibration.save_profile(websocket, params.get("token"), params.get("profile"))
                        case "COLOR_PROFILE_DELETE":
                            reply = color_profiles.delete(params.get("id"))
                        case "CALIBRATION_BEGIN":
                            if camera._capture_in_progress:
                                raise ValueError("Wait for capture to finish before calibration")
                            reply = backlight_calibration.begin(
                                websocket, params.get("name"), params.get("method") == "whole_lightbox",
                                camera_profiles.get(params["camera_profile_id"]) if params.get("camera_profile_id") else None,
                                params.get("camera_id"))
                        case "CALIBRATION_INFO":
                            reply = backlight_calibration.info()
                        case "CALIBRATION_STEP":
                            reply = backlight_calibration.step(websocket, params.get("token"), params.get("channel"), params.get("factor", 1), params.get("exposure"), params.get("phase", "mixture"), params.get("level"))
                        case "CALIBRATION_END":
                            session = backlight_calibration.session
                            if session and session["owner"] is websocket:
                                reply = backlight_calibration.end(websocket, session["token"])
                            else:
                                reply = {"restored": True}
                        case "":
                            pass
                        case "LIST_VOLUMES":
                            reply = camera.list_volumes()
                        case "SET_VOLUME":
                            reply = safe_call(camera.set_volume, **params)
                        case "LIST_PROJECTS":
                            reply = camera.list_projects()
                        case "CREATE_PROJECT":
                            reply = safe_call(camera.create_project, **params)
                        case "UPDATE_PROJECT":
                            reply = safe_call(camera.update_project, **params)
                        case "DELETE_PROJECT":
                            reply = safe_call(camera.delete_project, **params)
                        case "GET_PROJECT":
                            reply = safe_call(camera.get_project, **params)

                        case "CREATE_FILM":
                            reply = safe_call(camera.create_film, **params)
                        case "UPDATE_FILM":
                            reply = safe_call(camera.update_film, **params)
                        case "DELETE_FILM":
                            reply = safe_call(camera.delete_film, **params)
                        case "GET_FILM":
                            reply = safe_call(camera.get_film, **params)
                        case "DELETE_CAPTURES":
                            reply = safe_call(camera.delete_captures, **params)
                        case "MOVE_CAPTURES":
                            reply = safe_call(camera.move_captures, **params)

                        case "FILE_TEMPLATE_GET":
                            reply = file_templates.get(params.get("id"))
                        case "FILE_TEMPLATE_LIST":
                            reply = file_templates.list()
                        case "FILE_TEMPLATE_SAVE":
                            reply = file_templates.save(params.get("text"), params.get("id"))
                        case "FILE_TEMPLATE_DELETE":
                            reply = file_templates.delete(params.get("id"))
                        case "GET_TEMPLATE":
                            reply = safe_call(camera.get_file_template_options, **params)
                        case "VALIDATE_TEMPLATE":
                            reply = safe_call(camera.validate_file_template, **params)

                        case "CAPTURE":
                            if digitizer.get_capability("motorized"):
                                check_motorized_command(**params)
                            digitizer.prolongBacklight()
                            profile_id = params.get("camera_profile_id")
                            profile_mode = params.get("camera_profile_mode", params.get("camera_mode", "mf"))
                            if profile_mode not in ("mf", "af", "focus"):
                                raise CameraControlError("Invalid capture profile mode")
                            profile_check = None
                            if profile_id:
                                profile_check = camera.check_camera_profile(
                                    camera_profiles.get(profile_id), params.get("camera_id"), profile_mode)
                            if profile_check and profile_check["blocking"]:
                                reply = {"blocked": True, "camera_profile_check": profile_check}
                            else:
                                # A mapping may opt into a pre-capture sequence.  Its
                                # existing Available in setting controls which Digie35
                                # modes run it; mappings themselves remain optional.
                                mapping_id = params.get("camera_mapping_id")
                                mapping = camera_mappings.get(mapping_id) if mapping_id else None
                                before_capture = (mapping or {}).get("actions", {}).get("before_capture")
                                mapping_mode = "mf" if profile_mode == "focus" else profile_mode
                                if (not params.get("wire_trigger") and before_capture
                                        and any("comment" not in step for step in before_capture.get("steps", []))
                                        and (not before_capture.get("modes")
                                             or mapping_mode in before_capture["modes"])):
                                    camera.run_camera_action(
                                        params.get("camera_id"), mapping, "before_capture", mode=profile_mode)
                                reply = camera.capture(websocket, **params)
                                if profile_id:
                                    reply["camera_profile_check"] = profile_check
                                status = digitizer.get_state()
                                if "film_position" in list(status):
                                    reply["film_position"] = round(status["film_position"], 3)
                        case "LIST_CAMERAS":
                            reply = camera.list_cameras()
                        case "SET_CAMERA":
                            params.pop("mapping_id", None)  # Server owns selection, not browser storage.
                            mapping_id = camera_selection["mapping_id"]
                            if camera_selection["auto_mapping"]:
                                model = (params.get("camera_id") or "").partition("|")[2]
                                mapping_id = camera_mappings.select_for_model(model) if model else ""
                            mapping = camera_mappings.get(mapping_id) if mapping_id else None
                            reply = safe_call(camera.set_camera, mapping=mapping, **params)
                            camera_selection["mapping_id"] = mapping_id
                            camera_mappings.save_selection(camera_selection)
                            for client in ws_control_clients.copy():
                                await send(client, {"cmd": "CAMERA_SELECTION", "payload": dict(camera_selection)})
                        case "GET_CAMERA_CONFIG":
                            reply = camera.get_camera_config()
                        case "REFRESH_CAMERA_CONFIG":
                            reply = camera.refresh_camera_config(params.get("camera_id"))
                        case "READ_METERING":
                            reply = camera.read_metering(params.get("camera_id"))
                        case "GET_CAMERA_SELECTION":
                            reply = dict(camera_selection)
                        case "SET_AUTO_CAMERA_MAPPING":
                            enabled = params.get("enabled")
                            if not isinstance(enabled, bool):
                                raise ValueError("Automatic selection must be a boolean")
                            camera_selection["auto_mapping"] = enabled
                            if enabled:
                                model = (camera._camera_id or "").partition("|")[2]
                                camera_selection["mapping_id"] = camera_mappings.select_for_model(model) if model else ""
                            camera_mappings.save_selection(camera_selection)
                            reply = dict(camera_selection)
                            for client in ws_control_clients.copy():
                                await send(client, {"cmd": "CAMERA_SELECTION", "payload": reply})
                        case "SET_CAMERA_SELECTION":
                            selected_profile = params.get("profile_id", "")
                            selected_mapping = params.get("mapping_id", "")
                            mode = params.get("mode", "mf")
                            if mode not in ("mf", "af", "focus"):
                                raise ValueError("Invalid camera mode")
                            if selected_profile:
                                camera_profiles.get(selected_profile)
                            if selected_mapping:
                                camera_mappings.get(selected_mapping)
                            camera_selection.update(profile_id=selected_profile, mapping_id=selected_mapping, mode=mode)
                            camera_mappings.save_selection(camera_selection)
                            reply = dict(camera_selection)
                            for client in ws_control_clients.copy():
                                if client is not websocket:
                                    await send(client, {"cmd": "CAMERA_SELECTION", "payload": reply})
                        case "LIST_CAMERA_PROFILES":
                            reply = camera_profiles.list()
                            reply["default_profile"] = camera._match_default_camera_profile(use_camera=False)
                        case "SAVE_CAMERA_PROFILE":
                            reply = camera_profiles.save(params.get("profile"))
                        case "DELETE_CAMERA_PROFILE":
                            reply = camera_profiles.delete(params.get("id"))
                        case "LIST_CAMERA_MAPPINGS":
                            reply = camera_mappings.list()
                        case "SAVE_CAMERA_MAPPING":
                            reply = camera_mappings.save(params.get("mapping"))
                        case "DELETE_CAMERA_MAPPING":
                            reply = camera_mappings.delete(params.get("id"))
                        case "CHECK_CAMERA_PROFILE":
                            profile = params.get("profile")
                            if profile is None:
                                profile = camera_profiles.get(params.get("id"))
                            reply = camera.check_camera_profile(
                                profile,
                                params.get("camera_id"), params.get("mode", "shooting"))
                        case "APPLY_CAMERA_PROFILE":
                            profile = params.get("profile")
                            if profile is None:
                                profile = camera_profiles.get(params.get("id"))
                            mode = params.get("mode")
                            mapping_id = camera_selection["mapping_id"]
                            mapping = camera_mappings.get(mapping_id) if mapping_id else None
                            reply = camera.enter_camera_profile(
                                profile, params.get("camera_id"), mode, mapping=mapping)
                            if mode in ("mf", "af", "focus") and not reply.get("errors") and not reply.get("check", {}).get("errors") and not reply.get("check", {}).get("mismatches"):
                                camera_selection.update(profile_id=params.get("id", ""), mode=mode)
                                camera_mappings.save_selection(camera_selection)
                                for client in ws_control_clients.copy():
                                    await send(client, {"cmd": "CAMERA_SELECTION", "payload": dict(camera_selection)})
                        case "RUN_CAMERA_ACTION":
                            mapping = camera_mappings.get(params.get("mapping_id"))
                            reply = camera.run_camera_action(
                                params.get("camera_id"), mapping, params.get("action"), mode=params.get("mode"))

                        case "START_PREVIEW":
                            digitizer.prolongBacklight()
                            reply = safe_call(camera.start_preview, **params)
                        case "STOP_PREVIEW":
                            reply = safe_call(camera.stop_preview, **params)

                        case "SET_BACKLIGHT":
                            safe_call(digitizer.set_backlight, **params)
                            reply_status = True

                        case "LEVEL":
                            digitizer.prolongBacklight()
                            safe_call(digitizer.set_io_state, **params)
                            reply_status = True
                        case "WAIT":
                            time.sleep(float(params.sed))
                            reply_status = True
                        case "PULSE":
                            digitizer.prolongBacklight()
                            safe_call(digitizer.pulse_output, **params)
                            reply_status = True
                        case "SENSOR":
                            safe_call(digitizer.set_io_state, **params)
                            reply_status = True
                        case "MOVE":
                            check_motorized_command(**params)
                            digitizer.prolongBacklight()
                            safe_call(digitizer.get_adapter().set_motor, **params)
                            reply_status = True
                        case "STOP":
                            check_motorized_command(**params)
                            digitizer.get_adapter().set_motor(0)
                            reply_status = True
                        case "EJECT":
                            check_motorized_command(**params)
                            safe_call(digitizer.get_adapter().eject, **params)
                            reply_status = True
                        case "INSERT":
                            check_motorized_command(**params)
                            digitizer.prolongBacklight()
                            digitizer.get_adapter().lead_in(client_context=client_context)
                            reply_status = True
                        case "MOVE_BY":
                            check_motorized_command(**params)
                            digitizer.prolongBacklight()
                            safe_call(digitizer.get_adapter().move_by, **params)
                            reply_status = True
                        case "FLATTEN":
                            digitizer.check_capability("flattening")
                            safe_call(digitizer.get_adapter().flatten_plane, **params)
                            reply_status = True
                        case "GET":
                            reply_status = True
                        case "VERBOSE":
                            logger_helper.setLevel(int(params["level"]))
                            reply = {"verbosity": logger_helper.getLevel()}
                        case "ANALYZE":
                            reply = camera.analyze(**params)
                        case "ANALYZE_ARCHIVED_PREVIEW":
                            try:
                                reply = await asyncio.to_thread(camera.analyze_archived_preview, params.get("image_name"))
                            except Exception as error:
                                logging.getLogger().exception("Archived preview analysis failed")
                                reply = {"image_name": params.get("image_name"), "error": str(error)}
                            reply["request_id"] = params.get("request_id")
                        case "ANALYZE_FOCUS":
                            reply = camera.analyze_focus(**params)
                        case "HELLO" | "HOTPLUG":
                            digitizer.check_connected_adapter()
                            reply = VERSION_INFO.copy()
                            reply["mainboard_class"] = digitizer._mainboard.__class__.__name__
                            reply["machine_model"] = digitizer._mainboard.get_machine_model()
                            reply["xboard_class"] = digitizer.__class__.__name__
                            if digitizer_info != None and "serial_number" in digitizer_info:
                                reply["serial_number"] = digitizer_info["serial_number"]
                            reply["adapter_class"] = {}
                            for name in list(digitizer._adapters):
                                reply["adapter_class"][name] = digitizer.get_adapter(name).__class__.__name__
                            reply["capabilities"] = digitizer.get_capabilities()
                            reply["capabilities"]["vision"] = "digie35image" in globals();
                            if reply["capabilities"]["motorized"]:
                                reply["steps_per_mm"] = digitizer.get_adapter().get_steps_per_mm()
                            reply |= camera.list_volumes()
                            lan_ip = get_lan_ip()
                            if lan_ip:
                                reply["lan_ip"] = lan_ip
                            reply["verbosity"] = logger_helper.getLevel()
                            if cmd == "HELLO":
                                reply["preview_port"] = camera._preview_port
                                reply["client_count"] = len(ws_control_clients)
                                reply["camera_selection"] = dict(camera_selection)
                                reply["usbpreview"] = camera._camera_preview
                                selected = getattr(camera, "_selected_camera_state", None)
                                reply["selected_camera"] = selected if selected and selected["id"] == camera._camera_id else None
                                reply["preset_list"] = camera.list_presets()
                                reply["file_template_list"] = camera.list_file_templates()
                        case "BYE":
                            reply = ""
                            break
                        case _:
                            reply = f"Unknown command: {cmd}"

                    if reply_status and reply == "":
                        reply = digitizer.get_state(True)
                except Exception as e:
                    logging.getLogger().error(e, exc_info=True)
                    reply = {"error": str(e)} if cmd.startswith(("COLOR_PROFILE_", "CALIBRATION_", "LED_PRESET_", "WB_", "FILE_TEMPLATE_")) else repr(e)

                if isinstance(reply, (dict, list, set)):
                    if client_context != None:
                        # pass back a "cookie"
                        reply["client_context"] = client_context
                    try:
                        if "digie35image" in globals():
                            reply = json.dumps({"cmd": cmd, "payload": reply}, cls=digie35image.NumpyEncoder)
                        else:
                            reply = json.dumps({"cmd": cmd, "payload": reply})
                    except Exception as e:
                        logging.getLogger().error(e, exc_info=True)
                        reply = repr(e)

                if cmd in ["GET_CAMERA_CONFIG"] or (
                        cmd == "SET_CAMERA" and params.get("include_config", False)):
                    log.debug("ws.send: %s response (%d bytes)", cmd, len(reply))
                else:
                    log.debug("ws.send: %s" % reply)
                global ws_lock
                ws_lock.acquire()
                try:
                    await websocket.send(reply)
                finally:
                    ws_lock.release()

            except websockets.exceptions.ConnectionClosedError:
                log.error("Connection closed")
                break
            except websockets.exceptions.ConnectionClosedOK:
                break
    finally:
        try:
            white_balance.disconnect(websocket)
        except Exception:
            logging.getLogger().exception("Cannot restore backlight after white balance disconnect")
        try:
            backlight_calibration.disconnect(websocket)
        except Exception:
            logging.getLogger().exception("Cannot restore backlight after calibration disconnect")
        ws_control_clients.remove(websocket)
        if len(ws_control_clients) == 0:
            digitizer.set_backlight()  # switch off backlight


def run_send(websocket, message):
    asyncio.run(send(websocket, message))

async def send(websocket, message):
    try:
        global ws_lock
        ws_lock.acquire()
        try:
            await websocket.send(json.dumps(message))
        finally:
            ws_lock.release()
    except websockets.ConnectionClosed:
        pass


def broadcast(message):
    global last_adapter   # should be per ws_client but it is corner case
    logging.getLogger().debug("broadcast: %s", message)
    if not globals().get("digitizer"):   ## race when shutdown
        return
    send_flag = not ("last_adapter" in globals())
    try:
        last_adapter   # initialization pain
        last_adapter = message | last_adapter  # add missing fields
    except NameError:
        last_adapter = message
    if message["source"] == "sleep_button":
        if (on_sleep_button()):
            send_flag = True
            message["backlight"]["color"] = digitizer.get_current_backlight_color() if digitizer.get_current_backlight_color() != None else ""  # on_sleep switched off backlight
            if message["backlight"]["color"] == "":
                if "exposure" in message["backlight"]:
                    del message["backlight"]["exposure"]
                if "gain" in message["backlight"]:
                    del message["backlight"]["gain"]
    if message["source"] == "backlight":
        send_flag |= True
        message["action"] = "BACKLIGHT"
    if message["source"] == "motor":
        send_flag |= True
    if not "action" in message:
        message["action"] = ""
    if not "movement" in message:
        message["movement"] = 0

    message2 = {
        "movement": message["movement"],
        "action": message["action"],
        "backlight": message["backlight"],
    }
    if "frame_ready" in message:
        send_flag |= last_adapter["frame_ready"] != message["frame_ready"]
        message2["frame_ready"] = message["frame_ready"]

    if "client_context" in message:
        message2["client_context"] = message["client_context"]
    caps = digitizer.get_capabilities()
    if message["source"] == "hotplug":
        send_flag |= True
        message2["adapter_class"] = digitizer.get_adapter().__class__.__name__ if digitizer.get_adapter() != None else ""
        message2["capabilities"] = caps
        message2["capabilities"]["vision"] = "digie35image" in globals();
        if caps["motorized"]:
            message2["steps_per_mm"] = digitizer.get_adapter().get_steps_per_mm()

    elif caps["motorized"]:
        insert_detected = False
        if not send_flag:
            send_flag = last_adapter.get("movement") != message["movement"] or \
                last_adapter.get("action") != message["action"]
        if not send_flag and "frame_ready" in last_adapter:  # when changing adapters
            send_flag = last_adapter.get("frame_ready") != message["frame_ready"] or \
                last_adapter.get("film_detected") != message["film_detected"]
        # TODO: it may generate oscillating level, the signal should be stable for some time
        insert_detected = (message["movement"] == 0 and \
            # not message["film_detected"] and \
            not last_adapter["io"].get("sensor_f") and message["io"]["sensor_f"] and \
            message["insert_ready"])
            #not last_adapter["io"].get("sensor_r") and not message["io"]["sensor_r"] and \
            #not last_adapter["io"].get("sensor_m") and not message["io"]["sensor_m"])
        send_flag |= insert_detected
        eof_detected = message["movement"] != 0 and \
            last_adapter.get("film_controlled") != message["film_controlled"] and \
            not message["film_controlled"]
        send_flag != eof_detected
        message2 |= {
            "film_position": message["film_position"],
            "film_inserted": insert_detected,
            "eof": eof_detected,
            #"film_detected": message["film_detected"],
            #"motor_position": message["counters"]["motor"],  # for debugging
        }
    if message["source"] == "input":
        send_flag = True
        message2 |= {
            "input_event": message["event"],
        }

    last_adapter = message
    if not send_flag:
        return
    logging.getLogger().debug(f"broadcast2: {message2}")

    # eg. set_backlight triggers broadcast when is in running loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # 'RuntimeError: There is no current event loop...'
        loop = None
    msg_cmd = {"cmd": "ADAPTER", "payload": message2}

    for websocket in ws_control_clients.copy():
        if loop and loop.is_running():
                logging.getLogger().debug(f"starting broadcast thread for: {message2}")
                send_thread = Thread(target=run_send, kwargs={
                    "websocket": websocket,
                    "message": msg_cmd,
                    })   # to avoid running event loop error, async/await pain
                send_thread.name = "broadcast_notify"
                send_thread.start()
                send_thread.join()
        else:
            # asyncio.run(send(websocket, {"cmd": "ADAPTER", "payload": message2}))
            run_send(websocket, msg_cmd)

global ws_logger_clients
ws_logger_clients = set()

async def ws_logger_handler(websocket, path):
    ws_logger_clients.add(websocket)
    try:
        PARAM_DELIMITER = ":"
        while True:
            try:
                data = await websocket.recv()
                l = data.split(PARAM_DELIMITER, 1)
                cmd = l[0].upper()
                if cmd == "VERBOSE":
                    if len(l) > 1:
                        logger_helper.setLevel(int(l[1]))
            except websockets.exceptions.ConnectionClosedError:
                break
            except websockets.exceptions.ConnectionClosedOK:
                break
    finally:
        ws_logger_clients.remove(websocket)

SLEEP_INTERVAL = [0.2, 1.0, 3.0]
last_button_state = None
SHUTDOWN_HELPER = None
SHUTDOWN_OPTION = None

def on_sleep_button():
    global digitizer
    global camera
    global last_button_state
    global SHUTDOWN_OPTION
    global SHUTDOWN_HELPER
    result = False
    state = digitizer.get_io_state("sleep_button")
    logging.getLogger().debug("Sleep button: %d", state)
    ts = time.monotonic()
    if state:
        # button is pressed, wait to release
        pass
    else:
        if last_button_state != None:
            if last_button_state["state"]:
                interval = ts - last_button_state["time"]
                if not camera._capture_in_progress and interval >= SLEEP_INTERVAL[0] and interval < SLEEP_INTERVAL[2]:   # button pressed 1-3secs
                    logging.getLogger().debug("Switch off adapter")
                    if issubclass(type(digitizer.get_adapter()), digie35core.StepperMotorAdapter):
                        digitizer.get_adapter().set_motor(0)
                    digitizer.set_backlight()
                    if interval >= SLEEP_INTERVAL[1]:
                        if SHUTDOWN_OPTION == "ON":
                            logging.getLogger().debug("Going to shutdown")
                            subprocess.call(['shutdown', '-h', 'now'], shell=False)
                        elif SHUTDOWN_OPTION == "HELPER":
                            if subprocess.call(['pgrep', '-f', '-x', re.escape(SHUTDOWN_HELPER)]) != 0:
                                logging.getLogger().debug("Call shutdown helper")
                                subprocess.Popen([SHUTDOWN_HELPER])
                    result = True
    last_button_state = {
        "time": ts,
        "state": state,
    }
    return result

def on_terminate(signal_no, frame):
    logging.getLogger().debug(f"Terminate shutdown helper, signal: %d" % (signal_no))
    # force KeyboardInterrupt
    os.kill(os.getpid(), signal.SIGINT)

def _gphoto2_logger_cb(level, domain, msg, data):
    log_func, mapping = data
    if level in mapping:
        log_func(mapping[level], '(%s) %s', domain, msg)
    else:
        log_func(logging.ERROR, '%d (%s) %s', level, domain, msg)

class NullLoggerAdapter(logging.LoggerAdapter):
    """Do not log anything"""

    def __init__(self, logger):
        super().__init__(logger)
        self.setLevel(logging.CRITICAL)

    def isEnabledFor(self, level):
        return False

class WebsocketLoggerAdapter(logging.LoggerAdapter):
    """PING/PONG stuff to more verbose level"""

    def log(self, level, msg, *args, **kwargs):
        """
        change level of keepalives
        """
        if level == logging.DEBUG:
            if msg[0] == "%":
                level -= 1
            elif len(args) > 0 and isinstance(args[0], websockets.legacy.framing.Frame):
                if msg[0] == ">" and args[0].opcode == websockets.legacy.framing.frames.OP_PING or \
                   msg[0] == "<" and args[0].opcode == websockets.legacy.framing.frames.OP_PONG:
                   level -= 1
        super().log(level, msg, *args, **kwargs)

class LoggerHelper:

    # logging.NOTSET logs everything
    _level = logging.NOTSET
    verbose2level = (logging.CRITICAL, logging.ERROR, logging.WARNING, logging.INFO, logging.DEBUG, logging.DEBUG-1, logging.DEBUG-2, )

    def __init__(self):
        logging.addLevelName(logging.DEBUG-1, "DEBUG_1")
        logging.addLevelName(logging.DEBUG-2, "DEBUG_2")

    def setLevel(self, level):
        level = min(max(level, 0), len(self.verbose2level) - 1)
        result = self._level != level
        if result:
            logging.getLogger().setLevel(self.verbose2level[level])
            # Pillow codec internals belong to the deepest diagnostic verbosity.
            logging.getLogger("PIL").setLevel(
                logging.DEBUG if self.verbose2level[level] <= logging.DEBUG - 2 else logging.INFO)
            self._level = level
            logging.getLogger().debug("Verbosity: %s(%s)" % (self._level, logging.getLogger().getEffectiveLevel()))
        return result

    def getLevel(self):
        return self._level

class WebsocketLoggerHandler(logging.Handler):
    def __init__(self, loop):
        super().__init__()
        self.loop = loop
        self.message_queue = asyncio.Queue()
        asyncio.create_task(self.broadcast())

    def emit(self, record):
        try:
            msg = self.format(record)
            asyncio.run_coroutine_threadsafe(self.put_message(msg), self.loop)
        except Exception:
            self.handleError(record)

    async def put_message(self, msg):
        await self.message_queue.put(msg)

    async def broadcast(self):
        while True:
            message = await self.message_queue.get()
            if ws_logger_clients:
                for websocket in ws_logger_clients.copy():
                    try:
                        await websocket.send(message)
                    except:
                        pass

def print_object_references(name, obj):
    print("refcount(%s, %s)" % (name, sys.getrefcount(obj)))
    refs = gc.get_referrers(obj)
    for r in refs:
        print(type(r), repr(r)[:100])

class NpEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        return super(NpEncoder, self).default(obj)

def main():
    locale.setlocale(locale.LC_ALL, 'C')
    argParser = argparse.ArgumentParser(
        #prog=,
        description="Camera Control via gphoto2, v%s" % __version__,
        epilog="",
    )
    global SHUTDOWN_HELPER
    #argParser.add_argument("-c", "--config", dest="configFile", metavar="FILEPATH", type=argparse.FileType('r'), help="RPi+HAT configuration file in YAML")
    argParser.add_argument("-d", "--directory", dest="proj_dir", metavar="PATH", default="/media/pi/*", help=f"Project directory, via asterisk are supported dynamically mounted disks, env variables are supported, e.g.$HOME/.digie35/projects, default: %(default)s")
    argParser.add_argument("--storage-directory", dest="storage_dir", metavar="PATH", default=default_storage_directory(), help="Local server data and profiles; supports ~ and environment variables, default: %(default)s")
    argParser.add_argument("-P", "--preset_directory", dest="preset_dir", metavar="PATH", default=os.path.join(os.path.dirname(__file__), "preset"), help=f"XMP preset directory, e.g.$HOME/.digie35/preset, default: %(default)s")
    argParser.add_argument("-T", "--file_template_directory", dest="file_template_dir", metavar="PATH", default=os.path.join(os.path.dirname(__file__), "file_template"), help=f"File template directory, e.g.$HOME/.digie35/file_template, default: %(default)s")
    argParser.add_argument("-w", "--addr", dest="wsAddr", metavar="ADDR", default="0.0.0.0", help=f"Websocket listener bind address ('0.0.0.0' = all addresses), default: %(default)s")
    argParser.add_argument("-p", "--port", dest="wsControlPort", metavar="PORT", type=int, default=8400, help=f"Websocket control listener port, default: %(default)s")
    argParser.add_argument("-u", "--preview-port", dest="previewPort", metavar="PORT", type=int, default=8408, help=f"HTTP server port for life-stream and image preview, default: %(default)s")
    argParser.add_argument("--ustreamer-port", type=int, default=8409, metavar="PORT", help="Local uStreamer port for HDMI preview; 0 disables HDMI input (default: %(default)s)")
    argParser.add_argument("-f", "--pipe", dest="fifopath", metavar="FIFOPATH", default=None, help="FIFO where preview pictures are written, FIFO must exist (mkfifo FIFOPATH) and reader must be running")
    argParser.add_argument("-e", "--preview-delay", dest="preview_delay", metavar="msec", type=int, default=100, help=f"Delay in ms when capturing preview from camera, default: %(default)s")
    argParser.add_argument("-l", "--logfile", dest="logFile", metavar="FILEPATH", help="Logging file, default: stderr")
    argParser.add_argument("-b", "--board", choices=["HEAD", "GULP", "NIKI", "ALPHA"], type=str.upper, default="HEAD", help=f"Board name, default: %(default)s")
    argParser.add_argument("-s", "--shutdown", choices=["OFF", "ON", "HELPER"], type=str.upper, default="OFF", help=f"Shutdown when side button is pressed between {SLEEP_INTERVAL[1]}-{SLEEP_INTERVAL[2]} secs, ON..quietly via 'shutdown', HELPER..via pishutdown or lxde-pi-shutdown-helper, default: %(default)s")
    argParser.add_argument("--system-power-button", dest="system_power_button", action="store_true", help="Compatibility option: desktop power-button handling is now configured by digie35_install --system-power-button")
    argParser.add_argument("-m", "--mainboard", choices=["GPIOZERO", "RPIGPIO", "SIMULATOR",], type=str.upper, default="GPIOZERO", help=f"Mainboard library name, default: %(default)s")
    argParser.add_argument("-v", "--verbose", action="count", default=0, help="verbose output")
    argParser.add_argument("--logger-port", dest="wsLoggerPort", metavar="PORT", type=int, default=8401, help=f"Websocket logger listener port, when 0 then disable logger, default: %(default)s")
    argParser.add_argument("-g", "--gphoto2-logging", dest="gp_log", action="store_true", help="gphoto2 library logging")
    argParser.add_argument("-N", "--no-cv", dest="no_cv", action="store_true", help="Do not use opencv2 for image vision, i.e. start faster")
    argParser.add_argument("--version", action="version", version=f"%s" % VERSION_INFO)

    args = argParser.parse_args()
    if not 0 <= args.ustreamer_port <= 65535:
        argParser.error("--ustreamer-port must be between 0 and 65535")
    LOGGING_FORMAT = "%(asctime)s: %(name)s: %(threadName)s: %(levelname)s: %(message)s"
    if args.logFile:
        logging.basicConfig(filename=args.logFile, format=LOGGING_FORMAT)
    else:
        logging.basicConfig(format=LOGGING_FORMAT)
    logging.raiseExceptions = False  # do not raise exceptions when already handling exception, see logging.handleError
    if not args.verbose:  # when specified action="count" then default > 0 is useless
        args.verbose = 2
    global logger_helper
    logger_helper = LoggerHelper()
    logger_helper.setLevel(args.verbose-1)

    if args.gp_log:
        # gp.use_python_logging() does not log bellow logging.DEBUG levels
        full_mapping = {
            gp.GP_LOG_ERROR   : logging.ERROR,
            gp.GP_LOG_VERBOSE : logging.INFO,
            gp.GP_LOG_DEBUG   : logging.DEBUG - 1,
            gp.GP_LOG_DATA    : logging.DEBUG - 2,
        }
        gp_level = None
        log_func = logging.getLogger('gphoto2').log
        for level in (full_mapping):
            if full_mapping[level] >= logging.getLogger().getEffectiveLevel():
                gp_level = level
        if gp_level != None:
            log_callback_obj = gp.gp_log_add_func(gp_level, _gphoto2_logger_cb, (log_func, full_mapping))

    logging.getLogger().debug("Parsed args: %s", args)

    global local_storage
    try:
        local_storage = LocalStorage(args.storage_dir)
    except (OSError, ValueError) as error:
        argParser.error(f"Cannot initialize storage directory '{args.storage_dir}': {error}")
    logging.getLogger().info("Local storage: %s", local_storage.directory)
    global file_templates
    file_templates = FileTemplates(local_storage, args.file_template_dir)
    global color_profiles
    color_profiles = ColorProfiles(local_storage)

    if args.previewPort != 0:
        http_thread, frame_buffer, snapshot_list, httpd = mjpgserver.start_http_server(args.wsAddr, args.previewPort)
    else:
        frame_buffer = None
        snapshot_list = None

    global camera
    camera = CameraWrapper(frame_buffer, snapshot_list, **args.__dict__)
    global camera_profiles
    camera_profiles = CameraProfiles(local_storage)
    global camera_mappings
    camera_mappings = CameraMappings(local_storage)
    camera_selection.update(camera_mappings.load_selection())
    if camera_selection["profile_id"]:
        try:
            camera_profiles.get(camera_selection["profile_id"])
        except ValueError:
            camera_selection["profile_id"] = ""


    board = args.board.upper()
    extra_io_map = {}

    is_rpi5 = False
    if args.mainboard == "SIMULATOR":
        module2 = importlib.import_module("digie35.digie35simulator")
        mainboard = module2.SimulatorMainboard()
    elif args.mainboard == "GPIOZERO":
        module2 = importlib.import_module("digie35.digie35gpiozero")
        mainboard = module2.GpioZeroMainboard(board != "NIKI")
        is_rpi5 = mainboard.is_rpi5()
    else:
        module2 = importlib.import_module("digie35.digie35rpigpio")
        mainboard = module2.RpiGpioMainboard(board != "NIKI")
        is_rpi5 = mainboard.is_rpi5()


    module = importlib.import_module("digie35.digie35board")
    if board == "ALPHA":
        film_xboard_class = module.AlphaExtensionBoard
    elif board == "NIKI":
        film_xboard_class = module.NikiExtensionBoard
    else:   # GULP
        film_xboard_class = module.GulpExtensionBoard.get_xboard_class(mainboard)

    if not args.no_cv:
        logging.getLogger().debug("Importing image analyzer")
        globals()["digie35image"] = importlib.import_module("digie35.digie35image")
    else:
        logging.getLogger().info("Image analyzer disabled")

    if args.system_power_button:
        logging.getLogger().warning("Desktop power-button handling is configured by digie35_install --system-power-button; this server option no longer changes it")

    # systemd kill service via SIGTERM
    signal.signal(signal.SIGTERM, on_terminate)

    global SHUTDOWN_OPTION
    SHUTDOWN_HELPER = find_shutdown_helper()
    SHUTDOWN_OPTION = args.shutdown
    if args.shutdown == "HELPER" and not SHUTDOWN_HELPER:
        SHUTDOWN_OPTION = "OFF"
        logging.getLogger().error("Neither pishutdown nor lxde-pi-shutdown-helper found. Shutdown set to OFF")


    #if args.configFile:
    #    logging.getLogger().debug("Loading config file: %s", args.configFile)
    #    cfg = yaml.load(args.configFile, Loader=yaml.CLoader)
    #logging.getLogger().debug("Configuration: %s", cfg)

    global digitizer
    global digitizer_info
    logging.getLogger().debug("film_xboard_class: %s", film_xboard_class.__name__)
    digitizer = film_xboard_class(mainboard, broadcast)
    global backlight_calibration
    backlight_calibration = BacklightCalibration(digitizer, color_profiles, camera)
    global white_balance
    white_balance = WhiteBalance(digitizer, color_profiles)
    global led_presets
    led_presets = LedPresets(local_storage, backlight_calibration)
    try:
        if issubclass(film_xboard_class, digie35board.GulpExtensionBoard):
            digitizer_info = digitizer._xboard_memory.read_header()
            logging.getLogger().info(f"Device: %s v%s #%s" % (digitizer_info["human_name"], digitizer_info["version"], digitizer_info["serial_number"]))
        else:
            digitizer_info = None

        if frame_buffer is not None:
            camera._hdmi_preview = HdmiPreview(
                frame_buffer, args.ustreamer_port, version=__version__, ip_provider=get_lan_ip,
                machine_model=mainboard.get_machine_model() or mainboard.__class__.__name__,
                hardware_info=digitizer_info)
            camera._hdmi_preview.start()

        async def ws_run():
            if args.wsLoggerPort > 0:
                logging.getLogger().addHandler(WebsocketLoggerHandler(asyncio.get_running_loop()))
            control_ws = await websockets.serve(ws_control_handler, args.wsAddr, args.wsControlPort, logger=NullLoggerAdapter(logging.getLogger("websockets.server")))
            if args.wsLoggerPort > 0:
                logger_ws = await websockets.serve(ws_logger_handler, args.wsAddr, args.wsLoggerPort, logger=WebsocketLoggerAdapter(logging.getLogger("websockets.server")))
            await asyncio.Future()  # run forever

        try:
            asyncio.run(ws_run())
        except KeyboardInterrupt:
            logging.getLogger().debug("Keyboard interrupt, shutdown")
    finally:
        digitizer.reset()
        try:
            camera.stop_preview("dummy")
        except Exception as e:
            logging.getLogger().error(e, exc_info=True)

        if frame_buffer != None:
            frame_buffer.stop()
            if camera._hdmi_preview is not None:
                camera._hdmi_preview.stop()
            httpd.shutdown()
        # print_object_references("camera", camera)
        del camera
        digitizer.close()   # there are references so force destructor
        # print_object_references("digitizer", digitizer)
        del digitizer
        # print_object_references("mainboard", mainboard)
        del mainboard

if __name__ == "__main__":
   main()
