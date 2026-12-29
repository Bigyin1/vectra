const assert = require('node:assert/strict');
const test = require('node:test');
const {isListings, isRemotes, isRequirements, isTargets, isTree} = require('../out/responses');

test('invalid nested dependencies and artifact roles fail at the CLI boundary', () => {
    const node = {
        ref: 'board/1', scope: null, options: {mode: 'fast'}, editable: false,
        repeated: false, has_sources_yaml: true, children: [], pkg_types: ['rtl'], artifacts: {rtl: {directory: 'rtl'}},
    };
    const tree = child => ({output_manifest: null, root: {...node, children: [child]}});
    assert.ok(isTree(tree({...node, scope: 'build'})));
    assert.equal(isTree(tree({...node, has_sources_yaml: 'false'})), false);
    assert.equal(isTree(tree({...node, children: [null]})), false);
    assert.equal(isTree(tree({...node, options: {mode: 42}})), false);
    assert.equal(isRequirements({...node, requires: [], artifacts: {rtl: [null]}}), false);
    assert.ok(isRequirements({...node, requires: ['board/1']}));
});

test('target and registry responses require correctly typed entries', () => {
    assert.ok(isTargets({ref: 'core/1', targets: {sim: ['tb'], synth: []}}));
    assert.equal(isTargets({ref: 'core/1', targets: {sim: [1]}}), false);
    assert.ok(isRemotes([{enabled: true, name: 'team'}]));
    assert.equal(isRemotes([{enabled: 'false', name: 'team'}]), false);
    assert.ok(isListings({'Local Cache': {'core/1': {}}}));
    assert.equal(isListings({team: null}), false);
});
