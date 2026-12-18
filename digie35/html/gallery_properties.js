// Values are kept in the gallery; field definitions come from the server profile.
const galleryProperties = {
    pending: false, context: null, data: null, controls: [],
    reportedErrors: new Set(),
    reportError(message) {
        if (this.reportedErrors.has(message)) return;
        this.reportedErrors.add(message);
        update_status_info(message, 'METADATA_PROPERTIES:' + message);
    },
    empty(value) { return value == null || (typeof value === 'string' && !value.trim()) || (Array.isArray(value) && !value.length); },
    fitInline(input) {
        if (input.type === 'checkbox' || input.type === 'radio') return;
        const texts = input.tagName === 'SELECT' ? Array.from(input.options, option => option.textContent) : (input.value || input.placeholder || '').split(/\r?\n/);
        const font = getComputedStyle(input).font;
        const signature = JSON.stringify([font, texts]);
        if (input._widthSignature === signature) return;
        input._widthSignature = signature;
        const ctx = this.measureContext ||= document.createElement('canvas').getContext('2d');
        if (ctx) ctx.font = font;
        const unit = ctx?.measureText('0').width || 8;
        const longest = Math.max(0, ...texts.map(text => ctx ? ctx.measureText(text).width / unit : text.length));
        const width = Math.max(4, Math.ceil(longest) + (input.tagName === 'SELECT' ? 3 : 2));
        input.style.width = (input.tagName === 'SELECT' ? width : Math.min(width, 32)) + 'ch';
    },
    status(message) { document.getElementById('gallery-properties-status').textContent = message; },
    async open(scope) {
        if (this.pending) return;
        const project_id = document.getElementById('project-list').value;
        const film_id = scope === 'film' ? document.getElementById('film-list').value : undefined;
        if (!project_id || (scope === 'film' && !film_id)) return;
        this.context = {scope, project_id, film_id};
        this.data = null;
        this.controls = [];
        document.getElementById('gallery-properties-title').textContent =
            `${scope === 'film' ? 'Film' : 'Project'} properties: ${scope === 'film' ? project_id + '/' + film_id : project_id}`;
        document.getElementById('gallery-properties-fields').replaceChildren();
        document.getElementById('gallery-properties-profile').textContent = '';
        document.getElementById('gallery-properties-save').disabled = true;
        this.status('Loading properties...');
        show_modal('gallery-properties-modal');
        this.pending = true;
        try {
            this.data = await backlightProfiles.request('GALLERY_PROPERTIES_GET', this.context);
            for (const error of this.data.field_errors || []) this.reportError(error);
            inlineMetadata.applyWorking(this.context, this.data);
            this.render();
            this.status('');
            document.getElementById('gallery-properties-save').disabled = false;
        } catch (error) {
            this.status('');
            this.reportError(error.message);
            this.pending = false;
            if (get_modal()?.id === 'gallery-properties-modal') close_modal();
        }
        finally { this.pending = false; }
    },
    render(target = null, inline = false, prefix = 'gallery-property-') {
        const fields = target || document.getElementById('gallery-properties-fields');
        if (!target) document.getElementById('gallery-properties-profile').textContent = 'Metadata profile: ' + this.data.profile_name;
        const entries = inline ? (this.data.accordion || []).map(key => [key, this.data.fields[key]]) : Object.entries(this.data.fields);
        for (const [key, field] of entries) {
            if (!field || (!inline && field.hidden)) continue;
            const group = document.createElement('div'); group.dataset.field = key; group.className = inline ? 'metadata-field' : 'metadata-field form-group vertical-spacer';
            const row = document.createElement('div'); row.className = inline ? 'metadata-input-row' : 'input-row';
            const layout = inline ? (this.data.layout_items || []).find(item => typeof item === 'object' && item.field === key) || {} : {};
            const label = document.createElement('label'); label.textContent = layout.label ?? field.label;
            const input = document.createElement(field.type === 'choice' ? 'select' : ['multiline','list'].includes(field.type) ? 'textarea' : 'input');
            input.id = prefix + this.controls.length; label.htmlFor = input.id;
            if (input.tagName === 'INPUT') input.type = field.type === 'checkbox' ? 'checkbox' : ['number','counter'].includes(field.type) ? 'number' : 'text';
            if (input.type === 'number') {
                input.step = '1';
                if (field.min !== undefined || field.type === 'counter') input.min = field.min ?? 1;
                if (field.max !== undefined) input.max = field.max;
            }
            if (input.type === 'text') {
                if (field.max_length > 0) input.maxLength = field.max_length;
                if (field.regex) input.pattern = field.regex;
            }
            if (input.tagName === 'TEXTAREA') { input.rows = inline ? 1 : 3; if (inline) input.cols = 18; }
            if (inline && input.type === 'text') input.size = 10;
            const hasValue = Object.hasOwn(this.data.values, key) && !this.empty(this.data.values[key]);
            const canInherit = Object.hasOwn(this.data.inherited, key);
            const value = hasValue ? this.data.values[key] : canInherit ? this.data.inherited[key] : field.default;
            let choices = [];
            if (field.type === 'choice') {
                choices = (field.choices || []).map(c => c !== null && typeof c === 'object' ? c : {value:c, label:String(c)});
                input.add(new Option('Not set', ''));
                choices.forEach((c,i) => input.add(new Option(c.label ?? String(c.value), String(i))));
                // Preserve older values that are no longer in the definition until deliberately changed.
                if (value !== undefined && !choices.some(c => Object.is(c.value, value))) {
                    choices.push({value, label:'Current: ' + String(value)});
                    input.add(new Option(choices.at(-1).label, String(choices.length - 1)));
                }
            }
            const write = v => {
                if (field.type === 'checkbox') input.checked = v === true;
                else if (field.type === 'choice') input.value = v === undefined ? '' : String(choices.findIndex(c => Object.is(c.value, v)));
                else input.value = field.type === 'list' ? (Array.isArray(v) ? v.join('\n') : '') : (v ?? '');
                if (inline && input.isConnected) this.fitInline(input);
            };
            write(value);
            label.hidden = inline && !(layout.show_label ?? field.type === 'checkbox');
            input.setAttribute('aria-label', label.textContent);
            if (inline && (['text','number'].includes(input.type) || input.tagName === 'TEXTAREA')) input.placeholder = layout.placeholder ?? label.textContent;
            row.append(label, input); group.append(row);
            let counterHint = null;
            if (field.type === 'counter') {
                counterHint = document.createElement('span');
                counterHint.className = 'metadata-counter-hint'; counterHint.hidden = true;
                counterHint.textContent = '\u26a0'; row.append(counterHint);
            }
            let inherit = null;
            if (canInherit) {
                inherit = document.createElement('input'); inherit.type = 'checkbox'; inherit.checked = !hasValue && !this.empty(this.data.inherited[key]);
                inherit.id = input.id + '-inherit';
                inherit.setAttribute('aria-label', 'Use project value for ' + field.label);
                const container = document.createElement('div'); container.className = 'switch-container property-inherit';
                container.title = 'Use project value. Empty fields inherit automatically.';
                const toggle = document.createElement('label'); toggle.className = 'switch';
                const slider = document.createElement('span'); slider.className = 'slider round';
                toggle.append(inherit, slider); container.append(toggle); row.append(container);
                input.disabled = inherit.checked;
                inherit.onchange = () => { input.disabled = inherit.checked; if (inherit.checked) write(this.data.inherited[key]); };
            }
            const help = [layout.help ?? field.help, field.type === 'list' ? 'One item per line.' : '', ''].filter(Boolean).join(' ');
            if (inline) { group.title = [label.textContent, help].filter(Boolean).join(' - '); label.title = group.title; input.title = group.title; input.dataset.help = group.title; }
            if (help && !inline) { const hint = document.createElement('small'); hint.className = 'hint'; hint.textContent = help; group.append(hint); }
            fields.append(group);
            if (inline) {
                this.fitInline(input);
                input.addEventListener('input', () => this.fitInline(input));
                input.addEventListener('change', () => this.fitInline(input));
            }
            this.controls.push({key, field, input, inherit, choices, write, counterHint, initial:input.value, hasValue});
        }
    },
    async save() {
        if (this.pending || !this.data) return;
        const values = {}, unset = [], working = [];
        for (const c of this.controls) {
            if (c.inherit?.checked && c.field.persist !== false) { unset.push(c.key); continue; }
            if (c.field.persist === false) {
                working.push([c.key, c.inherit?.checked ? undefined : inlineMetadata.read(c)]);
                continue;
            }
            if (['number','counter'].includes(c.field.type)) {
                if (!c.input.checkValidity()) { c.input.reportValidity(); return; }
                values[c.key] = inlineMetadata.read(c);
            }
            else if (c.field.type === 'checkbox') { values[c.key] = c.input.checked; }
            else if (c.field.type === 'choice') {
                if (c.input.value === '') {
                    unset.push(c.key); continue;
                }
                // Keep unchanged legacy choices without resubmitting them for validation.
                if (c.hasValue && c.input.value === c.initial && !c.inherit) continue;
                values[c.key] = c.choices[Number(c.input.value)].value;
            } else if (c.field.type === 'list') {
                values[c.key] = c.input.value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
            } else values[c.key] = c.input.value;
            if (Object.hasOwn(values, c.key) && this.empty(values[c.key])) {
                delete values[c.key]; unset.push(c.key);
            }
        }
        this.pending = true;
        document.getElementById('gallery-properties-controls').disabled = true;
        document.getElementById('gallery-properties-save').disabled = true;
        this.status('Saving...');
        try {
            await backlightProfiles.request('GALLERY_PROPERTIES_SAVE', {...this.context, profile_id:this.data.profile_id, storage_path:this.data.storage_path, values, unset});
            for (const [key, value] of working) inlineMetadata.setWorking(this.context, this.data.profile_id, key, value);
            sendCommand('LIST_PROJECTS');
            screen_notification('Properties saved.', true);
            this.pending = false;
            close_modal();
        } catch (error) { this.status(error.message); }
        finally {
            this.pending = false;
            document.getElementById('gallery-properties-controls').disabled = false;
            document.getElementById('gallery-properties-save').disabled = false;
        }
    }
};
