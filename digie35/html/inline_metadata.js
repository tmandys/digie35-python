// Accordion layout comes from the profile; working values persist in browser localStorage.
const inlineMetadata = {
    states: {}, signature: null, generation: 0, socket: null,
    lastFilms: new Map(),
    key(context, profile) { return 'metadata.working.' + JSON.stringify([context.scope, profile, context.workflow_id || 'default']); },
    workingValues(context, profile) {
        try {
            const value = JSON.parse(localStorage.getItem(this.key(context, profile)) || '{}');
            return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
        } catch { return {}; }
    },
    setWorking(context, profile, key, value) {
        const values = this.workingValues(context, profile);
        if (value === undefined) delete values[key]; else values[key] = value;
        localStorage.setItem(this.key(context, profile), JSON.stringify(values));
    },
    applyWorking(context, data) {
        context.workflow_id = data.workflow_id;
        const values = this.workingValues(context, data.profile_id);
        for (const [key, field] of Object.entries(data.fields)) {
            if (field.persist === false) {
                delete data.values[key];
                if (Object.hasOwn(values, key)) {
                    let value = values[key];
                    if (['number','counter'].includes(field.type) && typeof value === 'string' && /^[+-]?\d+$/.test(value)) value = Number(value);
                    const valid = field.type === 'choice' ? (field.choices || []).some(c => Object.is(c !== null && typeof c === 'object' ? c.value : c, value)) :
                        field.type === 'checkbox' ? typeof value === 'boolean' :
                        ['number','counter'].includes(field.type) ? Number.isInteger(value) :
                        field.type === 'list' ? Array.isArray(value) && value.every(v => typeof v === 'string') : typeof value === 'string';
                    if (valid) data.values[key] = value;
                }
            }
        }
    },
    filmKey(project) { return JSON.stringify([window.current_volume, project]); },
    newId(id, label) {
        const input = document.getElementById(id);
        const value = input.value.trim();
        if (!value || !/^[a-zA-Z0-9_-]+$/.test(value)) {
            update_status_info(value ? label + ': use letters, numbers, underscores or hyphens.' : 'Enter ' + label.toLowerCase() + '.', 'GALLERY_CREATE');
            input.focus();
            return null;
        }
        input.value = value;
        return value;
    },
    createProject() {
        const project_id = this.newId('project_id', 'Project ID');
        if (project_id === null) return;
        sendCommand2('CREATE_PROJECT', {project_id});
    },
    async createFilm(source) {
        const project_id = document.getElementById('project-list').value;
        if (!project_id) {
            update_status_info('Select a project first.', 'GALLERY_CREATE');
            return;
        }
        const film_id = this.newId('film_id', 'Film ID');
        if (film_id === null) return;
        source = source || this.lastFilms.get(this.filmKey(project_id));
        const films = document.getElementById('film-list');
        if (source && !Array.from(films.options).some(option => option.value === source)) {
            this.lastFilms.delete(this.filmKey(project_id));
            source = null;
        }
        const params = {project_id, film_id};
        if (document.getElementById('keep-film-properties-cb').checked && source && source !== film_id) params.source_film_id = source;
        await Promise.all(Object.values(this.states).map(state => state.queue));
        sendCommand2('CREATE_FILM', params);
    },
    read(c) {
        if (['number','counter'].includes(c.field.type)) return c.input.value === '' ? undefined : c.input.valueAsNumber;
        if (c.field.type === 'checkbox') return c.input.checked;
        if (c.field.type === 'choice') return c.input.value === '' ? undefined : c.choices[Number(c.input.value)].value;
        if (c.field.type === 'list') return c.input.value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        return c.input.value;
    },
    invalidate() { this.signature = null; this.sync(); },
    sync() {
        const socket = window.control_socket;
        const connected = socket?.readyState === 1;
        const project_id = document.getElementById('project-list').value;
        const film_id = document.getElementById('film-list').value;
        if (connected && project_id && film_id) this.lastFilms.set(this.filmKey(project_id), film_id);
        const signature = JSON.stringify([connected, window.current_volume, project_id, film_id]);
        if (signature === this.signature && socket === this.socket) return;
        this.signature = signature; this.socket = socket;
        const generation = ++this.generation;
        this.states = {};
        for (const scope of ['project','film','frame']) {
            const container = document.getElementById('inline-metadata-' + scope);
            container.replaceChildren();
            if (!connected || !project_id || (scope !== 'project' && !film_id)) continue;
            const context = {scope, project_id, ...(scope !== 'project' ? {film_id} : {})};
            const state = {context, container, pending: true, controls: [], queue: Promise.resolve(), generation};
            this.states[scope] = state;
            this.load(state);
        }
    },
    async load(state) {
        try {
            const data = await backlightProfiles.request('GALLERY_PROPERTIES_GET', state.context);
            if (state.generation !== this.generation) return;
            state.data = data;
            for (const error of data.field_errors || []) galleryProperties.reportError(error);
            this.applyWorking(state.context, data);
            const renderer = Object.create(galleryProperties);
            renderer.data = data; renderer.controls = [];
            renderer.render(state.container, true, 'inline-' + state.context.scope + '-');
            state.controls = renderer.controls;
            workflowUI.mount(state);
            for (const c of state.controls) {
                const status = document.createElement('small'); status.className = 'hint inline-metadata-status';
                c.input.closest('.metadata-field').append(status); c.status = status;
                c.input.addEventListener('change', () => this.change(state, c));
                c.inherit?.addEventListener('change', () => this.change(state, c));
            }
        } catch (error) {
            if (state.generation !== this.generation) return;
            state.container.replaceChildren();
            galleryProperties.reportError(error.message);
        } finally { state.pending = false; workflowUI.ready(); }
    },
    change(state, c) {
        if (!c.input.checkValidity()) { c.input.reportValidity(); return; }
        const value = c.inherit?.checked ? undefined : this.read(c);
        if (c.field.persist === false) {
            this.setWorking(state.context, state.data.profile_id, c.key, value);
            workflowUI.event("change", c.key);
            validate_file_template_live();
            return;
        }
        const reset = c.inherit?.checked || galleryProperties.empty(value);
        const params = {...state.context, profile_id:state.data.profile_id, storage_path:state.data.storage_path,
            values: reset ? {} : {[c.key]:value}, unset: reset ? [c.key] : []};
        c.status.textContent = 'Saving...';
        c.input.classList.remove('metadata-save-error');
        // Serialize edits; each queued request retains its original project/film IDs.
        state.queue = state.queue.then(async () => {
            try {
                await backlightProfiles.request('GALLERY_PROPERTIES_SAVE', params);
                c.status.textContent = '';
                if (state.generation === this.generation) workflowUI.event('change', c.key);
                c.input.classList.remove('metadata-save-error');
                if (reset) delete state.data.values[c.key]; else state.data.values[c.key] = value;
                if (state.generation === this.generation && state.context.scope === 'project') {
                    const film = this.states.film;
                    if (film?.data && Object.hasOwn(film.data.inherited, c.key)) {
                        const inherited = reset ? c.field.default : value;
                        film.data.inherited[c.key] = inherited;
                        for (const child of film.controls) if (child.key === c.key && child.inherit?.checked) child.write(inherited);
                    }
                }
            } catch (error) {
                c.status.textContent = 'Not saved: ' + error.message;
                c.input.classList.add('metadata-save-error');
            }
        });
        validate_file_template_live();
    },
    values() {
        const values = {};
        for (const scope of ['project','film','frame']) {
            const state = this.states[scope];
            if (!state?.data || state.generation !== this.generation) continue;
            for (const [key,field] of Object.entries(state.data.fields)) {
                if (field.persist === false) {
                    const value = Object.hasOwn(state.data.values,key) ? state.data.values[key] : field.default;
                    values[key] = value == null ? '' : Array.isArray(value) ? value.join(', ') : typeof value === 'boolean' ? (value ? '1' : '0') : String(value);
                }
            }
            for (const c of state.controls) {
                const value = this.read(c);
                // File templates consume scalar text; lists use comma-separated items.
                values[c.key] = value == null ? '' : Array.isArray(value) ? value.join(', ') : typeof value === 'boolean' ? (value ? '1' : '0') : String(value);
            }
        }
        return values;
    }
};
