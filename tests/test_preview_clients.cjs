const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(require('node:path').join(__dirname, '../digie35/html/digie35.html'), 'utf8');
const source = html.slice(html.indexOf('    function adjust_camera_preview(force)'), html.indexOf('    function adjust_camera_list('));
test('joining client does not start or stop preview during camera initialization',()=>{
    const calls=[];
    const elements={'camera-list':{selectedIndex:0},'usb-preview-cb':{checked:false}};
    const context={window:{follow_server_preview:true,save_usb_preview:true},document:{getElementById:id=>elements[id]},sendCommand:cmd=>calls.push(cmd)};
    vm.createContext(context);vm.runInContext(source,context);
    context.adjust_camera_preview(false);
    elements['camera-list'].selectedIndex=1;
    context.window.current_camera={capture_preview:true};
    context.adjust_camera_preview(false);
    assert.deepEqual(calls,[]);
    elements['usb-preview-cb'].checked=true;
    context.adjust_camera_preview(true);
    elements['usb-preview-cb'].checked=false;
    context.adjust_camera_preview(true);
    assert.deepEqual(calls,['START_PREVIEW','STOP_PREVIEW']);
});
test('first client can still restore saved USB preview preference',()=>{
    const calls=[];
    const context={window:{follow_server_preview:false,save_usb_preview:true,current_camera:{capture_preview:true}},document:{getElementById:id=>id==='camera-list'?{selectedIndex:1}:{checked:false}},sendCommand:cmd=>calls.push(cmd)};
    vm.createContext(context);vm.runInContext(source,context);
    context.adjust_camera_preview(false);
    assert.deepEqual(calls,['START_PREVIEW']);
});

test('shared camera selection overrides local preferences without camera commands',()=>{
    const values=new Map([['control.camera.profile','old'],['camera.mapping','old-map']]);
    const elements={'camera-profile-list':{value:'old'},'camera-mapping-list':{value:'old-map'}};
    const calls=[];
    const context={window:{follow_server_preview:true},document:{getElementById:id=>elements[id]},
        localStorage:{setItem:(k,v)=>values.set(k,v)},
        cameraProfiles:{syncMode(){},updateSelection(){},selectedMode:()=> 'af'},
        cameraMappings:{selectionChanged(){}},adjust(){},sendCommand2:(...args)=>calls.push(args)};
    vm.createContext(context);
    vm.runInContext(html.slice(html.indexOf('    function receive_camera_selection('),html.indexOf('    function get_stream_url(')),context);
    context.receive_camera_selection({profile_id:'shared',mapping_id:'shared-map',mode:'af'});
    context.camera_selection_catalog_ready('camera_profile_catalog_ready');
    context.camera_selection_catalog_ready('camera_mapping_catalog_ready');
    assert.equal(elements['camera-profile-list'].value,'shared');
    assert.equal(values.get('camera.mapping'),'shared-map');
    assert.equal(values.get('control.camera.profile.mode'),'af');
    assert.deepEqual(calls,[]);
    context.receive_camera_selection({profile_id:'',mapping_id:'',mode:'mf'});
    assert.equal(values.get('control.camera.profile'),'');
    assert.equal(elements['camera-mapping-list'].value,'');
});
