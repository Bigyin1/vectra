import * as vscode from 'vscode';
import { Client } from './client';
import { CommandEntry, RecipeTree, packagePattern, recipeActions, rtlInputs } from './model';
import { Item, Panel, dependencyItem, packageItems, recipeItems } from './views';

const { workspace, window, commands } = vscode;
const ignore = '**/{.git,.venv,.vectra,.conan2,node_modules,dist,__pycache__}/**';
const choose = () => new Item('Select Recipe…', 'folder-opened').onClick('vectra.select');
const search = () => new Item('Search Packages…', 'search').onClick('vectra.search');
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

class Explorer {
    private readonly recipe: Panel;
    private readonly deps: Panel;
    private readonly packages: Panel;
    private readonly log = window.createOutputChannel('Vectra');
    private selected?: vscode.Uri;
    private tree?: RecipeTree;
    private loading?: AbortController;
    private searching?: AbortController;
    private dev: boolean;

    constructor(private readonly context: vscode.ExtensionContext) {
        this.recipe = new Panel(context, 'recipe');
        this.deps = new Panel(context, 'dependencies');
        this.packages = new Panel(context, 'packages');
        this.dev = context.workspaceState.get('dev', false);
        this.packages.show([search()]);
        this.recipe.show([choose()]);
        const register = <T extends unknown[]>(name: string, handler: (...args: T) => Promise<unknown>) =>
            commands.registerCommand('vectra.' + name, (...args: T) =>
                handler(...args).catch(error => window.showErrorMessage(message(error))));
        context.subscriptions.push(
            this.log,
            register('select', (uri?: vscode.Uri) => this.select(uri)),
            register('refresh', () => this.refresh()),
            register('dev', async () => {
                this.dev = !this.dev;
                await context.workspaceState.update('dev', this.dev);
                await this.refresh();
            }),
            register('search', () => this.search()),
            register('versions', (item: Item) => this.search(item.ref)),
            register('copy', async (item: Item) => {
                if (item.ref) { await vscode.env.clipboard.writeText(item.ref); }
            }),
            register('run', (...args: unknown[]) => this.run(args.filter((arg): arg is string => typeof arg === 'string'))),
            register('log', async () => this.log.show()),
            workspace.onDidChangeConfiguration(event => {
                if (event.affectsConfiguration('vectra')) { void this.refresh(); }
            }),
            workspace.onDidChangeWorkspaceFolders(() => void this.restore()),
            workspace.onDidSaveTextDocument(doc => {
                if (doc.uri.toString() === this.selected?.toString()) { void this.refresh(); }
            }),
            vscode.tasks.onDidEndTaskProcess(event => {
                const task = event.execution.task;
                if (task.definition.type === 'vectra' && this.selected &&
                    task.definition.cwd === vscode.Uri.joinPath(this.selected, '..').fsPath) {
                    void this.refresh();
                }
            }),
            { dispose: () => { this.loading?.abort(); this.searching?.abort(); } },
        );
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
        this.selected = uri;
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
        const recipe = this.selected;
        this.tree = undefined;
        this.deps.view.description = this.dev ? 'Including dev' : 'Excluding dev';
        if (!recipe) {
            this.recipe.show([choose()]);
            this.deps.show([], 'Select a recipe to view dependencies.');
            return;
        }
        const { signal } = this.loading = new AbortController();
        this.recipe.show(recipeItems(recipe, []));
        this.deps.show([], 'Resolving dependencies…');
        const names = ['conan.lock', 'sources.yaml', '.vectra/inputs.yaml'];
        const files = await Promise.all(names.map(name => exists(vscode.Uri.joinPath(recipe, '..', name))));
        if (signal.aborted) { return; }
        const present = names.filter((_, i) => files[i]);
        this.recipe.show(recipeItems(recipe, present));
        try {
            const tree = await this.client().tree(this.dev, signal);
            if (signal.aborted) { return; }
            const manifest = tree.output_manifest;
            if (manifest && !present.includes(manifest) && await exists(vscode.Uri.joinPath(recipe, '..', manifest))) {
                present.push(manifest);
            }
            if (signal.aborted) { return; }
            this.tree = tree;
            this.recipe.show(recipeItems(recipe, present, tree));
            const root = dependencyItem(tree.root);
            if (root.children.length) { root.collapsibleState = vscode.TreeItemCollapsibleState.Expanded; }
            this.deps.show([root]);
        } catch (error) {
            if (!signal.aborted) { this.failure(this.deps, error); }
        }
    }

    private async search(ref?: string) {
        const name = ref?.split('/')[0] ?? await window.showInputBox({
            title: 'Search Conan Packages', prompt: 'Package name or pattern, e.g. demo.* or demo.cpu/1.*',
            validateInput: text => {
                try { packagePattern(text); } catch (error) { return message(error); }
            },
        });
        if (!name) { return; }
        const pattern = packagePattern(name);
        const client = this.client();
        this.searching?.abort();
        const { signal } = this.searching = new AbortController();
        this.packages.view.description = pattern;
        this.packages.show([], 'Reading Conan remotes…');
        try {
            const remotes = await client.remotes(signal);
            if (signal.aborted) { return; }
            const choices = [{ label: 'Local Cache', remote: undefined as string | undefined },
                ...remotes.map(remote => ({ label: remote, remote }))];
            const picked = remotes.length ? await window.showQuickPick(choices, {
                title: 'Search ' + pattern, placeHolder: 'Choose a package source',
            }) : choices[0];
            if (signal.aborted) { return; }
            if (!picked) { this.packages.show([search()]); return; }
            this.packages.view.description = picked.label + ' · ' + pattern;
            this.packages.show([], 'Searching…');
            const groups = await client.versions(pattern, picked.remote, signal);
            if (signal.aborted) { return; }
            this.packages.show(packageItems(groups, ref), groups.length ? undefined : 'No matching packages.');
            await commands.executeCommand('vectra.packages.focus');
        } catch (error) {
            if (!signal.aborted) { this.failure(this.packages, error); }
        }
    }

    private async run(path: string[]) {
        if (!this.selected) { return this.select(); }
        const selected = this.selected;
        const tree = this.tree;
        const client = this.client();
        const title = 'Run in ' + workspace.asRelativePath(selected);
        const action = await chooseAction(recipeActions(tree), path, title);
        if (!action) { return; }
        const args = [...action.args];
        const tool = args[0];
        if (tool === 'rtl' && tree?.recipe === 'package') {
            const names = rtlInputs(tree);
            if (!names.length) { throw new Error('No direct inputs in this recipe.'); }
            const input = await window.showQuickPick(names, { title: 'Choose a direct RTL input' });
            if (!input) { return; }
            args.push('--input', input);
        }
        if (tool !== 'lock' && tool !== 'install') {
            const target = await window.showInputBox({ title: action.label, prompt: 'Target (empty for CLI default)' });
            if (target === undefined) { return; }
            if (target.trim()) { args.push('--target', target.trim()); }
        }
        if (tool === 'rtl') {
            const file = await window.showSaveDialog({
                defaultUri: vscode.Uri.joinPath(selected, '..', 'sources.f'),
                filters: { 'File list': ['f'] },
            });
            if (!file) { return; }
            args.push('-o', file.fsPath);
        }
        if (['install', 'rtl', 'slang'].includes(tool) && this.dev) { args.push('--dev'); }
        if (selected === this.selected) { await client.run(action.args.join(' '), args); }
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
