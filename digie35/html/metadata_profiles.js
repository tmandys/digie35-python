// YAML definition editor; project and film values are stored separately.
const metadataProfiles = {
    id: null, pending: false, deleteId: null,
    selected() { return document.getElementById("project-metadata-profile").value; },
    status(text) { document.getElementById("metadata-profile-editor-status").textContent = text; },
    selectionChanged() {
        const id = this.selected();
        document.getElementById("metadata-profile-copy").disabled = !id;
        document.getElementById("metadata-profile-edit").disabled = !id;
        document.getElementById("metadata-profile-edit").textContent = id.startsWith("user:") ? "Edit" : "View";
        document.getElementById("metadata-profile-delete").disabled = !id.startsWith("user:");
    },
    async open(mode) {
        if (this.pending) return;
        const selected = this.selected();
        if (mode !== "new" && !selected) return;
        this.id = mode === "edit" && selected.startsWith("user:") ? selected : null;
        const readOnly = mode === "edit" && !this.id;
        const editor = document.getElementById("metadata-profile-yaml");
        editor.value = "";
        editor.readOnly = true;
        document.getElementById("metadata-profile-save").hidden = readOnly;
        document.getElementById("metadata-profile-cancel").textContent = readOnly ? "Close" : "Cancel";
        document.getElementById("metadata-profile-editor-title").textContent = `${readOnly ? "View" : mode === "edit" ? "Edit" : mode === "copy" ? "Copy" : "New"} metadata profile`;
        this.status("");
        show_modal("metadata-profile-editor-modal");
        this.pending = true;
        document.getElementById("metadata-profile-save").disabled = true;
        try {
            const text = mode === "new" ? 'id: custom\nname: My metadata profile\nschema_version: 1\nfields:\n  film_name_pattern:\n    default: "{n}"\n' :
                (await backlightProfiles.request("METADATA_PROFILE_GET", {id: selected})).text;
            editor.value = mode === "copy" ? text.replace(/^name:.*$/m, 'name: "My metadata profile"') : text;
            editor.readOnly = readOnly;
            document.getElementById("metadata-profile-save").disabled = false;
            editor.setSelectionRange(0, 0);
            editor.focus();
            editor.scrollTop = 0;
            editor.scrollLeft = 0;
        } catch (error) { this.status(error.message); }
        finally { this.pending = false; }
    },
    async save() {
        if (this.pending || document.getElementById("metadata-profile-yaml").readOnly) return;
        this.pending = true;
        document.getElementById("metadata-profile-save").disabled = true;
        this.status("");
        try {
            const result = await backlightProfiles.request("METADATA_PROFILE_SAVE", {
                id: this.id, text: document.getElementById("metadata-profile-yaml").value
            });
            this.id = result.id;
            projectSettings.receive(result.settings);
            update_status_info("Metadata profile saved.", "PROJECT_SETTINGS");
            this.pending = false;
            if (get_modal()?.id === "metadata-profile-editor-modal") close_modal();
        } catch (error) { this.status(error.message); }
        finally {
            this.pending = false;
            document.getElementById("metadata-profile-save").disabled = false;
        }
    },
    remove() {
        const id = this.selected();
        const select = document.getElementById("project-metadata-profile");
        if (this.pending || !id.startsWith("user:")) return;
        this.deleteId = id;
        document.getElementById("metadata-profile-delete-confirm").disabled = false;
        document.getElementById("metadata-profile-delete-name").textContent = select.selectedOptions[0].textContent;
        document.getElementById("metadata-profile-delete-status").textContent = "";
        show_modal("metadata-profile-delete-modal");
        document.getElementById("metadata-profile-delete-cancel").focus();
    },
    async confirmDelete() {
        const id = this.deleteId;
        if (this.pending || !id) return;
        this.pending = true;
        document.getElementById("metadata-profile-delete-confirm").disabled = true;
        try {
            const result = await backlightProfiles.request("METADATA_PROFILE_DELETE", {id});
            this.deleteId = null;
            projectSettings.receive(result.settings);
            update_status_info("Metadata profile deleted.", "PROJECT_SETTINGS");
            this.pending = false;
            if (get_modal()?.id === "metadata-profile-delete-modal") close_modal();
        } catch (error) {
            document.getElementById("metadata-profile-delete-status").textContent = error.message;
        } finally {
            this.pending = false;
            document.getElementById("metadata-profile-delete-confirm").disabled = !this.deleteId;
        }
    }
};
