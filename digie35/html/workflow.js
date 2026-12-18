// Explicit workflow events are independent of pure filename validation.
const workflowUI = {
    loaded: null, request: 0, proxies: [],
    controls: {
        led: {id:'backlight-color-list', label:'Light'},
        autoinc: {id:'autoinc-cb', label:'Auto-inc'},
        invert: {id:'stream-invert-cb', label:'Invert'},
        flip: {id:'stream-flip-cb', label:'Flip'},
        keep_properties: {id:'keep-film-properties-cb', label:'Keep properties'},
        rotate: {label:'Rotate'}
    },
    mount(state) {
        const rows = new Map(Array.from(state.container.children).map(row=>[row.dataset.field,row]));
        for (const item of state.data.layout_items || []) {
            if (typeof item === 'string' || item.field) {
                const key = typeof item === 'string' ? item : item.field;
                const row=rows.get(key); if (row) state.container.append(row);
                else { const error=document.createElement('small'); error.textContent='Missing metadata field: '+key; state.container.append(error); }
                continue;
            }
            const descriptor=this.controls[item.control]; if (!descriptor) continue;
            const row=document.createElement('div'); row.className='metadata-field metadata-input-row';
            row.title=[item.label || descriptor.label, item.help].filter(Boolean).join(' - ');
            const label=document.createElement('label'); label.textContent=item.label || descriptor.label;
            const source=descriptor.id ? document.getElementById(descriptor.id) : null;
            const input=item.control==='rotate' ? document.createElement('select') : source?.cloneNode(true);
            if (!input) continue;
            input.removeAttribute('onchange'); input.removeAttribute('onclick'); input.removeAttribute('name'); input.removeAttribute('style');
            input.id='workflow-control-'+state.context.scope+'-'+item.control;
            label.htmlFor=input.id;
            label.hidden=!(item.show_label ?? input.type==='checkbox');
            input.title=row.title;
            input.setAttribute('aria-label',label.textContent);
            if (item.control==='rotate') [0,90,180,270].forEach(value=>input.add(new Option(String(value),String(value))));
            const sync=()=>{
                if (source) { input.disabled=source.disabled; if(input.type==='checkbox')input.checked=source.checked;else input.value=source.value; }
                else input.value=String(Number((get_radio_button_value('stream-rotate') || 'rotate0').replace('rotate','')));
                if(input.isConnected) galleryProperties.fitInline(input);
            };
            sync(); this.proxies=this.proxies.filter(p=>p.input.isConnected); this.proxies.push({input,sync});
            input.onchange=()=>{try {this.apply({control:item.control,value:input.type==='checkbox'?input.checked:input.value});} catch(error){update_status_info(error.message,'WORKFLOW');} sync();};
            row.append(label,input);state.container.append(row);galleryProperties.fitInline(input);
        }
        if (window.multi_tags) {
            window.multi_tags.has_multi=Object.values(inlineMetadata.states).some(s=>s.controls.some(c=>c.field.multi));
            document.getElementById('file-template-options-capture-multi').classList.toggle('hidden',!window.multi_tags.has_multi);
        }
    },
    ready() {
        const states=Object.values(inlineMetadata.states);
        if (!states.length || states.some(s=>s.pending || !s.data)) return;
        validate_file_template_live();
        const frame=inlineMetadata.states.frame || inlineMetadata.states.film;
        if (!frame) return;
        const key=JSON.stringify([window.current_volume,frame.context.project_id,frame.context.film_id,frame.data.workflow_id,frame.data.workflow_revision,frame.data.profile_id]);
        if(key!==this.loaded) {this.loaded=key;this.event('load');}
    },
    async event(event, changed) {
        const state=inlineMetadata.states.frame || inlineMetadata.states.film;
        if(!state?.data) return;
        const request=++this.request, generation=inlineMetadata.generation;
        try {
            const data=await backlightProfiles.request('WORKFLOW_EVENT', {project_id:state.context.project_id,film_id:state.context.film_id,values:inlineMetadata.values(),event,changed});
            if(generation!==inlineMetadata.generation) return;
            this.presentation(data);
            for(const action of data.effects || []) this.apply(action);
        } catch(error) {update_status_info(error.message,'WORKFLOW');}
    },
    presentation(data) {
        for(const state of Object.values(inlineMetadata.states)) for(const c of state.controls) {
            const visible=data.visible?.[c.key] ?? data.parts?.[c.key]?.enabled;
            if(visible!==undefined)c.input.closest('.metadata-field').hidden=!visible;
            const next=data.parts?.[c.key]?.value;
            if (c.counterHint) {
                c.counterHint.hidden = next === undefined || String(next) === c.input.value;
                c.counterHint.title = next === undefined ? '' : 'Next value: '+next;
            }
            c.input.title = [c.input.dataset.help, next !== undefined ? 'Next value: '+next : ''].filter(Boolean).join(' - ');
        }
    },
    apply(action) {
        const descriptor=this.controls[action.control]; if(!descriptor)throw new Error('Unsupported workflow control: '+action.control);
        if(action.control==='rotate') {
            const elem=document.getElementById('stream-rotate'+Number(action.value)+'-rb');
            if(!elem)throw new Error('Unsupported rotation: '+action.value);
            if(!elem.checked){elem.checked=true;elem.dispatchEvent(new Event('change',{bubbles:true}));this.sync();}return;
        }
        const elem=document.getElementById(descriptor.id);
        if(!elem || elem.disabled)throw new Error('Control unavailable: '+action.control);
        if(elem.type==='checkbox') {
            if(typeof action.value!=='boolean' && ![0,1].includes(action.value))throw new Error('Boolean required: '+action.control);
            if(elem.checked===Boolean(action.value))return;elem.checked=Boolean(action.value);
        } else {
            const value=String(action.value);
            if(elem.options && !Array.from(elem.options).some(o=>o.value===value&&!o.disabled))throw new Error('Unsupported '+action.control+': '+value);
            if(elem.value===value)return;elem.value=value;
        }
        elem.dispatchEvent(new Event('change',{bubbles:true}));
        this.sync();
    },
    sync() { this.proxies=this.proxies.filter(proxy=>proxy.input.isConnected); for(const proxy of this.proxies) proxy.sync(); },
    valuesEx() {
        const result={};
        for(const state of Object.values(inlineMetadata.states))for(const c of state.controls) {
            const value=inlineMetadata.read(c);
            result[c.key]={value:typeof value==='boolean'?Number(value):value,text:String(value??''),multi:Boolean(c.field.multi),enabled:!c.input.closest('.metadata-field').hidden};
        }
        return result;
    },
    setValues(values) {
        for(const state of Object.values(inlineMetadata.states))for(const c of state.controls)if(Object.hasOwn(values,c.key)) {
            c.write(c.field.type==='checkbox'?Boolean(values[c.key]):values[c.key]);inlineMetadata.change(state,c);
        }
    }
};
