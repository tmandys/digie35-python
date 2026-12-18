const projectSettings = {
    data: null, selected: [],
    open() {
        this.data = null;
        document.getElementById('project-settings-controls').disabled = true;
        document.getElementById('project-settings-status').textContent = 'Loading server settings...';
        sendCommand('GET_PROJECT_SETTINGS');
    },
    receive(data, saved=false) {
        this.data = data;

        this.selected = [...data.selection.sidecar_templates];
        const select = document.getElementById('project-metadata-profile');
        select.replaceChildren();
        this.groups(select, data.metadata_profiles);
        if (!data.metadata_profiles.some(r => r.id === data.selection.metadata_profile))
            select.add(new Option('Unavailable: ' + data.selection.metadata_profile, data.selection.metadata_profile));
        select.value = data.selection.metadata_profile;
        document.getElementById('project-settings-controls').disabled = false;
        document.getElementById('project-settings-status').textContent = (data.errors || []).join('\n');
        const workflows = document.getElementById('file-template-list');
        workflows.replaceChildren(); this.groups(workflows, data.workflows || []);
        workflows.value = data.selection.workflow || 'default';
        fileTemplates.selectionChanged();
        this.describe(); this.renderSidecars();
        inlineMetadata.invalidate();
    },
    groups(select, records) {
        for (const source of ['builtin','user']) {
            const items = records.filter(r => r.source === source);
            if (!items.length) continue;
            const group = document.createElement('optgroup');
            group.label = source === 'builtin' ? 'Built-in' : 'Custom';
            for (const record of items) group.append(new Option(record.name,record.id));
            select.append(group);
        }
    },
    describe() {
        const id = document.getElementById('project-metadata-profile').value;
        metadataProfiles.selectionChanged();
        document.getElementById('project-metadata-help').textContent = this.data?.metadata_profiles.find(r => r.id === id)?.description || '';
    },
    add(id) {
        if (!id || this.selected.includes(id)) return;
        this.selected.push(id);
        this.renderSidecars();
        this.save();
    },
    renderSidecars() {
        const add = document.getElementById('project-sidecar-add');
        add.replaceChildren(new Option('Add sidecar template...', ''));
        this.groups(add,this.data.sidecar_templates.filter(r => !this.selected.includes(r.id)));
        add.disabled = !this.data.sidecar_templates.some(r => !this.selected.includes(r.id));
        const tokens = document.getElementById('project-sidecar-selected');
        tokens.replaceChildren();
        for (const id of this.selected) {
            const record = this.data.sidecar_templates.find(r => r.id === id);
            const token = document.createElement('span'); token.className = 'project-sidecar-token';
            token.append(document.createTextNode(record?.name || 'Unavailable: ' + id));
            token.title = record ? `${record.description || ''} (${record.replace_extension ? 'Replace' : 'Append'} extension: .${record.extension})` : 'Template is missing or invalid';
            const remove = document.createElement('button');
            remove.type = 'button'; remove.textContent = '\u00d7';
            remove.setAttribute('aria-label', 'Remove ' + (record?.name || id));
            remove.onclick = () => {this.selected = this.selected.filter(value => value !== id); this.renderSidecars(); this.save();};
            token.append(remove); tokens.append(token);
        }
    },
    async save() {
        if (!this.data) return;
        document.getElementById('project-settings-controls').disabled = true;
        try {
            const data = await backlightProfiles.request('SET_PROJECT_SETTINGS', {metadata_profile: document.getElementById('project-metadata-profile').value, sidecar_templates: this.selected, workflow: document.getElementById('file-template-list').value});
            this.receive(data);
        } catch (error) {
            try { this.receive(await backlightProfiles.request('GET_PROJECT_SETTINGS')); } catch {}
            document.getElementById('project-settings-status').textContent = error.message;
        } finally { document.getElementById('project-settings-controls').disabled = false; }
    }
};
