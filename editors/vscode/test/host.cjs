// Run only in an empty, disposable Extension Development Host workspace.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const { join } = require('node:path');
const vscode = require('vscode');
const { Client } = require('../out/client');
const { inputTarget } = require('../out/pickers');
const { dependencyViews } = require('../out/dependencies');
const { dependencyItem, dependencyItems, recipeItems } = require('../out/views');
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
    const { targets } = await client.targets(signal);
    assert.deepEqual(targets, {synth: []});
    const vip = {
        targets: async (abort, input) => {
            assert.equal(abort, signal);
            assert.deepEqual(input, {name: 'lab.vip', dev: true});
            return {ref: 'lab.vip/1.0#aaa', targets: {verif: ['vip_tb']}};
        },
    };
    assert.equal(await inputTarget(vip, 'lab.vip/1.0#aaa', true, signal), 'verif');
    await assert.rejects(inputTarget(vip, 'lab.vip/1.0#old', true, signal), /Refresh the recipe/);
    const rows = recipeItems(file, ['sources.yaml'], rtl, {dev: true, target: 'synth'}, targets);
    const configRows = rows.find(item => item.label === 'Configuration').children;
    assert.deepEqual(configRows.map(item => item.command.command),
        ['vectra.target', 'vectra.top', 'vectra.dev', 'vectra.excludeMacros', 'vectra.generateOnly']);
    assert.equal(configRows[0].description, 'synth');
    assert.equal(configRows[2].description, 'On');
    assert.equal(dependencyItem(rtl.root).contextValue, 'vectra.root');
    const child = {...rtl.root, scope: 'runtime', artifacts: {model: ['board.sv']}, children: [rtl.root]};
    const [direct] = dependencyItems({key: 'direct', nodes: [child]},
        new Map([[child.ref, {kind: 'current', label: 'Up to date'}]]));
    assert.equal(direct.contextValue, 'vectra.rtlDependency');
    assert.match(direct.description, /Up to date/);
    assert.deepEqual(direct.children.map(item => item.label), ['Artifacts']);
    assert.equal(dependencyItem(child).children.length, 2);
    const commands = rows.find(item => item.label === 'Commands');
    const group = commands.children.find(item => item.label === 'RTL');
    for (const label of ['Xcelium', 'VCS']) {
        const simulator = group.children.find(item => item.label === label);
        assert.equal(simulator.collapsibleState, vscode.TreeItemCollapsibleState.Collapsed);
        assert.deepEqual(simulator.children.map(item => item.command.arguments), [
            ['RTL', label, 'Sim'], ['RTL', label, 'Elab'], ['RTL', label, 'GUI'],
        ]);
    }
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
    await checkTask(execute, ['Install inputs'], ['install', '--no-dev']);
    assert.ok(fs.existsSync(join(nested, '.vectra', 'inputs.yaml')));
    assert.ok(!fs.existsSync(join(root, '.vectra', 'inputs.yaml')));
    await execute('vectra.select', file);
    await checkTask(execute, ['Install inputs'], ['install', '--dev']);
    assert.ok(fs.existsSync(join(root, '.vectra', 'inputs.yaml')));
    fs.writeFileSync(join(root, 'lab_tb.sv'), 'module lab_tb; endmodule\n');
    fs.writeFileSync(join(root, 'sources.yaml'), [
        'filesets: {tb: [lab_tb.sv]}',
        'targets: {smoke: {filesets: [tb], tops: [lab_tb]}}',
    ].join('\n'));
    await execute('vectra.refresh');
    await execute('vectra.generateOnly');
    for (const [label, tool] of [['Xcelium', 'xcelium'], ['VCS', 'vcs']]) {
        await checkTask(execute, ['RTL', label, 'Sim'],
            [tool, 'sim', '--target', 'smoke', '--generate-only', '--dev']);
        const file = join(root, '.vectra', tool, 'smoke', 'lab_tb', 'edam.json');
        const edam = JSON.parse(fs.readFileSync(file, 'utf8'));
        assert.equal(edam.toplevel, 'lab_tb');
        assert.equal(edam.flow_options.tool, tool);
    }
    if (process.platform !== 'win32') {
        await checkStop(folder, root, vectra, env);
    }
    const consumer = join(root, 'lock-navigation');
    fs.mkdirSync(consumer);
    fs.writeFileSync(join(consumer, 'conanfile.py'), [
        'from vectra.api import PackageRecipe',
        'class Consumer(PackageRecipe):',
        '    name = "lab.consumer"',
        '    version = "1.0"',
        '    pkg_types = ("report",)',
        '    requires = "lab.catalog/1.10"',
    ].join('\n'));
    run(consumer, 'lock');
    const recipe = vscode.Uri.file(join(consumer, 'conanfile.py'));
    await execute('vectra.select', recipe);
    const tree = await new Client(folder, recipe).tree(false, signal);
    const flat = dependencyViews(tree.root).find(view => view.key === 'flat');
    const [row] = dependencyItems(flat);
    assert.match(row.ref, /^lab\.catalog\/1\.10#/);
    await execute('vectra.showInLock', row);
    const editor = vscode.window.activeTextEditor;
    assert.equal(editor.document.uri.fsPath, join(consumer, 'conan.lock'));
    assert.equal(editor.document.getText(editor.selection), row.ref);
    assert.equal(editor.document.isDirty, false);
    console.log('Vectra Extension Host smoke passed');
};

async function checkTask(execute, action, args) {
    const done = new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('Task timeout')), 20000);
        const listener = vscode.tasks.onDidEndTaskProcess(event => {
            if (event.execution.task.definition.type === 'vectra') {
                clearTimeout(timer);
                listener.dispose();
                resolve({code: event.exitCode, args: event.execution.task.definition.args});
            }
        });
    });
    await execute('vectra.run', ...action);
    assert.deepEqual(await done, {code: 0, args});
}

async function checkStop(folder, root, vectra, env) {
    const ready = join(root, 'xrun-started');
    const tool = join(root, 'xrun');
    fs.writeFileSync(tool, '#!/bin/sh\ntrap "exit 130" INT\ntouch "$READY"\nsleep 15\n', {mode: 0o700});
    const args = ['xcelium', 'elab', '--target', 'smoke'];
    const run = new vscode.ProcessExecution(vectra, args, {
        cwd: root, env: {CONAN_HOME: env.CONAN_HOME, READY: ready, PATH: root + ':' + env.PATH},
    });
    const task = new vscode.Task({type: 'vectra', cwd: root, args}, folder, 'test stop', 'Vectra', run);
    const execution = await vscode.tasks.executeTask(task);
    const stopped = new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error('Stop timeout')), 12000);
        const listener = vscode.tasks.onDidEndTaskProcess(event => {
            if (event.execution !== execution) { return; }
            clearTimeout(timeout);
            listener.dispose();
            resolve(event.exitCode);
        });
    });
    const timer = setInterval(() => {
        if (fs.existsSync(ready)) {
            clearInterval(timer);
            vscode.commands.executeCommand('vectra.stopSimulation');
        }
    }, 100);
    try {
        assert.equal(await stopped, 130);
        assert.ok(fs.existsSync(ready));
    } finally {
        clearInterval(timer);
    }
}
