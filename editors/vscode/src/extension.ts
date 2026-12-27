import * as vscode from 'vscode';
import { Client } from './client';
import { dependencyViews, lockedReferenceOffset, referenceText } from './dependencies';
import type { CommandEntry, Launch, RecipeTree, Targets } from './model';
import {
    isSimulator, launchArgs, packagePattern, packageSources,
    recipeActions, rememberSearch, rtlDependencies, validLaunch,
} from './model';
import { inputTarget, searchPattern, selectLaunch } from './pickers';
import type { UpdateStatus } from './revisions';
import { checkUpdates, dependencyRefs } from './revisions';
import { packageSource } from './packages';
import { Item, Panel, dependencyItems, recipeItems } from './views';

const { workspace, window, commands } = vscode;
const ignore = '**/{.git,.venv,.vectra,.conan2,node_modules,dist,__pycache__}/**';
const choose = () => new Item('Select Recipe…', 'folder-opened').onClick('vectra.select');
const search = () => new Item('Search Packages…', 'search').onClick('vectra.search');
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

class Explorer {
    private readonly simulations = new Map<vscode.TaskExecution, number>();
    private readonly recipe: Panel;
    private readonly deps: Panel;
    private readonly packages: Panel;
    private readonly log = window.createOutputChannel('Vectra');
    private selected?: vscode.Uri;
    private tree?: RecipeTree;
    private dependencyMode = 'tree';
    private updatesResult?: { statuses: Map<string, UpdateStatus>; summary: string };
    private loading?: AbortController;
    private searching?: AbortController;
    private checking?: AbortController;
    private pendingSearch?: AbortController;
    private launch: Launch = { dev: false };
    private targets?: Targets;
    private files: string[] = [];

    constructor(private readonly context: vscode.ExtensionContext) {
        this.recipe = new Panel(context, 'recipe');
        this.deps = new Panel(context, 'dependencies');
        this.packages = new Panel(context, 'packages');
        this.packages.show([search()]);
        this.recipe.show([choose()]);
        const guarded = <T extends unknown[]>(handler: (...args: T) => Promise<unknown>) =>
            (...args: T) => handler(...args).catch((error: unknown) => window.showErrorMessage(message(error)));
        context.subscriptions.push(
            this.log,
            commands.registerCommand('vectra.select', guarded((uri?: vscode.Uri) => this.select(uri))),
            commands.registerCommand('vectra.stopSimulation', guarded(() => this.stopSimulation())),
            commands.registerCommand('vectra.refresh', guarded(() => this.refresh())),
            commands.registerCommand('vectra.updates', guarded(() => this.updates())),
            commands.registerCommand('vectra.dependencyView', guarded(() => this.chooseDependencyView())),
            commands.registerCommand('vectra.showInLock', guarded((item: Item) => this.showInLock(item))),
            commands.registerCommand('vectra.dev', guarded(() => this.configure('dev'))),
            commands.registerCommand('vectra.target', guarded(() => this.configure('target'))),
            commands.registerCommand('vectra.top', guarded(() => this.configure('top'))),
            commands.registerCommand('vectra.excludeMacros', guarded(() => this.configure('excludeMacros'))),
            commands.registerCommand('vectra.generateOnly', guarded(() => this.configure('generateOnly'))),
            commands.registerCommand('vectra.exportInput', guarded((item: Item) => this.run(['RTL', 'Export file list'], item.ref))),
            commands.registerCommand('vectra.search', guarded(() => this.search())),
            commands.registerCommand('vectra.versions', guarded((item: Item) => this.search(item.ref))),
            commands.registerCommand('vectra.copy', guarded((item: Item) => this.copy(item, 'full'))),
            commands.registerCommand('vectra.copyName', guarded((item: Item) => this.copy(item, 'name'))),
            commands.registerCommand('vectra.copyVersion', guarded((item: Item) => this.copy(item, 'version'))),
            commands.registerCommand('vectra.run', guarded((...args: unknown[]) =>
                this.run(args.filter((arg): arg is string => typeof arg === 'string')))),
            commands.registerCommand('vectra.log', () => { this.log.show(); }),
            workspace.onDidChangeConfiguration(event => {
                if (event.affectsConfiguration('vectra')) { this.background(this.refresh()); }
            }),
            workspace.onDidChangeWorkspaceFolders(() => { this.background(this.restore()); }),
            workspace.onDidSaveTextDocument(doc => {
                const recipe = this.selected;
                if (recipe && ['conanfile.py', 'conan.lock', 'sources.yaml', 'rtl/sources.yaml'].some(name =>
                    vscode.Uri.joinPath(recipe, '..', name).toString() === doc.uri.toString())) {
                    this.background(this.refresh());
                }
            }),
            vscode.tasks.onDidStartTaskProcess(({ execution, processId }) => {
                const { type, args } = execution.task.definition;
                if (type !== 'vectra' || execution.task.source !== 'Vectra' || !Array.isArray(args)) { return; }
                const tool: unknown = args[0];
                if (typeof tool === 'string' && isSimulator(tool) && !args.includes('--generate-only') && processId > 1) {
                    this.simulations.set(execution, processId);
                    this.background(commands.executeCommand('setContext', 'vectra.simulating', true));
                }
            }),
            vscode.tasks.onDidEndTaskProcess(event => {
                if (this.simulations.delete(event.execution) && !this.simulations.size) {
                    this.background(commands.executeCommand('setContext', 'vectra.simulating', false));
                }
                const { type, args, cwd } = event.execution.task.definition;
                if (type === 'vectra' && this.selected && Array.isArray(args) &&
                    (args[0] === 'lock' || args[0] === 'install') &&
                    cwd === vscode.Uri.joinPath(this.selected, '..').fsPath) {
                    this.background(this.refresh());
                }
            }),
            { dispose: () => { this.loading?.abort(); this.searching?.abort(); this.pendingSearch?.abort(); this.checking?.abort(); } },
        );
    }

    private background(task: PromiseLike<unknown>) {
        Promise.resolve(task).catch((error: unknown) => { this.log.appendLine(message(error)); });
    }

    async restore() {
        const saved = this.context.workspaceState.get<string>('recipe');
        const uri = saved ? vscode.Uri.parse(saved) : undefined;
        if (uri && workspace.getWorkspaceFolder(uri) && await exists(uri)) {
            return this.use(uri);
        }
        const recipes = await workspace.findFiles('**/conanfile.py', ignore, 2);
        await this.use(recipes.length === 1 ? recipes[0] : undefined);
    }

    private async select(uri?: vscode.Uri) {
        if (uri) {
            if (workspace.getWorkspaceFolder(uri) && uri.path.endsWith('/conanfile.py')) {
                await this.use(uri);
            }
            return;
        }
        const files = await workspace.findFiles('**/conanfile.py', ignore);
        if (!files.length) {
            return window.showInformationMessage('No conanfile.py found in the workspace.');
        }
        const choices = files.map(file => ({
            label: workspace.asRelativePath(file, true),
            description: file.toString() === this.selected?.toString() ? 'selected' : '',
            file,
        })).sort((a, b) => a.label.localeCompare(b.label));
        const picked = await window.showQuickPick(choices, { title: 'Select Vectra Recipe' });
        if (picked) { await this.use(picked.file); }
    }

    private async use(uri?: vscode.Uri) {
        this.loading?.abort();
        this.pendingSearch?.abort();
        this.selected = uri;
        this.dependencyMode = uri ? this.context.workspaceState.get('dependencies:' + uri.toString(), 'tree') : 'tree';
        this.launch = uri ? this.context.workspaceState.get<Launch>('launch:' + uri.toString(), { dev: false }) : {dev: false};
        this.searching?.abort();
        this.packages.show([search()]);
        this.packages.view.description = undefined;
        await this.context.workspaceState.update('recipe', uri?.toString());
        await this.refresh();
    }

    private client() {
        const folder = this.selected ? workspace.getWorkspaceFolder(this.selected) : workspace.workspaceFolders?.[0];
        if (!folder) { throw new Error('Open a workspace folder to use Vectra.'); }
        return new Client(folder, this.selected);
    }

    private failure(panel: Panel, error: unknown) {
        const text = message(error);
        this.log.appendLine(text);
        panel.show([new Item('Show Vectra Output', 'output').onClick('vectra.log')],
            text.split('\n').filter(Boolean).at(-1)?.slice(0, 250));
    }

    private async refresh() {
        this.loading?.abort();
        this.checking?.abort();
        const recipe = this.selected;
        this.tree = undefined;
        this.updatesResult = undefined;
        this.targets = undefined;
        this.files = [];
        this.deps.view.description = this.launch.dev ? 'Including dev' : 'Excluding dev';
        if (!recipe) {
            this.recipe.show([choose()]);
            this.deps.show([], 'Select a recipe to view dependencies.');
            return;
        }
        const { signal } = this.loading = new AbortController();
        this.recipe.show(recipeItems(recipe, []));
        this.deps.show([], 'Resolving dependencies…');
        const names = ['conan.lock', 'sources.yaml', 'rtl/sources.yaml', '.vectra/inputs.yaml'];
        const files = await Promise.all(names.map(name => exists(vscode.Uri.joinPath(recipe, '..', name))));
        if (signal.aborted) { return; }
        const present = names.filter((_, i) => files[i]);
        this.files = present;
        this.recipe.show(recipeItems(recipe, present));
        try {
            const client = this.client();
            const tree = await client.tree(this.launch.dev, signal);
            if (signal.aborted) { return; }
            const manifest = tree.output_manifest;
            if (manifest && !present.includes(manifest) && await exists(vscode.Uri.joinPath(recipe, '..', manifest))) {
                present.push(manifest);
            }
            if (signal.aborted) { return; }
            if (tree.root.pkg_types.includes('rtl')) {
                try {
                    const { targets } = await client.targets(signal);
                    if (signal.aborted) { return; }
                    this.targets = targets;
                    this.launch = validLaunch(this.launch, targets);
                } catch (error) {
                    if (signal.aborted) { return; }
                    this.log.appendLine(message(error));
                }
            }
            this.tree = tree;
            this.showDependencies(tree);
            this.renderRecipe();
        } catch (error) {
            if (!signal.aborted) { this.failure(this.deps, error); }
        }
    }

    private showDependencies(tree: RecipeTree) {
        const views = dependencyViews(tree.root);
        const view = views.find(row => row.key === this.dependencyMode) ?? views[0];
        const rows = dependencyItems(view, this.updatesResult?.statuses);
        this.deps.view.description = [
            view.key !== 'tree' && view.label + ' (' + String(rows.length) + ')',
            this.launch.dev ? 'Including dev' : 'Excluding dev', this.updatesResult?.summary,
        ].filter(Boolean).join(' · ');
        this.deps.show(rows, rows.length ? undefined : 'No dependencies.');
    }

    private async chooseDependencyView() {
        const tree = this.tree;
        if (!tree) { return window.showInformationMessage('Select a resolved recipe first.'); }
        const views = dependencyViews(tree.root);
        const active = views.find(view => view.key === this.dependencyMode) ?? views[0];
        const choices = views.map(view => ({
            label: view.label, key: view.key,
            description: [
                view.key.startsWith('type:') && 'Package type',
                view.key !== 'tree' && String(view.nodes.length), view === active && 'selected',
            ].filter(Boolean).join(' · '),
        }));
        const choice = await window.showQuickPick(choices, { title: 'Dependency View' });
        if (!choice || tree !== this.tree || !this.selected) { return; }
        this.dependencyMode = choice.key;
        this.showDependencies(tree);
        await this.context.workspaceState.update('dependencies:' + this.selected.toString(), choice.key);
    }

    private async copy(item: Item, part: 'name' | 'version' | 'full') {
        if (item.ref) { await vscode.env.clipboard.writeText(referenceText(item.ref, part)); }
    }

    private async showInLock(item: Item) {
        if (!this.selected || !item.ref) { return; }
        const lock = vscode.Uri.joinPath(this.selected, '..', 'conan.lock');
        if (!await exists(lock)) {
            return window.showInformationMessage('No conan.lock found for the selected recipe.');
        }
        const doc = await workspace.openTextDocument(lock);
        const start = lockedReferenceOffset(doc.getText(), item.ref);
        if (start === undefined) {
            return window.showInformationMessage('No exact entry for ' + item.ref + ' in conan.lock.');
        }
        const selection = new vscode.Range(doc.positionAt(start), doc.positionAt(start + item.ref.length));
        await window.showTextDocument(doc, { selection });
    }

    private async updates() {
        const tree = this.tree;
        if (!tree) { return window.showInformationMessage('Select a resolved recipe first.'); }
        const refs = dependencyRefs(tree.root);
        if (!refs.size) { return window.showInformationMessage('No published dependencies to check.'); }
        this.checking?.abort();
        const controller = this.checking = new AbortController();
        const { signal } = controller;
        const client = this.client();
        try {
            const choices = packageSources(await client.remotes(signal));
            if (signal.aborted) { return; }
            const source = choices.length === 1 ? choices[0] : await window.showQuickPick(choices, {
                title: 'Check Dependency Updates', placeHolder: 'Choose a cache or remote to check',
            });
            if (!source || signal.aborted) { return; }
            const results = await window.withProgress({
                location: vscode.ProgressLocation.Notification, cancellable: true,
                title: 'Vectra · Checking ' + source.label,
            }, async (progress, token) => {
                const cancel = token.onCancellationRequested(() => { controller.abort(); });
                try {
                    return await checkUpdates(refs, signal,
                        ref => client.updateStatus(ref, source.remote, signal),
                        ref => { progress.report({message: ref.split('#')[0], increment: 100 / refs.size}); },
                        reason => { this.log.appendLine(source.label + ' · ' + reason); });
                } finally { cancel.dispose(); }
            });
            if (signal.aborted) { return; }
            const counts = {available: 0, current: 0, unknown: 0, error: 0};
            for (const status of results.values()) { counts[status.kind]++; }
            const summary = [
                source.label,
                String(counts.available) + (counts.available === 1 ? ' update' : ' updates'),
                counts.unknown && String(counts.unknown) + ' unknown', counts.error && String(counts.error) + ' failed',
            ].filter(Boolean).join(' · ');
            this.updatesResult = { statuses: results, summary };
            this.showDependencies(tree);
        } catch (error) {
            if (!signal.aborted) { throw error; }
        }
    }

    private async search(ref?: string) {
        const recipe = this.selected;
        const state = this.context.workspaceState;
        const history = state.get<string[]>('search.history', []);
        const pattern = ref ? packagePattern(ref.split('/')[0]) : await searchPattern(history);
        if (!pattern || recipe !== this.selected) { return; }
        const client = this.client();
        const folderKey = 'search.sources:' + client.folder.uri.toString();
        this.pendingSearch?.abort();
        const pending = this.pendingSearch = new AbortController();
        const remotes = await client.remotes(pending.signal).catch((error: unknown) => {
            if (!pending.signal.aborted) { throw error; }
            return [];
        });
        if (pending.signal.aborted) { return; }
        const choices = packageSources(remotes, state.get<string[]>(folderKey));
        const picked = remotes.length ? await window.showQuickPick(choices, {
            title: 'Search ' + pattern, placeHolder: 'Choose one or more sources', canPickMany: true,
        }) : choices;
        if (!picked?.length || pending.signal.aborted) { return; }
        this.searching?.abort();
        this.pendingSearch = undefined;
        this.searching = pending;
        const selected = this.tree ? dependencyRefs(this.tree.root) : new Set<string>();
        if (ref) { selected.add(ref); }
        const sources = picked.map(({ remote }) =>
            packageSource(client, pattern, remote, pending.signal, this.log, selected));
        this.packages.view.description = pattern;
        this.packages.show(sources, remotes.length ? undefined : 'No enabled Conan remotes. Searching the local cache.');
        await Promise.all([
            state.update('search.history', rememberSearch(history, pattern)),
            state.update(folderKey, picked.map(choice => choice.remote ?? '')),
            commands.executeCommand('vectra.packages.focus'),
        ]);
    }

    private renderRecipe() {
        if (this.selected) {
            this.recipe.show(recipeItems(this.selected, this.files, this.tree, this.launch, this.targets));
        }
    }

    private async saveLaunch(next: Launch) {
        if (!this.selected) { return; }
        const devChanged = this.launch.dev !== next.dev;
        this.launch = next;
        const saved = this.context.workspaceState.update('launch:' + this.selected.toString(), next);
        if (devChanged) { await this.refresh(); }
        else { this.renderRecipe(); }
        await saved;
    }

    private async configure(field: 'target' | 'top' | 'dev' | 'excludeMacros' | 'generateOnly') {
        const recipe = this.selected;
        if (!recipe) { return this.select(); }
        if (field !== 'dev' && !this.tree?.root.pkg_types.includes('rtl') &&
            !(field === 'excludeMacros' && this.tree && rtlDependencies(this.tree).size)) {
            return window.showInformationMessage('Select a recipe that supports this RTL setting.');
        }
        if (field !== 'target' && field !== 'top') {
            return this.saveLaunch({ ...this.launch, [field]: !this.launch[field] });
        }
        const targets = this.targets;
        if (!targets) { throw new Error('Select an RTL recipe with a valid sources.yaml.'); }
        const next = await selectLaunch(this.launch, targets, field);
        if (next && recipe === this.selected && targets === this.targets) {
            await this.saveLaunch(next);
        }
    }

    private async stopSimulation() {
        if (!this.simulations.size) { return; }
        const choices = [...this.simulations.keys()].map(execution => ({
            execution, label: execution.task.name, description: String(execution.task.definition.cwd),
            detail: String(execution.task.definition.args),
        }));
        const choice = choices.length === 1 ? choices[0] :
            await window.showQuickPick(choices, { title: 'Stop simulation' });
        if (!choice) { return; }
        // The task may have finished while the picker was open.
        const pid = this.simulations.get(choice.execution);
        if (!pid) { return; }
        if (process.platform === 'win32') {
            choice.execution.terminate();
        } else {
            // Signal only the CLI. It owns the Make group and the shutdown timeout.
            process.kill(pid, 'SIGINT');
        }
    }

    private async run(path: string[], inputRef?: string) {
        if (!this.selected) { return this.select(); }
        const selected = this.selected;
        const tree = this.tree;
        const signal = this.loading?.signal;
        const title = 'Run in ' + workspace.asRelativePath(selected);
        const action = await chooseAction(recipeActions(tree), path, title);
        if (!action || !signal || signal.aborted) { return; }
        const client = this.client();
        const tool = action.args[0];
        let settings = this.launch;
        let input: string | undefined;
        if (tool === 'rtl' && tree && (inputRef || !tree.root.pkg_types.includes('rtl'))) {
            const choices = rtlDependencies(tree);
            input = inputRef?.split('/')[0] ?? await window.showQuickPick([...choices.keys()], { title: 'Choose an RTL input' });
            if (!input || signal.aborted) { return; }
            const ref = choices.get(input);
            if (!ref || (inputRef && ref !== inputRef)) { throw new Error('Refresh the dependency tree and select the input again.'); }
            try {
                const target = await inputTarget(client, ref, settings.dev, signal);
                if (!target || signal.aborted) { return; }
                settings = { ...settings, target };
            } catch (error) {
                if (signal.aborted) { return; }
                this.log.appendLine(message(error));
                throw error;
            }
        } else if (tool !== 'lock' && tool !== 'install') {
            const targets = this.targets;
            if (!targets) { throw new Error('Check sources.yaml and refresh the recipe. See Vectra Output.'); }
            if (!settings.target) {
                const next = await selectLaunch(settings, targets, 'target');
                if (!next || signal.aborted) { return; }
                settings = next;
                await this.saveLaunch(next);
            }
            if (isSimulator(tool) && !settings.top && settings.target && !targets[settings.target].length) {
                const next = await selectLaunch(settings, targets, 'top');
                if (!next?.top || signal.aborted) { return; }
                settings = next;
                await this.saveLaunch(next);
            }
        }
        const args = launchArgs(action.args, settings, input);
        if (tool === 'rtl') {
            const file = await window.showSaveDialog({
                defaultUri: vscode.Uri.joinPath(selected, '..', input ? input + '.f' : 'sources.f'),
                filters: { 'File list': ['f'] },
            });
            if (!file) { return; }
            args.push('-o', file.fsPath);
        }
        if (!signal.aborted && selected === this.selected) { await client.run(action.args.join(' '), args); }
    }
}

async function chooseAction(entries: CommandEntry[], path: string[], title: string) {
    // Tree clicks supply a complete path. The title button walks the same menu interactively.
    const interactive = !path.length;
    while (entries.length) {
        const selected = interactive
            ? await window.showQuickPick(entries, { title })
            : entries.find(entry => entry.label === path[0]);
        if (!selected || 'args' in selected) { return selected; }
        title += ' › ' + selected.label;
        entries = selected.children;
        path = path.slice(1);
    }
}

async function exists(uri: vscode.Uri) {
    try { return (await workspace.fs.stat(uri)).type !== vscode.FileType.Directory; }
    catch { return false; }
}

export async function activate(context: vscode.ExtensionContext) {
    if (workspace.isTrusted) { await new Explorer(context).restore(); }
}
