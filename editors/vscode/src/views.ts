import { isAbsolute } from 'node:path';
import * as vscode from 'vscode';
import type { UpdateStatus } from './revisions';
import { Artifacts, CommandEntry, Dependency, RecipeTree, packageDetails, recipeActions } from './model';

const State = vscode.TreeItemCollapsibleState;

export class Item extends vscode.TreeItem {
    constructor(label: string, icon: string, readonly children: Item[] = [], readonly ref?: string) {
        super(label, children.length ? State.Collapsed : State.None);
        this.iconPath = new vscode.ThemeIcon(icon);
    }

    getChildren(): Item[] | Promise<Item[]> { return this.children; }

    onClick(command: string, ...args: unknown[]) {
        this.command = { command, title: String(this.label), arguments: args };
        return this;
    }
}

export class Panel implements vscode.TreeDataProvider<Item> {
    private readonly changes = new vscode.EventEmitter<void>();
    readonly onDidChangeTreeData = this.changes.event;
    private items: Item[] = [];
    readonly view: vscode.TreeView<Item>;

    constructor(context: vscode.ExtensionContext, name: string) {
        this.view = vscode.window.createTreeView('vectra.' + name, { treeDataProvider: this });
        context.subscriptions.push(this.changes, this.view);
    }

    getTreeItem(item: Item) { return item; }
    getChildren(item?: Item) { return item ? item.getChildren() : this.items; }

    show(items: Item[], message?: string) {
        this.items = items;
        this.view.message = message;
        this.changes.fire();
    }
}

function artifactFile(path: string, role?: string) {
    const external = isAbsolute(path);
    const item = new Item(role ?? path, external ? 'link' : 'file');
    item.description = [external && 'external', role && path].filter(Boolean).join(' · ');
    item.tooltip = external ? 'External file\n' + path : 'Package file\nartifacts/' + path;
    return item;
}

export function artifactItems(artifacts: Artifacts = {}): Item[] {
    const roles = Object.entries(artifacts).map(([role, selection]) => {
        if (!Array.isArray(selection)) {
            const folder = new Item(role, 'folder');
            folder.description = selection.directory + '/';
            folder.tooltip = 'Package directory\nartifacts/' + folder.description;
            return folder;
        }
        if (selection.length === 1) { return artifactFile(selection[0], role); }
        const files = new Item(role, 'files');
        files.description = selection.length ? selection.length + ' files' : 'No files';
        if (selection.length) {
            files.collapsibleState = State.Collapsed;
            files.getChildren = () => selection.map(path => artifactFile(path));
        }
        return files;
    });
    if (!roles.length) { return []; }
    const group = new Item('Artifacts', 'archive', roles);
    group.description = String(roles.length);
    return [group];
}

export function dependencyItem(node: Dependency, statuses?: ReadonlyMap<string, UpdateStatus>): Item {
    const icon = node.editable ? 'edit' : node.repeated ? 'references' : 'package';
    const children = [...artifactItems(node.artifacts), ...node.children.map(child => dependencyItem(child, statuses))];
    const item = new Item(node.ref.split('#')[0], icon, children, node.ref);
    item.contextValue = 'vectra.dependency';
    const status = node.scope && !node.editable && statuses?.get(node.ref)?.label;
    item.description = [status, packageDetails(node)].filter(Boolean).join(' · ');
    item.tooltip = [node.ref, item.description, node.repeated && 'Subtree shown at its first occurrence']
        .filter(Boolean).join('\n');
    return item;
}

function commandItem(entry: CommandEntry, parents: string[]): Item {
    const path = [...parents, entry.label];
    if ('children' in entry) {
        const children = entry.children.map(child => commandItem(child, path));
        const group = new Item(entry.label, entry.icon, children);
        group.id = path.join('/');
        return group;
    }
    const item = new Item(entry.label, entry.icon).onClick('vectra.run', ...path);
    item.tooltip = 'vectra ' + entry.args.join(' ');
    return item;
}

export function recipeItems(recipe: vscode.Uri, files: string[], tree?: RecipeTree) {
    const relative = vscode.workspace.asRelativePath(recipe, true);
    const heading = new Item(tree?.root.ref ?? 'conanfile.py', 'file-code').onClick('vscode.open', recipe);
    heading.description = tree?.root.pkg_types.join(', ') || relative;
    heading.tooltip = recipe.fsPath;
    const items = [heading];
    if (tree) {
        items.push(new Item(relative, 'folder-opened').onClick('vectra.select'));
        for (const [key, value] of Object.entries(tree.root.options)) {
            const row = new Item(key, 'settings');
            row.description = value;
            items.push(row);
        }
    }
    for (const name of files) {
        const uri = vscode.Uri.joinPath(recipe, '..', name);
        items.push(new Item(name, name === 'conan.lock' ? 'lock' : 'file')
            .onClick('vscode.open', uri));
    }
    const actions = recipeActions(tree).map(entry => commandItem(entry, []));
    const commands = new Item('Commands', 'terminal', actions);
    commands.collapsibleState = State.Expanded;
    return [...items, commands];
}
