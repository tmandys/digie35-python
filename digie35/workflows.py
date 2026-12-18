"""Workflow layout/rules and pure filename evaluation."""
import copy
import datetime
import os
import re
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from simpleeval import simple_eval
from digie35.file_templates import FileTemplates
from digie35.gallery_settings import SettingsLoader, validate_input_constraints
import yaml

CONTROLS = {'led', 'autoinc', 'invert', 'flip', 'rotate', 'keep_properties'}

class Workflows(FileTemplates):
    EXTENSION = '.yaml'
    def __init__(self, storage, builtin_directory):
        self._definition_cache = {}
        self.directory = storage.directory / 'workflows'
        self.builtin_directory = builtin_directory

    @classmethod
    def validate(cls, text):
        if not isinstance(text,str) or len(text.encode('utf-8')) > 256*1024:
            raise ValueError('Workflow must be YAML up to 256 KB')
        data = yaml.load(text, Loader=SettingsLoader)
        if not isinstance(data,dict) or data.get('schema_version') != 1 or not isinstance(data.get('name'),str):
            raise ValueError('Workflow needs name and schema_version: 1')
        extension = data.get('metadata_profile', {})
        if isinstance(extension, str):
            extension = {'ref': extension}  # Older workflow references remain readable.
        if not isinstance(extension, dict) or any(k not in ('ref','fields') for k in extension):
            raise ValueError('metadata_profile must contain optional ref and fields')
        if 'ref' in extension and (not isinstance(extension['ref'],str) or not extension['ref']):
            raise ValueError('metadata_profile.ref must be a profile ID')
        fields = extension.get('fields', {})
        if not isinstance(fields,dict): raise ValueError('metadata_profile.fields must be a mapping')
        for key, field in fields.items():
            if not isinstance(key,str) or not isinstance(field,dict): raise ValueError('Invalid metadata field')
            validate_input_constraints(field,key)
            if 'type' in field and field['type'] not in ('text','multiline','choice','list','checkbox','number','counter','datetime'):
                raise ValueError('Unsupported metadata field type: '+key)
            if 'scopes' in field and (not isinstance(field['scopes'],list) or not field['scopes'] or any(s not in ('project','film','frame') for s in field['scopes'])):
                raise ValueError('Invalid metadata scopes: '+key)
            for flag in ('persist','hidden','inherit','multi'):
                if flag in field and type(field[flag]) is not bool: raise ValueError(flag+' must be boolean: '+key)
        data['metadata_profile'] = extension
        layout = data.setdefault('layout', {})
        if not isinstance(layout,dict) or any(k not in ('project','film','frame') for k in layout):
            raise ValueError('layout scopes: project, film, frame')
        for scope, section in layout.items():
            if not isinstance(section,dict) or not isinstance(section.get('accordion',[]),list):
                raise ValueError('layout scope needs accordion list')
            for item in section.get('accordion',[]):
                if isinstance(item,str): continue
                if not isinstance(item,dict) or (('field' in item) == ('control' in item)):
                    raise ValueError('Layout item needs field or control')
                if 'control' in item and item['control'] not in CONTROLS:
                    raise ValueError('Unknown layout control')
                if 'field' in item and (not isinstance(item['field'],str) or not item['field']):
                    raise ValueError('Layout field must be an ID')
                if 'show_label' in item and type(item['show_label']) is not bool:
                    raise ValueError('show_label must be boolean')
                for key in ('placeholder','label','help'):
                    if key in item and not isinstance(item[key],str):
                        raise ValueError(key+' must be text')
        rules=data.setdefault('rules',[])
        if not isinstance(rules,list): raise ValueError('rules must be a list')
        for rule in rules:
            if not isinstance(rule,dict): raise ValueError('Rule must be a mapping')
            for key in ('set','visible'):
                if key in rule and not isinstance(rule[key],dict): raise ValueError(key+' must be a mapping')
            for action in rule.get('effects',[]):
                if not isinstance(action,dict) or action.get('control') not in CONTROLS or not ('value' in action or 'expr' in action):
                    raise ValueError('Effect needs a supported control and value or expr')
        filename=data.get('filename')
        if not isinstance(filename,dict) or (('pattern' in filename) == ('parts' in filename)):
            raise ValueError('filename needs either pattern or parts')
        if 'pattern' in filename:
            SandboxedEnvironment(undefined=StrictUndefined).parse(filename['pattern'])
        else: FileTemplates.validate(yaml.safe_dump({'name':data['name'],'parts':filename['parts']}))
        return data

    def definition(self, id):
        path=self._path(id)
        stat=path.stat(); stamp=(stat.st_mtime_ns,stat.st_size)
        cached=self._definition_cache.get(id)
        if cached and cached[0]==stamp: return copy.deepcopy(cached[1])
        data=self.validate(path.read_text(encoding='utf-8'))
        self._definition_cache[id]=(stamp,data)
        return copy.deepcopy(data)

    @staticmethod
    def rules(data, values, event=None, changed=None):
        values=copy.deepcopy(values); visible={}; effects=[]
        for rule in data.get('rules',[]):
            if not simple_eval(str(rule.get('if','True')),names=values): continue
            for key,expr in rule.get('set',{}).items():
                values[key]=simple_eval(expr,names=values) if isinstance(expr,str) else expr
            for key,expr in rule.get('visible',{}).items():
                visible[key]=bool(simple_eval(expr,names=values) if isinstance(expr,str) else expr)
            if event not in ('load','change'): continue
            on=rule.get('on',['load','change'])
            if event not in ([on] if isinstance(on,str) else on): continue
            watch=rule.get('watch',[])
            if event=='change' and watch and changed not in watch: continue
            for action in rule.get('effects',[]):
                value=simple_eval(action['expr'],names=values) if 'expr' in action else action.get('value')
                effects.append({'control':action['control'],'value':value})
        return values,visible,effects

    @staticmethod
    def filename(data, values, legacy, project_id, film_id, camera_filename, now):
        values,visible,_=Workflows.rules(data,values)
        definition=data['filename']
        if 'parts' in definition:
            result=legacy({'parts':definition['parts']},values,project_id,film_id,camera_filename,now)
        else:
            context=dict(values,project_id=project_id,film_id=film_id,camera_filename=camera_filename,stamp=now.strftime('%Y%m%d%H%M%S'))
            name=SandboxedEnvironment(undefined=StrictUndefined,autoescape=False).from_string(definition['pattern']).render(context).strip()
            if not name or name in ('.','..') or any(c in name for c in ('/', '\\', '\x00')):
                raise ValueError('Filename must be a nonempty basename')
            result={'filename':name,'parts':{},'actions':[]}
        result['visible']=visible
        result['actions']=[]
        return result
