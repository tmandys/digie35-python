const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function setup(request) {
    const elements = {};
    const context = {
        document: {getElementById: id => elements[id] ||= {value: '', focus() {}, setSelectionRange(start, end) {this.selectionStart = start; this.selectionEnd = end;}}},
        backlightProfiles: {request}, show_modal() {},
        get_modal: () => ({id: 'file-template-editor-modal'}),
        close_modal() {context.closed = true;},
    };
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../digie35/html/file_templates.js'), 'utf8') +
        '\nglobalThis.templates = fileTemplates;', context);
    return {context, elements, templates: context.templates};
}

test('built-in View is read-only; Copy saves as a new UID', async () => {
    const calls = [];
    const {templates, elements} = setup(async (cmd, params) => {
        calls.push({cmd, params});
        return cmd === 'FILE_TEMPLATE_GET' ? {text: 'name: Built-in\nparts: {}'} : {id: 'user:new'};
    });
    templates.selected = () => 'example';
    await templates.open('edit');
    assert.equal(elements['file-template-yaml'].readOnly, true);
    assert.equal(elements['file-template-save'].hidden, true);
    await templates.save();
    assert.equal(calls.length, 1);
    await templates.open('copy');
    assert.equal(elements['file-template-yaml'].readOnly, false);
    templates.refresh = async id => assert.equal(id, 'user:new');
    await templates.save();
    assert.equal(calls.at(-1).params.id, null);
});

test('failed Save retains text and editor; successful Edit preserves ID', async () => {
    let fail = true;
    const {templates, elements, context} = setup(async (cmd, params) => {
        if (cmd === 'FILE_TEMPLATE_GET') return {text: 'name: Mine\nparts: {}'};
        if (fail) throw new Error('Invalid YAML');
        assert.equal(params.id, 'user:existing');
        return {id: params.id};
    });
    templates.selected = () => 'user:existing';
    await templates.open('edit');
    elements['file-template-yaml'].value = 'edited YAML';
    await templates.save();
    assert.equal(elements['file-template-yaml'].value, 'edited YAML');
    assert.equal(elements['file-template-editor-status'].textContent, 'Invalid YAML');
    assert.equal(context.closed, undefined);
    assert.equal(templates.pending, false);
    fail = false;
    templates.refresh = async () => {};
    await templates.save();
    assert.equal(context.closed, true);
});

test('Delete waits for application confirmation and reports failure in the dialog', async () => {
    const calls = [];
    const {templates, elements, context} = setup(async cmd => {
        calls.push(cmd);
        throw new Error('Cannot delete');
    });
    templates.selected = () => 'user:existing';
    context.document.getElementById('file-template-list').selectedOptions = [{textContent: 'Mine'}];
    context.show_modal = id => {context.modal = id;};
    templates.remove();
    assert.equal(context.modal, 'file-template-delete-modal');
    assert.equal(calls.length, 0);
    await templates.confirmDelete();
    assert.deepEqual(calls, ['FILE_TEMPLATE_DELETE']);
    assert.equal(elements['file-template-delete-status'].textContent, 'Cannot delete');
    assert.equal(elements['file-template-delete-confirm'].disabled, false);
    assert.equal(context.closed, undefined);
});
