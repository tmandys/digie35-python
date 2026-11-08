const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(require('node:path').join(__dirname, '../digie35/html/digie35.html'), 'utf8');

test('camera updates preserve frame-ready highlight until an explicit adapter update clears it', () => {
    const buttons = new Map();
    const context = {window: {adapter_buttons: Object.fromEntries(['move', 'moveby', 'frame', 'eject'].map(name => [name, {idx: [-1, 1]}]))},
        document: {getElementById: () => ({querySelector: () => null})},
        MOVE_BY_SPEED: 2, FRAME_SPEED: 1, reverse: value => value,
        get_adapter_button: (prefix, dir) => {
            const key = prefix + dir;
            if (!buttons.has(key)) {
                const classes = new Set();
                buttons.set(key, {classList: {contains: name => classes.has(name),
                    toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name)}});
            }
            return buttons.get(key);
        }};
    vm.createContext(context);
    vm.runInContext(html.slice(html.indexOf('    function adjust_adapter(data)'), html.indexOf('    function adjust_capabilities(')), context);
    context.adjust_adapter({movement: 0, frame_ready: true, film_inserted: true});
    for (const update of [{capturing: true, camera_action: 'enter-mf'}, {capturing: false, camera_action: null}, {usbpreview: true}]) {
        context.adjust_adapter(update);
        assert.equal(buttons.get('shoot').classList.contains('pre-action'), true);
        assert.equal(buttons.get('insert').classList.contains('pre-action'), true);
    }
    context.adjust_adapter({frame_ready: false});
    assert.equal(buttons.get('shoot').classList.contains('pre-action'), false);
    context.window.last_adapter_data = undefined;
    context.adjust_adapter({});
    assert.equal(buttons.get('insert').classList.contains('pre-action'), false);
});
