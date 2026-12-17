"""Built-in and user-defined camera command mappings."""
import copy
import datetime
import json
import os
import re
import logging
import uuid

import yaml

from digie35.camera_profiles import CameraProfiles
from digie35.camera_actions import CAMERA_ACTION_LABELS, PROFILE_ENTRY_ACTIONS, validate_camera_action_steps


class CameraMappings(CameraProfiles):
    CATEGORY = "camera_mappings"

    @classmethod
    def _validate(cls, mapping):
        if not isinstance(mapping, dict) or mapping.get("schema_version") != 1:
            raise ValueError("Unsupported camera mapping format")
        cls._name(mapping.get("name"))
        pattern = mapping.get("model_regex", "")
        if not isinstance(pattern, str) or len(pattern) > 512:
            raise ValueError("Model regex must be text of at most 512 characters")
        try:
            re.compile(pattern)
        except re.error as error:
            raise ValueError("Invalid model regex: %s" % error) from error

        if not isinstance(mapping.get("actions", {}), dict):
            raise ValueError("Camera mapping actions must be an object")
        for action, definition in mapping.get("actions", {}).items():
            if not isinstance(definition, dict):
                raise ValueError("Camera action must be an object")
            if not isinstance(definition.get("steps", []), list):
                raise ValueError("Camera action steps must be a list")
        if len(json.dumps(mapping, ensure_ascii=False, allow_nan=False).encode("utf-8")) > cls._MAX_PROFILE_BYTES:
            raise ValueError("Camera mapping is too large")

    @staticmethod
    def _builtins():
        path = os.path.join(os.path.dirname(__file__), "camera_profiles", "action-mappings.yaml")
        with open(path, encoding="utf-8") as source:
            return yaml.safe_load(source)["mappings"]

    def list(self):
        result = super().list()
        result["builtins"] = copy.deepcopy(self._builtins())
        result["mappings"] = result.pop("profiles")
        result["action_labels"] = dict(CAMERA_ACTION_LABELS)
        result["profile_entry_actions"] = dict(PROFILE_ENTRY_ACTIONS)
        return result

    def select_for_model(self, model):
        """User matches precede built-ins; longest matched span wins per group."""
        catalog = self.list()
        for group in (catalog["mappings"], catalog["builtins"]):
            matches = []
            for mapping in group:
                pattern = mapping.get("model_regex", "")
                if not pattern:
                    continue
                match = re.search(pattern, model)
                if match is not None:
                    matches.append((match.end() - match.start(), mapping["id"]))
            if matches:
                matches.sort(key=lambda entry: (-entry[0], entry[1]))
                if len(matches) > 1 and matches[0][0] == matches[1][0]:
                    logging.warning("Ambiguous camera mapping for %s; selected %s", model, matches[0][1])
                return matches[0][1]
        return ""

    def load_selection(self):
        state = {"profile_id": "", "mapping_id": "", "mode": "mf", "auto_mapping": True}
        try:
            stored = self.storage.load("settings", "camera_selection")
        except FileNotFoundError:
            return state
        if isinstance(stored, dict):
            for key in ("profile_id", "mapping_id"):
                if isinstance(stored.get(key), str):
                    state[key] = stored[key]
            if stored.get("mode") in ("mf", "af", "focus"):
                state["mode"] = stored["mode"]
            if isinstance(stored.get("auto_mapping"), bool):
                state["auto_mapping"] = stored["auto_mapping"]
        if state["mapping_id"]:
            try:
                self.get(state["mapping_id"])
            except ValueError:
                state["mapping_id"] = ""
        return state

    def save_selection(self, state):
        self.storage.save("settings", "camera_selection", dict(state))

    def get(self, identifier):
        """Return a built-in or user mapping selected by the browser."""
        for mapping in self._builtins():
            if mapping.get("id") == identifier:
                self._validate(mapping)
                self._validate_actions(mapping)
                return copy.deepcopy(mapping)
        mapping = super().get(identifier)
        self._validate_actions(mapping)
        return mapping

    @staticmethod
    def _validate_actions(mapping):
        # Keep structurally readable files in the editor even if somebody
        # removed/duplicated a mandatory step by editing JSON manually.
        for action, definition in mapping.get("actions", {}).items():
            validate_camera_action_steps(action, definition.get("steps", []))
            if "modes" in definition:
                modes = definition["modes"]
                if (not isinstance(modes, list) or not modes
                        or any(mode not in ("mf", "af") for mode in modes)
                        or len(set(modes)) != len(modes)):
                    raise ValueError("Action modes must be a nonempty list of mf and/or af")
                if action in PROFILE_ENTRY_ACTIONS.values() or action == "after_open":
                    raise ValueError("Mode restrictions are only supported for control actions")

    def save(self, mapping):
        self._validate(mapping)
        self._validate_actions(mapping)
        result = super().save(mapping)
        result["saved_mapping"] = result.pop("saved_profile")
        return result

    def delete(self, identifier):
        return super().delete(identifier)
