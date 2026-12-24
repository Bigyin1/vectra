const assert = require('node:assert/strict');
const test = require('node:test');
const { recipeRevisions, dependencyRefs, revisionStatus, latestRevision,
    newerVersion, updatePattern, checkUpdates } = require('../out/revisions');

test('newest revision is identified by its timestamp, not its hash or listing position', () => {
    const rows = recipeRevisions({ lab: { 'cpu/1.0': { revisions: {
        older: {timestamp: 1}, newest: {timestamp: 3}, middle: {timestamp: 2},
    } } } }, 'cpu/1.0');
    assert.deepEqual(rows.map(row => row.ref), ['cpu/1.0#newest', 'cpu/1.0#middle', 'cpu/1.0#older']);
    assert.equal(latestRevision(rows), rows[0]);
    assert.deepEqual(revisionStatus('cpu/1.0#older', rows), {kind: 'available', label: '↑ Revision newest'});
    assert.equal(revisionStatus('cpu/1.0#newest', rows).kind, 'current');
    assert.equal(revisionStatus('cpu/1.0#missing', rows).kind, 'unknown');
    assert.equal(revisionStatus('cpu/1.0#older', []).kind, 'unknown');
    assert.throws(() => recipeRevisions({lab: {error:'offline'}}, 'cpu/1.0'), /lab: offline/);
});

test('missing or tied timestamps do not imply an upgrade', () => {
    for (const timestamp of [undefined, 12]) {
        const rows = [{ref:'cpu/1#aaa', timestamp:12}, {ref:'cpu/1#bbb', timestamp}];
        assert.equal(latestRevision(rows), undefined);
        assert.equal(revisionStatus('cpu/1#bbb', rows).kind, 'unknown');
    }
});

test('Conan selects newer versions in the same namespace and empty ranges are normal', () => {
    const ref = 'cpu/1.0#deadbeef';
    assert.equal(updatePattern(ref), 'cpu/[>1.0]@');
    assert.equal(updatePattern('cpu/1.0@lab/stable#aaa'), 'cpu/[>1.0]@lab/stable');
    const result = {lab: {'cpu/1.2':{}, 'cpu/1.10':{}, 'cpu/2.0@lab/stable':{}}};
    assert.equal(newerVersion(result, ref), '1.10');
    assert.equal(newerVersion(result, 'cpu/1.0@lab/stable#aaa'), '2.0');
    assert.equal(newerVersion({lab:{error:"Recipe 'cpu/[>1.0]@' not found"}}, ref), undefined);
    assert.throws(() => newerVersion({lab:{error:'denied'}}, ref), /lab: denied/);
});

test('scan deduplicates shared dependencies, visits children of editables and isolates failures', async () => {
    const leaf = {ref:'sram/1#abc', children:[]};
    const root = {ref:'soc/1', children:[
        {ref:'cpu/1', editable:true, children:[leaf]},
        {ref:'other/1#def', children:[leaf]},
    ]};
    const refs = dependencyRefs(root);
    assert.deepEqual([...refs], ['sram/1#abc', 'other/1#def']);
    const errors = [];
    const result = await checkUpdates(refs, new AbortController().signal, async ref => {
        if (ref === leaf.ref) { throw new Error('offline'); }
        return {kind:'current', label:'Up to date'};
    }, () => {}, reason => errors.push(reason));
    assert.equal(result.get(leaf.ref).kind, 'error');
    assert.equal(result.get('other/1#def').kind, 'current');
    assert.match(errors[0], /sram.*offline/);
});

test('cancelled scans stop requesting more packages', async () => {
    const controller = new AbortController();
    const seen = [];
    await checkUpdates(new Set(['a','b','c','d']), controller.signal, async ref => {
        seen.push(ref);
        controller.abort();
        throw new Error('aborted');
    }, () => {}, assert.fail);
    assert.deepEqual(seen, ['a']);
});
