"""Project/film settings stored beside the scanned material."""
import math
import re
import os
from pathlib import Path
import tempfile
from threading import RLock

import yaml

_LOCK = RLock()


class SettingsLoader(yaml.SafeLoader):
    """Reject duplicate keys instead of silently losing an earlier value."""


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise ValueError("Settings keys must be strings")
        if key in result:
            raise ValueError("Duplicate settings key: " + key)
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


SettingsLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


class SettingsDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def _text(dumper, value):
    return dumper.represent_scalar('tag:yaml.org,2002:str', value,
                                   style='|' if '\n' in value else None)


SettingsDumper.add_representer(str, _text)


class GallerySettings:
    def __init__(self, directory, settings_name='.settings.yaml', description_name='.description.txt'):
        self.directory = Path(directory)
        self.path = self.directory / settings_name
        self.legacy = self.directory / description_name

    @staticmethod
    def validate(values):
        if not isinstance(values, dict):
            raise ValueError("Settings must be a mapping")
        def visit(value, parents):
            if isinstance(value, (dict, list)):
                if id(value) in parents:
                    raise ValueError("Recursive settings are not supported")
                parents = parents | {id(value)}
                if isinstance(value, dict):
                    if any(not isinstance(key, str) for key in value):
                        raise ValueError("Settings keys must be strings")
                    children = value.values()
                else:
                    children = value
                for child in children:
                    visit(child, parents)
            elif value is not None and type(value) not in (str, bool, int, float):
                raise ValueError("Settings values must be text, numbers, booleans, lists or mappings; quote dates")
            elif isinstance(value, float) and not math.isfinite(value):
                raise ValueError("Settings numbers must be finite")
        visit(values, set())
        if 'description' in values and not isinstance(values['description'], str):
            raise ValueError("Description must be text")

    def load(self):
        with _LOCK:
            try:
                with self.path.open(encoding='utf-8') as stream:
                    values = yaml.load(stream, Loader=SettingsLoader)
                self.validate(values)
            except FileNotFoundError:
                values = {}
            except (ValueError, yaml.YAMLError) as error:
                raise ValueError(f"Invalid settings in {self.path}: {error}") from error
            if 'description' not in values:
                try:
                    values['description'] = self.legacy.read_text(encoding='utf-8')
                except FileNotFoundError:
                    pass
            return values

    def update(self, values=None, description=None, unset=()):
        patch = {} if values is None else values
        self.validate(patch)
        if description is not None and not isinstance(description, str):
            raise ValueError("Description must be text")
        with _LOCK:
            merged = self.load()
            for key in unset:
                merged.pop(key, None)
            merged.update(patch)
            if description is not None:
                merged['description'] = description
            self.validate(merged)
            content = yaml.dump(merged, Dumper=SettingsDumper, allow_unicode=True, sort_keys=False)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                        dir=self.directory, prefix='.settings-', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            # Keep the old marker until its content is safely stored in YAML.
            self.legacy.unlink(missing_ok=True)
            return merged

    def delete_empty_directory(self):
        with _LOCK:
            allowed = {self.path.name, self.legacy.name}
            if any(item.name not in allowed or not item.is_file() for item in self.directory.iterdir()):
                raise ValueError(f"Directory is not empty: {self.directory}")
            self.path.unlink(missing_ok=True)
            self.legacy.unlink(missing_ok=True)
            self.directory.rmdir()


def validate_input_constraints(field, key):
    """Validate the common constraints used by metadata and workflow inputs."""
    if field.get('type') in ('number', 'counter'):
        for prop in ('min', 'max'):
            if prop in field and type(field[prop]) is not int:
                raise ValueError(f'{key}.{prop} must be an integer')
        if field.get('min', 1 if field['type']=='counter' else -math.inf) > field.get('max', math.inf):
            raise ValueError(f'{key}: min exceeds max')
    if 'max_length' in field and (type(field['max_length']) is not int or field['max_length'] < 0):
        raise ValueError(f'{key}.max_length must be a nonnegative integer')
    if 'regex' in field:
        if not isinstance(field['regex'],str): raise ValueError(f'{key}.regex must be text')
        try: re.compile(field['regex'])
        except re.error as error: raise ValueError(f'{key}.regex: {error}') from error
