const assert = require('node:assert/strict');
const test = require('node:test');
const {
    groupVersions, launchArgs, packageDetails, packagePattern, packageSources, recipeActions,
    rememberSearch, rtlDependencies, tools, validLaunch,
} = require('../out/model');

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

test('actions follow manifests independently of package types and skip tool inputs', () => {
    const commands = (pkg_types, children = [], has_sources_yaml = false) => recipeActions({root: {pkg_types, children, has_sources_yaml}});
    const labels = entries => entries.map(entry => entry.label);
    assert.deepEqual(labels(commands(['netlist'], [{scope: 'tool', has_sources_yaml: true, pkg_types: ['rtl', 'soft-ip']}])),
        ['Install inputs', 'Refresh lockfile']);
    assert.deepEqual(labels(commands(['netlist'], [{scope: 'runtime', pkg_types: ['rtl'], has_sources_yaml: false, children: []}])),
        ['Install inputs', 'Refresh lockfile']);
    const consumer = commands(['netlist'], [{ref: 'lab.cpu/1.0', scope: 'build', pkg_types: ['scripts'], has_sources_yaml: true, children: []}]);
    assert.deepEqual(consumer[2].children.map(entry => entry.args), [['rtl', 'sources']]);
    const rtl = commands(['scripts'], [], true);
    assert.deepEqual(labels(rtl), ['Install inputs', 'Refresh lockfile', 'RTL']);
    const tools = rtl[2].children;
    assert.deepEqual(labels(tools), ['Export file list', 'Slang', 'Xcelium', 'VCS']);
    assert.deepEqual(tools[1].args, ['slang']);
    assert.deepEqual(tools[2].children.map(entry => entry.args), [
        ['xcelium', 'sim'], ['xcelium', 'elab'], ['xcelium', 'gui'],
    ]);
    assert.deepEqual(tools[3].children.map(entry => entry.args), [
        ['vcs', 'sim'], ['vcs', 'elab'], ['vcs', 'gui'],
    ]);
    assert.equal(packageDetails({pkg_types:['rtl', 'hard-macro'], scope:'dev', editable:true, repeated:true, options:{width:'32'}}),
        'dev · rtl, hard-macro · editable · shared · width=32');
});

test('explicit executables take precedence', () => {
    assert.deepEqual(tools('.', 'my vectra', 'my conan'), {vectra:'my vectra', conan:'my conan'});
});

test('selectable RTL inputs include shared runtime dependencies once', () => {
    const core = {ref: 'core/1.0', has_sources_yaml: true, pkg_types: ['rtl'], scope: 'runtime', children: []};
    const stage = {pkg_types: ['netlist'], scope: 'build', children: [core]};
    assert.deepEqual([...rtlDependencies({root: {children: [stage, core]}})], [['core', 'core/1.0']]);
    assert.equal(rtlDependencies({root: {children: [stage]}}).get('core'), 'core/1.0');
});

test('target selection follows the manifest and clears stale tops', () => {
    const saved = {dev: true, target: 'sim', top: 'tb'};
    assert.deepEqual(validLaunch(saved, {sim: ['tb'], lint: []}), saved);
    assert.equal(validLaunch(saved, {sim: ['other']}).top, undefined);
    assert.deepEqual(validLaunch(saved, {lint: ['tb']}), {dev: true, target: 'lint', top: undefined});
    assert.equal(validLaunch(saved, {lint: [], synth: []}).target, undefined);
    assert.equal(validLaunch(saved, {sim: []}).top, 'tb'); // Manual top
});

test('each task receives only the settings it supports', () => {
    const settings = {dev: false, target: 'sim', top: 'tb', excludeMacros: true, setupOnly: true};
    assert.deepEqual(launchArgs(['lock'], settings), ['lock']);
    assert.deepEqual(launchArgs(['install'], settings), ['install', '--no-dev']);
    assert.deepEqual(launchArgs(['slang'], settings), ['slang', '--target', 'sim', 'tb', '--exclude-macros', '--no-dev']);
    assert.deepEqual(launchArgs(['rtl', 'sources'], {...settings, target: 'build'}, 'core'),
        ['rtl', 'sources', '--input', 'core', '--target', 'build', '--exclude-macros', '--no-dev']);
    assert.deepEqual(launchArgs(['xcelium', 'sim'], settings),
        ['xcelium', 'sim', '--target', 'sim', 'tb', '--setup-only', '--no-dev']);
    assert.deepEqual(launchArgs(['vcs', 'elab'], settings),
        ['vcs', 'elab', '--target', 'sim', 'tb', '--setup-only', '--no-dev']);
    assert.deepEqual(launchArgs(['xcelium', 'gui'], {dev: true, target: 'test'}),
        ['xcelium', 'gui', '--target', 'test', '--dev']);
});

test('history keeps ten unique recent searches and ignores unavailable remotes', () => {
    let history = [];
    for (let i = 0; i < 12; i++) { history = rememberSearch(history, 'ip' + i); }
    assert.equal(history.length, 10);
    assert.deepEqual(rememberSearch(history, 'ip9').slice(0, 4), ['ip9', 'ip11', 'ip10', 'ip8']);
    const picked = saved => packageSources(['office', 'archive'], saved).filter(c => c.picked).map(c => c.label);
    assert.deepEqual(picked(['office', 'removed']), ['office']);
    assert.deepEqual(picked(['', 'archive']), ['Local Cache', 'archive']);
    assert.deepEqual(picked(['removed']), ['Local Cache']);
});
