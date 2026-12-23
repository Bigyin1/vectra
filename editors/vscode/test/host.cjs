// Run only in an empty, disposable Extension Development Host workspace.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const { join } = require('node:path');
const vscode = require('vscode');
const { Client } = require('../out/client');
const { recipeItems } = require('../out/views');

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

    const report = vscode.Uri.file(join(nested, 'conanfile.py'));
    await execute('vectra.select', report);
    const data = await new Client(folder, report).tree(false, signal);
    assert.equal(data.recipe, 'package');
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
