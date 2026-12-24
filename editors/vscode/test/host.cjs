// Run only in an empty, disposable Extension Development Host workspace.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const { join } = require('node:path');
const vscode = require('vscode');
const { Client } = require('../out/client');
const { dependencyItem, recipeItems } = require('../out/views');
const { packageSource } = require('../out/packages');

async function checkPackageSearch() {
    const controller = new AbortController();
    const calls = [];
    const errors = [];
    const artifacts = {
        library: ['/nfs/lib/cells.lib'],
        reports: ['a.txt', 'b.txt'],
        models: {directory: 'rtl'},
        optional: [],
    };
    const stub = {
        versions: async (pattern, remote) => {
            if (remote === 'unavailable') { throw new Error('offline'); }
            return [['lab.board', ['lab.board/1.0']]];
        },
        revisions: async ref => [
            {ref: ref + '#zzz', timestamp: 200},
            {ref: ref + '#aaa', timestamp: 100},
        ],
        requirements: async (ref, remote) => {
            calls.push([ref, remote]);
            return ref === 'lab.board/1.0#aaa'
                ? {ref: 'lab.board/1.0#aaa', pkg_types: ['pnr'], requires: ['lab.child/1.0#bbb'], artifacts}
                : {ref, pkg_types: ['rtl'], requires: [], artifacts: {}};
        },
    };
    const source = remote => packageSource(stub, 'lab.*/*', remote, controller.signal,
        {appendLine: text => errors.push(text)}, new Set(['lab.board/1.0#aaa']));
    const [failure] = await source('unavailable').getChildren();
    assert.equal(failure.command.command, 'vectra.log');
    assert.deepEqual(errors, ['offline']);
    const [group] = await source('office').getChildren();
    const [version] = group.children;
    assert.equal(calls.length, 0);
    const [latest, selected] = await version.getChildren();
    assert.equal(calls.length, 0);
    assert.equal(version.description, 'selected');
    assert.match(latest.description, /latest/);
    assert.match(selected.description, /selected/);
    assert.equal(selected.ref, 'lab.board/1.0#aaa');
    const [schema, child] = await selected.getChildren();
    assert.equal(schema.label, 'Artifacts');
    assert.match(selected.tooltip, /pnr/);
    const [library, reports, models, optional] = schema.children;
    assert.equal(library.description, 'external · /nfs/lib/cells.lib');
    assert.deepEqual((await reports.getChildren()).map(file => file.label), ['a.txt', 'b.txt']);
    assert.equal(calls.length, 1);
    assert.equal(models.description, 'rtl/');
    assert.equal(optional.description, 'No files');
    const dependency = dependencyItem({
        ref: selected.ref, scope: 'build', pkg_types: ['pnr'], artifacts, children: [], options: {},
    }, new Map([[selected.ref, {kind: 'available', label: '↑ 1.2'}]]));
    assert.equal(dependency.description, '↑ 1.2 · build · pnr');
    assert.equal(dependency.children[0].label, 'Artifacts');
    assert.equal(child.ref, 'lab.child/1.0#bbb');
    assert.equal((await child.getChildren())[0].label, 'No published dependencies');
    await selected.getChildren();
    assert.deepEqual(calls, [['lab.board/1.0#aaa', 'office'], ['lab.child/1.0#bbb', 'office']]);
    const [local] = await source(undefined).getChildren();
    const [, localRevision] = await local.children[0].getChildren();
    await localRevision.getChildren();
    assert.deepEqual(calls[2], ['lab.board/1.0#aaa', undefined]);
    controller.abort();
    assert.deepEqual(await source('office').getChildren(), []);
}

async function checkLocalRevisions(client, root, conan, env, signal) {
    const cwd = join(root, 'catalog');
    fs.mkdirSync(cwd);
    const lock = join(root, 'conan.lock');
    const before = fs.readFileSync(lock);
    function publishRecipe(version, kind) {
        fs.writeFileSync(join(cwd, 'conanfile.py'), [
            'from conan import ConanFile', 'class Example(ConanFile):',
            '    name = "lab.catalog"', '    version = "' + version + '"',
        ].join('\n'));
        fs.writeFileSync(join(cwd, 'conandata.yml'), JSON.stringify({
            requires: [], vectra: {payload: null, pkg_types: [kind]},
        }));
        execFileSync(conan, ['export', '.', '-vquiet'], {cwd, env});
    }
    publishRecipe('1.0', 'old');
    publishRecipe('1.0', 'new');
    const rows = await client.revisions('lab.catalog/1.0', undefined, signal);
    assert.equal(rows.length, 2);
    assert.equal((await client.updateStatus(rows[1].ref, undefined, signal)).kind, 'available');
    assert.equal((await client.updateStatus(rows[0].ref, undefined, signal)).kind, 'current');
    assert.deepEqual((await client.requirements(rows[1].ref, undefined, signal)).pkg_types, ['old']);
    publishRecipe('1.2', 'new');
    publishRecipe('1.10', 'new');
    publishRecipe('2.0-rc1', 'candidate');
    assert.equal((await client.updateStatus(rows[1].ref, undefined, signal)).label, '↑ 1.10');
    assert.deepEqual(fs.readFileSync(lock), before);
}

exports.run = async () => {
    const folder = vscode.workspace.workspaceFolders[0];
    const root = folder.uri.fsPath;
    assert.deepEqual(fs.readdirSync(root), [], 'Use a new empty directory for the host test');
    const config = vscode.workspace.getConfiguration('vectra');
    const vectra = config.get('executable') || 'vectra';
    const env = { ...process.env, CONAN_HOME: config.get('conanHome') || process.env.CONAN_HOME };
    const run = (cwd, ...args) => execFileSync(vectra, args, {cwd, env});
    const nested = join(root, 'reports and summaries');
    fs.mkdirSync(nested);
    run(root, 'rtl', 'init', 'lab.board');
    run(root, 'lock');
    fs.writeFileSync(join(nested, 'conanfile.py'), [
        'from vectra.api import PackageRecipe',
        'class Report(PackageRecipe):',
        '    pkg_types = ("report",)',
        '    name = "lab.board.reports.summary"',
        '    version = "2.0"',
        '    outputs = "deliverables.yml"',
    ].join('\n'));
    fs.writeFileSync(join(nested, 'deliverables.yml'), 'artifacts: {}\n');
    run(nested, 'lock');

    const extension = vscode.extensions.getExtension('bigyin1.vectra-hardware');
    assert.ok(extension);
    await extension.activate();
    const execute = vscode.commands.executeCommand;
    const signal = new AbortController().signal;
    const file = vscode.Uri.file(join(root, 'conanfile.py'));
    await execute('vectra.select', file);
    await execute('vectra.recipe.focus');
    await execute('vectra.dependencies.focus');
    await execute('vectra.dev');
    const client = new Client(folder, file);
    const rtl = await client.tree(false, signal);
    assert.deepEqual(rtl.root.pkg_types, ['rtl', 'soft-ip']);
    const commands = recipeItems(file, [], rtl).find(item => item.label === 'Commands');
    const group = commands.children.find(item => item.label === 'RTL');
    const xcelium = group.children.find(item => item.label === 'Xcelium');
    assert.equal(xcelium.collapsibleState, vscode.TreeItemCollapsibleState.Collapsed);
    assert.deepEqual(xcelium.children.map(item => item.command.arguments), [
        ['RTL', 'Xcelium', 'Sim'], ['RTL', 'Xcelium', 'Elab'], ['RTL', 'Xcelium', 'GUI'],
    ]);
    assert.ok(Array.isArray(await client.remotes(signal)));
    assert.ok(Array.isArray(await client.versions('lab.*/*', undefined, signal)));
    await execute('vectra.packages.focus');
    await checkPackageSearch();
    await checkLocalRevisions(client, root, config.get('conanExecutable') || 'conan', env, signal);

    const report = vscode.Uri.file(join(nested, 'conanfile.py'));
    await execute('vectra.select', report);
    const data = await new Client(folder, report).tree(false, signal);
    assert.deepEqual(data.root.pkg_types, ['report']);
    assert.equal(data.output_manifest, 'deliverables.yml');
    const done = new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('Task timeout')), 20000);
        const listener = vscode.tasks.onDidEndTaskProcess(event => {
            if (event.execution.task.definition.type === 'vectra') {
                clearTimeout(timer);
                listener.dispose();
                resolve(event.exitCode);
            }
        });
    });
    await execute('vectra.run', 'Install inputs');
    assert.equal(await done, 0);
    assert.ok(fs.existsSync(join(nested, '.vectra', 'inputs.yaml')));
    assert.ok(!fs.existsSync(join(root, '.vectra', 'inputs.yaml')));
    console.log('Vectra Extension Host smoke passed');
};
