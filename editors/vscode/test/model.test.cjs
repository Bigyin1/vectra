const assert = require('node:assert/strict');
const test = require('node:test');
const { groupVersions, packageDetails, packagePattern, packageSources, recipeActions, rtlInputs, tools } = require('../out/model');

test('search accepts names and Conan version patterns, not switches', () => {
    assert.equal(packagePattern(' demo.cpu '), 'demo.cpu/*');
    assert.equal(packagePattern('demo.*/1.*'), 'demo.*/1.*');
    for (const bad of ['', '--remote', 'demo /1', 'a;b', 'demo.cpu/1#rev']) {
        assert.throws(() => packagePattern(bad));
    }
});

test('local and remote sources are distinct, with only the cache selected initially', () => {
    const choices = packageSources(['office', 'archive']);
    assert.deepEqual(choices.map(c => c.remote), [undefined, 'office', 'archive']);
    assert.deepEqual(choices.filter(c => c.picked).map(c => c.label), ['Local Cache']);
});

test('versions keep distinct references and sort numerically within each package', () => {
    assert.deepEqual(groupVersions({'Local Cache': {
        'demo.soc/3': {}, 'demo.cpu/1.2': {}, 'demo.cpu/1.10': {},
    }}), [
        ['demo.cpu', ['demo.cpu/1.10', 'demo.cpu/1.2']],
        ['demo.soc', ['demo.soc/3']],
    ]);
    assert.throws(() => groupVersions({office: {error: 'offline'}}), /office: offline/);
});

test('actions follow the selected recipe and distinguish RTL from tool inputs', () => {
    const commands = (pkg_types, children = []) => recipeActions({root: {pkg_types, children}});
    const labels = entries => entries.map(entry => entry.label);
    assert.deepEqual(labels(commands(['netlist'], [{scope: 'tool', pkg_types: ['rtl', 'soft-ip']}])),
        ['Install inputs', 'Refresh lockfile']);
    assert.deepEqual(labels(commands(['netlist'], [{scope: 'runtime', pkg_types: ['pnr'], children: []}])),
        ['Install inputs', 'Refresh lockfile']);
    const consumer = commands(['netlist'], [{ref: 'lab.cpu/1.0', scope: 'build', pkg_types: ['rtl', 'hard-macro'], children: []}]);
    assert.deepEqual(consumer[2].children.map(entry => entry.args), [['rtl', 'sources']]);
    const rtl = commands(['hard-macro', 'rtl']);
    assert.deepEqual(labels(rtl), ['Install inputs', 'Refresh lockfile', 'RTL']);
    const tools = rtl[2].children;
    assert.deepEqual(labels(tools), ['Export file list', 'Slang', 'Xcelium']);
    assert.deepEqual(tools[1].args, ['slang']);
    assert.deepEqual(tools[2].children.map(entry => entry.args), [
        ['xcelium', 'sim'], ['xcelium', 'elab'], ['xcelium', 'gui'],
    ]);
    assert.equal(packageDetails({pkg_types:['rtl', 'hard-macro'], scope:'dev', editable:true, repeated:true, options:{width:'32'}}),
        'dev · rtl, hard-macro · editable · shared · width=32');
});

test('explicit executables take precedence', () => {
    assert.deepEqual(tools('.', 'my vectra', 'my conan'), {vectra:'my vectra', conan:'my conan'});
});

test('selectable RTL inputs include shared runtime dependencies once', () => {
    const core = {ref: 'core/1.0', pkg_types: ['rtl'], scope: 'runtime', children: []};
    const stage = {pkg_types: ['netlist'], scope: 'build', children: [core]};
    assert.deepEqual(rtlInputs({root: {children: [stage, core]}}), ['core']);
    assert.deepEqual(rtlInputs({root: {children: [stage]}}), ['core']);
});
