const assert = require('node:assert/strict');
const test = require('node:test');
const { groupVersions, packageDetails, packagePattern, recipeActions, tools } = require('../out/model');

test('search accepts names and Conan version patterns, not switches', () => {
    assert.equal(packagePattern(' demo.cpu '), 'demo.cpu/*');
    assert.equal(packagePattern('demo.*/1.*'), 'demo.*/1.*');
    for (const bad of ['', '--remote', 'demo /1', 'a;b', 'demo.cpu/1#rev']) {
        assert.throws(() => packagePattern(bad));
    }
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
    const commands = (recipe, children = []) =>
        recipeActions({recipe, root: {children}}).map(a => a.args.join(' '));
    assert.deepEqual(commands('package', [{scope: 'tool', kind: 'soft-ip'}]), ['install', 'lock']);
    assert.deepEqual(commands('package', [{scope: 'build', kind: 'hard-macro'}]),
        ['install', 'lock', 'rtl sources']);
    assert.ok(commands('rtl').includes('xcelium sim'));
    assert.equal(packageDetails({scope:'dev', editable:true, repeated:true, options:{width:'32'}}),
        'dev · editable · shared · width=32');
});

test('explicit executables take precedence', () => {
    assert.deepEqual(tools('.', 'my vectra', 'my conan'), {vectra:'my vectra', conan:'my conan'});
});
