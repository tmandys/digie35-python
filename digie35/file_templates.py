"""Built-in and user file naming templates, preserving the original YAML text."""
import logging
import os
from pathlib import Path
import re
import tempfile
import uuid

import yaml


class FileTemplates:
    EXTENSION = ".ftpl.yaml"
    TYPES = {"string", "number", "bool", "counter", "datetime", "enum"}

    def __init__(self, storage, builtin_directory):
        self.directory = storage.directory / "file_templates"
        self.builtin_directory = Path(os.path.expandvars(builtin_directory))

    @classmethod
    def validate(cls, text):
        if not isinstance(text, str) or len(text.encode("utf-8")) > 256 * 1024:
            raise ValueError("Template must be YAML text up to 256 KB")
        try:
            template = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise ValueError(f"Invalid YAML: {error}") from error
        if not isinstance(template, dict):
            raise ValueError("Template must be a YAML mapping")
        if not isinstance(template.get("name"), str) or not template["name"].strip():
            raise ValueError("name: enter a template name")
        if not isinstance(template.get("parts"), dict):
            raise ValueError("parts: expected a mapping of fields")
        for key, part in template["parts"].items():
            if not isinstance(key, str) or not isinstance(part, dict):
                raise ValueError("parts: each field needs a text key and a mapping")
            if not isinstance(part.get("type"), str) or part["type"] not in cls.TYPES:
                raise ValueError(f"parts.{key}.type: use {', '.join(sorted(cls.TYPES))}")
        return template

    def _path(self, id):
        user = isinstance(id, str) and id.startswith("user:")
        name = id[5:] if user else id
        pattern = r"[a-f0-9]{32}" if user else r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
        if not isinstance(name, str) or not re.fullmatch(pattern, name):
            raise ValueError("Invalid file template ID")
        directory = self.directory if user else self.builtin_directory
        path = directory / (name + self.EXTENSION)
        if path.is_symlink():
            raise ValueError("Template must not be a symbolic link")
        return path

    def get(self, id):
        text = self._path(id).read_text(encoding="utf-8")
        template = self.validate(text)
        return {"id": id, "name": template["name"], "text": text,
                "source": "user" if id.startswith("user:") else "builtin"}

    def list(self):
        records = []
        for prefix, directory in (("", self.builtin_directory), ("user:", self.directory)):
            for path in directory.glob("*" + self.EXTENSION):
                try:
                    record = self.get(prefix + path.name[:-len(self.EXTENSION)])
                    record.pop("text")
                    records.append(record)
                except (OSError, ValueError) as error:
                    logging.warning("Ignoring invalid file template %s: %s", path, error)
        return {"templates": sorted(records, key=lambda item: (item["name"].casefold(), item["id"]))}

    def save(self, text, id=None):
        self.validate(text)
        if id is not None:
            if not isinstance(id, str) or not id.startswith("user:"):
                raise ValueError("Built-in templates are read-only; create a copy")
            self.get(id)
        else:
            id = "user:" + uuid.uuid4().hex
        path = self._path(id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                             dir=path.parent, prefix=".tmp-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {"id": id}

    def delete(self, id):
        if not isinstance(id, str) or not id.startswith("user:"):
            raise ValueError("Built-in templates cannot be deleted")
        self._path(id).unlink()
        return {"id": id}
