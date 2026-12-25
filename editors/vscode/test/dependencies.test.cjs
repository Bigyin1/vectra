const assert = require('node:assert/strict');
const test = require('node:test');
const {dependencyViews, lockedReferenceOffset, referenceText} = require('../out/dependencies');

test('flat lists keep direct scopes and traverse shared subtrees wherever Conan expanded them', () => {
    const leaf = {ref: 'leaf/2#d', pkg_types: ['cells'], scope: 'runtime', children: []};
    const shared = {ref: 'core/1#b', pkg_types: ['rtl', 'team.ip'], scope: 'runtime', children: [leaf]};
    const direct = {...shared, scope: 'build', repeated: true, children: []};
    const parent = {ref: 'board/1#a', pkg_types: ['rtl'], scope: 'runtime', children: [shared]};
    const root = {ref: 'top/1', pkg_types: ['report'], children: [parent, direct]};
    const views = Object.fromEntries(dependencyViews(root).map(v => [v.key, v.nodes]));
    assert.deepEqual(views.tree, [root]);
    assert.deepEqual(views.direct, [parent, direct]);
    assert.deepEqual(views.flat, [parent, direct, leaf]);
    assert.deepEqual(views['type:rtl'], [parent, direct]);
    assert.deepEqual(views['type:team.ip'], [direct]);
    assert.deepEqual(views['type:cells'], [leaf]);
    assert.equal(views['type:report'], undefined);
    assert.equal(shared.children[0], leaf);
});

test('different revisions and Conan tools remain distinct even under the same name', () => {
    const host = {ref: 'lib/1#abc', pkg_types: [], scope: 'build', children: []};
    const tool = {...host, scope: 'tool'};
    const other = {...host, ref: 'lib/1#def'};
    const views = dependencyViews({children: [host, tool, other]});
    assert.deepEqual(views.find(v => v.key === 'flat').nodes, [host, tool, other]);
    assert.equal(dependencyViews({children: []}).find(v => v.key === 'direct').nodes.length, 0);
});

test('lock navigation matches complete references with optional Conan timestamps', () => {
    const ref = 'core/1.0@team/test#abc';
    const lock = JSON.stringify({requires: ['other.' + ref, ref + '0', ref + '%12345.6', 'lib/2#f']});
    assert.equal(lockedReferenceOffset(lock, ref), lock.indexOf(ref + '%'));
    assert.equal(lockedReferenceOffset(lock, 'lib/2#f'), lock.indexOf('lib/2#f'));
    assert.equal(lockedReferenceOffset(lock, ref.slice(0, -1)), undefined);
    assert.equal(lockedReferenceOffset(lock, 'lib/2'), undefined);
    assert.equal(referenceText(ref, 'name'), 'core');
    assert.equal(referenceText(ref, 'version'), 'core/1.0@team/test');
    assert.equal(referenceText(ref, 'full'), ref);
});
