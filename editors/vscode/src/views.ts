import * as vscode from 'vscode';
import { CommandEntry, Dependency, RecipeTree, packageDetails, recipeActions } from './model';

const State = vscode.TreeItemCollapsibleState;

export class Item extends vscode.TreeItem {
    constructor(label: string, icon: string, readonly children: Item[] = [], readonly ref?: string) {
        super(label, children.length ? State.Collapsed : State.None);
        this.iconPath = new vscode.ThemeIcon(icon);
    }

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
    getChildren(item?: Item) { return item ? item.children : this.items; }

    show(items: Item[], message?: string) {
        this.items = items;
        this.view.message = message;
        this.changes.fire();
    }
}

export function dependencyItem(node: Dependency): Item {
    const icon = node.editable ? 'edit' : node.repeated ? 'references' : 'package';
    const item = new Item(node.ref.split('#')[0], icon, node.children.map(dependencyItem), node.ref);
    item.contextValue = 'vectra.dependency';
    item.description = packageDetails(node);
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
    heading.description = tree?.root.kind || tree?.recipe || relative;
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

export function packageItems(groups: [string, string[]][], selected?: string) {
    return groups.map(([name, refs]) => {
        const versions = refs.map(ref => {
            const item = new Item(ref.slice(name.length + 1), 'tag', [], ref);
            item.contextValue = 'vectra.version';
            item.tooltip = ref;
            if (ref === selected?.split('#')[0]) {
                item.description = 'selected';
                item.iconPath = new vscode.ThemeIcon('check');
            }
            return item;
        });
        const group = new Item(name, 'package', versions);
        group.description = String(versions.length);
        if (groups.length === 1) { group.collapsibleState = State.Expanded; }
        return group;
    });
}
