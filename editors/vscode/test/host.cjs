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
        requirements: async (ref, remote) => {
            calls.push([ref, remote]);
            return ref === 'lab.board/1.0'
                ? {ref: 'lab.board/1.0#aaa', types: ['pnr'], requires: ['lab.child/1.0#bbb'], artifacts}
                : {ref, types: ['rtl'], requires: [], artifacts: {}};
        },
    };
    const source = remote => packageSource(stub, 'lab.*/*', remote, controller.signal,
        {appendLine: text => errors.push(text)});
    const [failure] = await source('unavailable').getChildren();
    assert.equal(failure.command.command, 'vectra.log');
    assert.deepEqual(errors, ['offline']);
    const [group] = await source('office').getChildren();
    const [version] = group.children;
    assert.equal(calls.length, 0);
    const [schema, child] = await version.getChildren();
    assert.equal(schema.label, 'Artifacts');
    assert.match(version.tooltip, /pnr/);
    const [library, reports, models, optional] = schema.children;
    assert.equal(library.description, 'external · /nfs/lib/cells.lib');
    assert.deepEqual((await reports.getChildren()).map(file => file.label), ['a.txt', 'b.txt']);
    assert.equal(calls.length, 1);
    assert.equal(models.description, 'rtl/');
    assert.equal(optional.description, 'No files');
    const dependency = dependencyItem({ref: 'lab.board/1.0#aaa', types: ['pnr'], artifacts, children: [], options: {}});
    assert.equal(dependency.children[0].label, 'Artifacts');
    assert.equal(child.ref, 'lab.child/1.0#bbb');
    assert.equal((await child.getChildren())[0].label, 'No published dependencies');
    await version.getChildren();
    assert.deepEqual(calls, [['lab.board/1.0', 'office'], ['lab.child/1.0#bbb', 'office']]);
    const [local] = await source(undefined).getChildren();
    await local.children[0].getChildren();
    assert.deepEqual(calls[2], ['lab.board/1.0', undefined]);
    controller.abort();
    assert.deepEqual(await source('office').getChildren(), []);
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
        '    types = ("report",)',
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
    assert.equal(rtl.recipe, 'rtl');
    assert.deepEqual(rtl.root.types, ['rtl', 'soft-ip']);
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

    const report = vscode.Uri.file(join(nested, 'conanfile.py'));
    await execute('vectra.select', report);
    const data = await new Client(folder, report).tree(false, signal);
    assert.equal(data.recipe, 'package');
    assert.deepEqual(data.root.types, ['report']);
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
