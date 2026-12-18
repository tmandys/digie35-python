// Low-level YAML editing; normal template fields remain in the film/capture UI.
const fileTemplates = {
    id: null, pending: false, deleteId: null,
    selected() { return document.getElementById("file-template-list").value; },
    status(text) { document.getElementById("file-template-editor-status").textContent = text; },
    selectionChanged() {
        const id = this.selected();
        document.getElementById("file-template-copy").disabled = !id;
        document.getElementById("file-template-edit").disabled = !id;
        document.getElementById("file-template-edit").textContent = id.startsWith("user:") ? "Edit" : "View";
        document.getElementById("file-template-delete").disabled = !id.startsWith("user:");
    },
    groupOptions() {
        const select = document.getElementById("file-template-list");
        const selected = select.value;
        const options = Array.from(select.options);
        select.replaceChildren(...options.filter(option => !option.value));
        for (const [label, user] of [["User", true], ["Built-in", false]]) {
            const items = options.filter(option => option.value && option.value.startsWith("user:") === user);
            if (!items.length) continue;
            const group = document.createElement("optgroup");
            group.label = label;
            group.append(...items);
            select.append(group);
        }
        select.value = selected;
    },
    async open(mode) {
        if (this.pending) return;
        const selected = this.selected();
        if (mode !== "new" && !selected) return;
        this.id = mode === "edit" && selected.startsWith("user:") ? selected : null;
        const readOnly = mode === "edit" && !this.id;
        const editor = document.getElementById("file-template-yaml");
        editor.value = "";
        editor.readOnly = true;
        document.getElementById("file-template-save").hidden = readOnly;
        document.getElementById("file-template-cancel").textContent = readOnly ? "Close" : "Cancel";
        document.getElementById("file-template-editor-title").textContent = `${readOnly ? "View" : mode === "edit" ? "Edit" : mode === "copy" ? "Copy" : "New"} workflow`;
        this.status("");
        show_modal("file-template-editor-modal");
        this.pending = true;
        document.getElementById("file-template-save").disabled = true;
        try {
            const text = mode === "new" ? 'name: My workflow\nschema_version: 1\nlayout: {}\nrules: []\nfilename:\n  pattern: "{{ film_id }}_{{ camera_filename }}_{{ stamp }}"\n' :
                (await backlightProfiles.request("WORKFLOW_GET", {id: selected})).text;
            editor.value = text;
            editor.readOnly = readOnly;
            document.getElementById("file-template-save").disabled = false;
            editor.setSelectionRange(0, 0);
            editor.focus();
            editor.scrollTop = 0;
            editor.scrollLeft = 0;
        } catch (error) { this.status(error.message); }
        finally { this.pending = false; }
    },
    async save() {
        if (this.pending || document.getElementById("file-template-yaml").readOnly) return;
        this.pending = true;
        document.getElementById("file-template-save").disabled = true;
        this.status("");
        try {
            const result = await backlightProfiles.request("WORKFLOW_SAVE", {
                id: this.id, text: document.getElementById("file-template-yaml").value
            });
            this.id = result.id;
            projectSettings.receive(result.settings);
            this.pending = false;
            if (get_modal()?.id === "file-template-editor-modal") close_modal();
        } catch (error) { this.status(error.message); }
        finally {
            this.pending = false;
            document.getElementById("file-template-save").disabled = false;
        }
    },
    remove() {
        const id = this.selected();
        const select = document.getElementById("file-template-list");
        if (this.pending || !id.startsWith("user:")) return;
        this.deleteId = id;
        document.getElementById("file-template-delete-confirm").disabled = false;
        document.getElementById("file-template-delete-name").textContent = select.selectedOptions[0].textContent;
        document.getElementById("file-template-delete-status").textContent = "";
        show_modal("file-template-delete-modal");
        document.getElementById("file-template-delete-cancel").focus();
    },
    async confirmDelete() {
        const id = this.deleteId;
        if (this.pending || !id) return;
        this.pending = true;
        document.getElementById("file-template-delete-confirm").disabled = true;
        try {
            const result = await backlightProfiles.request("WORKFLOW_DELETE", {id});
            this.deleteId = null;
            projectSettings.receive(result.settings);
            this.pending = false;
            if (get_modal()?.id === "file-template-delete-modal") close_modal();
        } catch (error) {
            document.getElementById("file-template-delete-status").textContent = error.message;
        } finally {
            this.pending = false;
            document.getElementById("file-template-delete-confirm").disabled = !this.deleteId;
        }
    }
};
