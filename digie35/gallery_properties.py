"""Metadata-profile driven project and film forms."""
from digie35.gallery_settings import GallerySettings
import re


class GalleryProperties:
    def __init__(self, profiles, camera):
        self.profiles = profiles
        self.camera = camera

    def context(self, scope, project_id, film_id=None):
        if scope not in ('project', 'film', 'frame'):
            raise ValueError('Invalid properties scope')
        self.camera._check_project_exists(project_id)
        if scope in ('film','frame'):
            if not film_id:
                raise ValueError('Select a film')
            self.camera._check_film_exists(project_id, film_id)
        selection, profile, workflow = self.profiles.effective_for_forms()
        profile_id = selection['metadata_profile']
        fields = {k:v for k,v in profile['fields'].items() if scope in v['scopes']}
        store = self.camera._gallery_settings(project_id, film_id if scope in ('film','frame') else '')
        parent = self.camera._gallery_settings(project_id).load() if scope == 'film' else {}
        return profile_id, profile, fields, store, parent

    @staticmethod
    def empty(value):
        return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, list) and not value)

    def get(self, scope, project_id, film_id=None):
        profile_id, profile, fields, store, parent = self.context(scope, project_id, film_id)
        inherited = {k:(f.get('default') if self.empty(parent.get(k)) else parent[k]) for k,f in fields.items()
                     if scope == 'film' and f.get('inherit')}
        return dict(field_errors=profile.get('_field_errors',[]), workflow_revision=profile.get('_workflow_revision'), workflow_id=self.profiles.selection()['workflow'], layout_items=profile['layout'].get(scope,{}).get('accordion',[]), storage_path=str(store.directory), profile_id=profile_id, profile_name=profile['name'], fields=fields, accordion=[item if isinstance(item,str) else item['field'] for item in profile['layout'].get(scope,{}).get('accordion',[]) if isinstance(item,str) or 'field' in item],
                    values={k:v for k,v in store.load().items() if not self.empty(v) and fields.get(k, {}).get('persist', True)}, inherited=inherited)

    @staticmethod
    def validate_value(field, value):
        kind = field['type']
        if kind in ('text', 'multiline', 'datetime'):
            valid = isinstance(value, str)
        elif kind in ('number', 'counter'):
            valid = type(value) is int and value >= field.get('min', 1 if kind == 'counter' else -float('inf')) and value <= field.get('max', float('inf'))
        elif kind == 'checkbox':
            valid = type(value) is bool
        elif kind == 'list':
            valid = isinstance(value, list) and all(isinstance(v, str) for v in value)
        else:
            choices = [c.get('value') if isinstance(c, dict) else c for c in field.get('choices', [])]
            valid = any(type(value) is type(c) and value == c for c in choices)
        if valid and isinstance(value,str) and value:
            if field.get('max_length',0) > 0 and len(value) > field['max_length']: valid=False
            if field.get('regex') and re.fullmatch(field['regex'],value) is None: valid=False
        if not valid:
            raise ValueError('Invalid value for ' + field['label'])

    def save(self, scope, project_id, profile_id, values, unset=None, film_id=None, storage_path=None):
        current, profile, fields, store, parent = self.context(scope, project_id, film_id)
        if storage_path is not None and storage_path != str(store.directory):
            raise ValueError('Gallery volume changed. Reopen properties before saving.')
        if scope == 'frame':
            raise ValueError('Frame fields are working values; saved frame metadata is not implemented')
        if profile_id != current:
            raise ValueError('Metadata profile changed. Close and reopen the properties dialog.')
        GallerySettings.validate(values)
        unset = [] if unset is None else unset
        if not isinstance(unset, list) or any(not isinstance(k, str) or k not in fields for k in unset):
            raise ValueError('Invalid reset fields')
        if any(not fields[k].get('persist', True) for k in set(values) | set(unset) if k in fields):
            raise ValueError('Working fields cannot be saved to gallery settings')
        if any(key in values for key in unset):
            raise ValueError('A property cannot be set and reset together')
        patch = {}
        removed = set(unset)
        for key, value in values.items():
            if key not in fields:
                raise ValueError('Unknown property: ' + key)
            if isinstance(value, list):
                value = [item for item in value if not self.empty(item)]
            self.validate_value(fields[key], value)
            if self.empty(value):
                removed.add(key)
            else:
                patch[key] = value
        # Clean old empty entries in this form without touching other metadata.
        removed.update(k for k,v in store.load().items() if k in fields and fields[k].get('persist', True) and k not in patch and self.empty(v))
        store.update(patch, unset=removed)
        return {'saved': True}

    def new_film_values(self, project_id, source_film_id=None):
        self.camera._check_project_exists(project_id)
        selection, profile, workflow = self.profiles.effective()
        fields = {k:f for k,f in profile['fields'].items() if 'film' in f['scopes'] and f.get('persist', True)}
        source = {}
        if source_film_id:
            self.camera._check_id(source_film_id, 'source_film_id')
            store = self.camera._gallery_settings(project_id, source_film_id)
            # Keep properties is optional; the remembered film may have been deleted.
            if store.directory.is_dir():
                source = store.load()
            else:
                source_film_id = None
        values = {}
        for key, field in fields.items():
            # Missing inherited values stay absent so the new film follows its project.
            value = source.get(key) if source_film_id else (None if field.get('inherit') else field.get('default'))
            if not self.empty(value):
                self.validate_value(field, value)
                values[key] = value
        return values
