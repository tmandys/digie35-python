"""Snapshot capture metadata and render selected sidecars independently of UI effects."""
import copy
import os
from pathlib import Path
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from lxml import etree
from digie35.workflows import Workflows


def orientation(rotation=0, flipped=False):
    if rotation not in (0, 90, 180, 270):
        raise ValueError('Rotation must be 0, 90, 180 or 270')
    return ((2, 5, 4, 7) if flipped else (1, 6, 3, 8))[rotation // 90]


def metadata_context(profile, project_values, film_values, working, computed):
    result = {}
    parent = {}
    for scope, saved in [('project', project_values), ('film', film_values), ('frame', {})]:
        values = {}
        for key, field in profile['fields'].items():
            if scope not in field['scopes']:
                continue
            value = copy.deepcopy(field.get('default', False if field['type'] == 'checkbox' else [] if field['type'] == 'list' else ''))
            if field.get('inherit') and key in parent:
                value = copy.deepcopy(parent[key])
            if field.get('persist', True):
                if key in saved and saved[key] not in (None, '', []):
                    value = copy.deepcopy(saved[key])
            elif key in working:
                value = working[key]
                if field['type'] == 'checkbox':
                    value = value in (True, 1, '1', 'true')
                elif field['type'] in ('number', 'counter') and value != '':
                    value = int(value)
                elif field['type'] == 'list' and isinstance(value, str):
                    value = [item.strip() for item in value.split(',') if item.strip()]
            values[key] = value
        result[scope] = values
        parent = {**parent, **values}
    # Computed workflow fields are available separately; color controls film rendering.
    result['values'] = copy.deepcopy(computed)
    result['film']['color'] = computed.get('color', result['film'].get('color', 'color'))
    return result


class Sidecars:
    def __init__(self, templates, context):
        self.templates = templates
        self.context = copy.deepcopy(context)

    @classmethod
    def prepare(cls, settings, camera, project_id, film_id, working, scan):
        selected = settings.selection().get('sidecar_templates', [])
        if not selected:
            return cls([], {})
        selection, profile, workflow = settings.effective()
        _, resolved = camera._workflow_values(working, project_id, film_id)
        computed, _, _ = Workflows.rules(workflow, resolved)
        context = metadata_context(profile, camera._gallery_settings(project_id).load(),
                                   camera._gallery_settings(project_id, film_id).load(), working, computed)
        context['project']['id'] = project_id
        context['film']['id'] = film_id
        context['scan'] = copy.deepcopy(scan)
        templates = []
        for identifier in selected:
            user = identifier.startswith('user:')
            wanted = identifier[5:] if user else identifier
            directory = (settings.storage.directory if user else settings.builtin) / 'sidecar_templates'
            matches = []
            for path in sorted(directory.glob('*')):
                if path.name.startswith('.') or not path.is_file():
                    continue
                try:
                    definition = settings._read(path, True)
                except (ValueError, OSError):
                    continue
                if definition['id'] == wanted:
                    text = path.read_text(encoding='utf-8')
                    definition = settings.validate_definition(text, True)
                    xml = definition['extension'].lower() in ('xmp', 'xml')
                    template = SandboxedEnvironment(autoescape=xml, undefined=StrictUndefined).from_string(text)
                    matches.append((definition, template, xml))
            if len(matches) != 1:
                raise ValueError('Sidecar template unavailable or ambiguous: ' + identifier)
            templates.extend(matches)
        job = cls(templates, context)
        # Fail before releasing the shutter for invalid templates/metadata.
        job.render('capture.RAW')
        return job

    def paths(self, target):
        target = Path(target)
        paths = [target.with_suffix('.' + d['extension']) if d['replace_extension']
                 else Path(str(target) + '.' + d['extension']) for d, _, _ in self.templates]
        if len(set(paths)) != len(paths) or target in paths or Path(str(target) + '.lnk') in paths:
            raise ValueError('Sidecar output collides with an image, link or another sidecar')
        return paths

    def render(self, target):
        context = copy.deepcopy(self.context)
        context['capture'] = {'filename': Path(target).name}
        outputs = []
        for path, (definition, template, xml) in zip(self.paths(target), self.templates):
            text = template.render(**context).strip() + '\n'
            data = text.encode('utf-8')
            if xml:
                etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
            outputs.append((path, data))
        return outputs

    def write(self, target):
        outputs = self.render(target)
        written = []
        try:
            for path, data in outputs:
                # Exclusive creation also works on FAT/exFAT gallery volumes.
                with path.open('xb') as stream:
                    written.append(path)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
        except Exception:
            for path in written:
                path.unlink()
            raise
        return [str(path) for path in written]
