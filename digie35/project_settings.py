"""Server-wide archive workflow selection and available YAML/Jinja definitions."""
import copy
import hashlib
import json
import re
from pathlib import Path
import yaml
from digie35.gallery_settings import SettingsLoader, validate_input_constraints
from digie35.file_templates import FileTemplates
from digie35.workflows import Workflows


class ProjectSettings:
    def __init__(self, storage, builtin_directory=None):
        self._definition_cache = {}
        self.storage = storage
        self.builtin = Path(builtin_directory or Path(__file__).parent)
        self.profiles = MetadataProfiles(storage, self)
        self.workflows = Workflows(storage, self.builtin / "workflows")

    def _read(self, path, sidecar=False):
        if path.is_symlink() or path.stat().st_size > 256 * 1024:
            raise ValueError("Definition must be a regular file up to 256 KB")
        base = self.builtin/'metadata_profiles/default.yaml'
        stamp = (path.stat().st_mtime_ns, path.stat().st_size, base.stat().st_mtime_ns)
        key = (str(path), sidecar)
        cached = self._definition_cache.get(key)
        if cached and cached[0] == stamp:
            return copy.deepcopy(cached[1])
        data = self.validate_definition(path.read_text(encoding='utf-8'), sidecar)
        self._definition_cache[key] = (stamp, data)
        return copy.deepcopy(data)

    def validate_definition(self, text, sidecar=False):
        if not isinstance(text, str) or len(text.encode('utf-8')) > 256 * 1024:
            raise ValueError("Definition must be YAML text up to 256 KB")
        if sidecar:
            match = re.match(r"\s*\{#(.*?)#\}", text, re.S)
            if not match:
                raise ValueError("Sidecar needs an initial YAML comment")
            text = match.group(1)
        data = yaml.load(text, Loader=SettingsLoader)
        if not isinstance(data, dict) or data.get('schema_version') != 1:
            raise ValueError("Unsupported definition version")
        if not isinstance(data.get('name'), str) or not data['name'].strip():
            raise ValueError("Definition needs a name")
        if not isinstance(data.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', data['id']):
            raise ValueError("Invalid definition ID")
        if sidecar:
            if not isinstance(data.get('extension'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*',data['extension']):
                raise ValueError("Invalid sidecar extension")
            if type(data.get('replace_extension')) is not bool:
                raise ValueError("replace_extension must be boolean")
        else:
            fields=data.get('fields')
            if not isinstance(fields,dict):
                raise ValueError("fields must be a mapping")
            base_path=self.builtin/'metadata_profiles/default.yaml'
            base=yaml.load(base_path.read_text(encoding='utf-8'),Loader=SettingsLoader)['fields']
            merged=copy.deepcopy(base)
            for key, field in fields.items():
                if not isinstance(field,dict):
                    raise ValueError("Invalid field: "+key)
                if key in base:
                    for prop,value in field.items():
                        if prop not in ('default','label','help','inline','hidden','persist') and value != base[key].get(prop):
                            raise ValueError("Protected property: "+key+'.'+prop)
                    merged[key].update({k:v for k,v in field.items() if k in ('default','label','help','inline','hidden','persist')})
                else:
                    merged[key]=field
            for key,field in merged.items():
                validate_input_constraints(field,key)
                if field.get('type') not in ('text','multiline','choice','list','checkbox','number','counter','datetime'):
                    raise ValueError("Unsupported field type: "+key)
                for flag in ('inline', 'hidden', 'persist'):
                    if flag in field and type(field[flag]) is not bool:
                        raise ValueError(flag + ' must be boolean: ' + key)
                scopes=field.get('scopes')
                if not isinstance(scopes,list) or not scopes or any(s not in ('project','film','frame') for s in scopes):
                    raise ValueError("Invalid field scopes: "+key)
                if not isinstance(field.get('label'),str):
                    raise ValueError("Field needs a label: "+key)
            layout = data.get('layout', {})
            if not isinstance(layout, dict) or any(scope not in ('project', 'film', 'frame') for scope in layout):
                raise ValueError('layout must map project, film or frame scopes')
            layout = copy.deepcopy(layout)
            for scope in ('project', 'film', 'frame'):
                section = layout.setdefault(scope, {})
                if not isinstance(section, dict) or any(k != 'accordion' for k in section):
                    raise ValueError('Layout scope must contain an accordion list: ' + scope)
                # Compatibility with profiles created before layout was introduced.
                ids = section.setdefault('accordion', [k for k,f in merged.items() if f.get('inline') and scope in f['scopes']])
                if not isinstance(ids, list) or any(not isinstance(k, str) or k not in merged or scope not in merged[k]['scopes'] for k in ids):
                    raise ValueError('Invalid accordion field or scope: ' + scope)
                if len(ids) != len(set(ids)):
                    raise ValueError('Duplicate accordion field: ' + scope)
            data['layout'] = layout
            data['fields']=merged
        return data

    def catalog(self):
        result={'metadata_profiles':[], 'sidecar_templates':[], 'errors':[]}
        for category,pattern,sidecar in [('metadata_profiles','*.yaml',False),('sidecar_templates','*.xmp',True)]:
            for source, directory in [('builtin',self.builtin/category),('user',self.storage.directory/category)]:
                paths=directory.glob('*') if sidecar else directory.glob(pattern)
                seen=set()
                for path in sorted(paths):
                    if path.name.startswith('.') or not path.is_file():
                        continue
                    try:
                        data=self._read(path,sidecar)
                        identifier=('user:' if source=='user' else '')+(data['id'] if sidecar else path.stem)
                        if identifier in seen:
                            raise ValueError("Duplicate definition ID: "+identifier)
                        seen.add(identifier)
                        record={'id':identifier,'name':data['name'],'source':source,
                                'description':data.get('description','')}
                        if sidecar:
                            record.update(extension=data['extension'],replace_extension=data['replace_extension'])
                        result[category].append(record)
                    except (OSError,ValueError,yaml.YAMLError,KeyError,TypeError) as error:
                        result['errors'].append(f"{category}/{path.name}: {error}")
        result['workflows'] = self.workflows.list()['templates']
        return result

    def selection(self):
        try:
            selection=self.storage.load('settings','project_settings')
        except FileNotFoundError:
            selection={'metadata_profile':'default','sidecar_templates':[]}
        selection.setdefault('workflow', 'default')
        return selection

    def get(self):
        return dict(self.catalog(), selection=self.selection())

    def save(self, metadata_profile, sidecar_templates, workflow=None):
        catalog=self.catalog()
        if not isinstance(metadata_profile,str) or metadata_profile not in {r['id'] for r in catalog['metadata_profiles']}:
            raise ValueError("Select an available metadata profile")
        if not isinstance(sidecar_templates,list) or any(not isinstance(i,str) for i in sidecar_templates):
            raise ValueError("Sidecar templates must be a list of IDs")
        records={r['id']:r for r in catalog['sidecar_templates']}
        targets=set()
        for identifier in sidecar_templates:
            if identifier not in records:
                raise ValueError("Sidecar template unavailable: "+identifier)
            item=records[identifier]
            target=(item['replace_extension'],item['extension'].lower())
            if target in targets:
                raise ValueError("Sidecar templates have conflicting output filenames")
            targets.add(target)
        workflow = self.selection()['workflow'] if workflow is None else workflow
        self.workflows.definition(workflow)
        selection={'metadata_profile':metadata_profile,'sidecar_templates':sidecar_templates,'workflow':workflow}
        self.storage.save('settings','project_settings',selection)
        return dict(catalog,selection=selection)

    def effective(self):
        selection=self.selection()
        workflow=self.workflows.definition(selection['workflow'])
        profile=self._read(self.profiles._path(selection['metadata_profile']))
        extension=workflow.get('metadata_profile', {})
        reference=None
        if extension.get('ref'):
            reference=self.profiles._path(extension['ref'])
        cache_key=(json.dumps(profile,sort_keys=True),json.dumps(workflow,sort_keys=True),
                   (str(reference),reference.stat().st_mtime_ns,reference.stat().st_size) if reference else None)
        cached=getattr(self,'_effective_cache',None)
        if cached and cached[0]==cache_key:
            return selection,copy.deepcopy(cached[1]),workflow
        additions=[]
        if extension.get('ref'):
            path=self.profiles._path(extension['ref'])
            self._read(path)  # Validate the referenced definition first.
            additions.append(yaml.load(path.read_text(encoding='utf-8'),Loader=SettingsLoader)['fields'])
        additions.append(extension.get('fields', {}))
        for fields in additions:
            for key, field in fields.items():
                current=profile['fields'].get(key, {})
                for prop in ('type','scopes'):
                    if prop in current and prop in field and current[prop] != field[prop]:
                        raise ValueError('Conflicting metadata property: '+key+'.'+prop)
                profile['fields'][key]={**current, **field}
        profile=self.validate_definition(yaml.safe_dump(profile,allow_unicode=True))
        profile['layout']=workflow.get('layout',{})
        profile['_workflow_revision']=hashlib.sha256(json.dumps(workflow,sort_keys=True).encode()).hexdigest()
        self._effective_cache=(cache_key,copy.deepcopy(profile))
        return selection, profile, workflow

    def effective_for_forms(self):
        """Keep valid fields usable; capture and definition saves remain strict."""
        try:
            return self.effective()
        except (ValueError, TypeError, KeyError) as original:
            selection=self.selection()
            workflow_path=self.workflows._path(selection['workflow'])
            workflow=yaml.load(workflow_path.read_text(encoding='utf-8'),Loader=SettingsLoader)
            if not isinstance(workflow,dict): raise original
            extension=workflow.get('metadata_profile', {})
            if isinstance(extension,str): extension={'ref':extension}
            if not isinstance(extension,dict): raise original
            clean=copy.deepcopy(workflow);clean['metadata_profile']={}
            clean=self.workflows.validate(yaml.safe_dump(clean,allow_unicode=True))
            path=self.profiles._path(selection['metadata_profile'])
            profile=yaml.load(path.read_text(encoding='utf-8'),Loader=SettingsLoader)
            if not isinstance(profile,dict) or not isinstance(profile.get('fields'),dict): raise original
            layers=[profile['fields']]
            if extension.get('ref'):
                reference=yaml.load(self.profiles._path(extension['ref']).read_text(encoding='utf-8'),Loader=SettingsLoader)
                layers.append(reference['fields'])
            layers.append(extension.get('fields',{}))
            skeleton={**profile,'fields':{}}
            skeleton.pop('layout',None)
            valid=self.validate_definition(yaml.safe_dump(skeleton,allow_unicode=True))
            errors=[]
            for layer in layers:
                if not isinstance(layer,dict): raise original
                for key,field in layer.items():
                    try:
                        if not isinstance(field,dict): raise ValueError('Field definition must be a mapping')
                        current=valid['fields'].get(key,{})
                        for prop in ('type','scopes'):
                            if prop in current and prop in field and current[prop]!=field[prop]:
                                raise ValueError('Conflicting '+prop)
                        candidate={**current,**field}
                        check=self.validate_definition(yaml.safe_dump({**skeleton,'fields':{key:candidate}},allow_unicode=True))
                        valid['fields'][key]=check['fields'][key]
                    except (ValueError,TypeError,KeyError) as error:
                        errors.append(f'{key}: {error}')
            valid['layout']=copy.deepcopy(clean.get('layout',{}))
            for scope,section in valid['layout'].items():
                section['accordion']=[item for item in section.get('accordion',[]) if
                    isinstance(item,dict) and 'control' in item or
                    (item if isinstance(item,str) else item.get('field')) in valid['fields'] and
                    scope in valid['fields'][item if isinstance(item,str) else item['field']]['scopes']]
            valid['_field_errors']=list(dict.fromkeys(errors))
            valid['_workflow_revision']=hashlib.sha256(json.dumps(workflow,sort_keys=True).encode()).hexdigest()
            return selection,valid,workflow


class MetadataProfiles(FileTemplates):
    EXTENSION = '.yaml'

    def __init__(self, storage, settings):
        self.directory = storage.directory / 'metadata_profiles'
        self.builtin_directory = settings.builtin / 'metadata_profiles'
        self.settings = settings

    def validate(self, text):
        return self.settings.validate_definition(text)

    def _path(self, id):
        if not isinstance(id,str):
            raise ValueError("Invalid metadata profile ID")
        user=id.startswith('user:')
        name=id[5:] if user else id
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}',name):
            raise ValueError("Invalid metadata profile ID")
        path=(self.directory if user else self.builtin_directory)/(name+self.EXTENSION)
        if path.is_symlink():
            raise ValueError("Profile must not be a symbolic link")
        return path

    def save(self, text, id=None):
        if id is not None and (not isinstance(id,str) or not id.startswith('user:')):
            raise ValueError("Built-in profiles are read-only; use Copy")
        return super().save(text,id)

    def delete(self, id):
        if not isinstance(id,str) or not id.startswith('user:'):
            raise ValueError("Built-in profiles cannot be deleted")
        selection=self.settings.selection()
        if selection['metadata_profile']==id:
            # Persist a valid selection before removing its definition.
            self.settings.storage.save('settings','project_settings',dict(selection,metadata_profile='default'))
        return super().delete(id)
