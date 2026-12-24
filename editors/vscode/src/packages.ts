import * as vscode from 'vscode';
import { Client } from './client';
import { artifactItems, Item } from './views';

const State = vscode.TreeItemCollapsibleState;

/** Each result branch keeps the source and lifetime of its original search. */
export function packageSource(
    client: Client, pattern: string, remote: string | undefined, signal: AbortSignal,
    log: vscode.OutputChannel, selected?: string,
) {
    function query(label: string, icon: string, load: () => Promise<Item[]>, ref?: string) {
        const item = new Item(label, icon, [], ref);
        item.collapsibleState = State.Collapsed;
        let pending: Promise<Item[]> | undefined;
        item.getChildren = () => {
            if (signal.aborted) { return []; }
            return pending ??= load().catch(error => {
                pending = undefined;
                if (signal.aborted) { return []; }
                const reason = error instanceof Error ? error.message : String(error);
                log.appendLine(reason);
                const row = new Item('Show Vectra Output', 'warning').onClick('vectra.log');
                row.description = reason.trim().split('\n').at(-1);
                row.tooltip = reason;
                return [row];
            });
        };
        return item;
    }

    function version(ref: string, ancestors: string[] = []): Item {
        const nested = ancestors.length > 0;
        const [name, revision] = ref.split('#');
        const label = nested ? name : name.slice(name.indexOf('/') + 1);
        const item = query(label, nested ? 'package' : 'tag', async () => {
            const result = await client.requirements(ref, remote, signal);
            item.tooltip = [result.ref, result.pkg_types.join(', ')].join('\n');
            const path = [...ancestors, result.ref];
            const children = [
                ...artifactItems(result.artifacts),
                ...result.requires.map(child => version(child, path)),
            ];
            return children.length ? children : [new Item('No published dependencies', 'info')];
        }, ref);
        item.contextValue = nested ? 'vectra.dependency' : 'vectra.version';
        item.tooltip = ref;
        if (revision) { item.description = revision.slice(0, 8); }
        if (ancestors.includes(ref)) {
            item.description = 'cycle';
            item.collapsibleState = State.None;
        } else if (!nested && ref === selected?.split('#')[0]) {
            item.description = 'selected';
            item.iconPath = new vscode.ThemeIcon('check');
        }
        return item;
    }

    const source = query(remote ?? 'Local Cache', remote ? 'cloud' : 'database', async () => {
        const groups = await client.versions(pattern, remote, signal);
        if (!groups.length) { return [new Item('No matching packages', 'info')]; }
        return groups.map(([name, refs]) => {
            const group = new Item(name, 'package', refs.map(ref => version(ref)));
            group.description = String(refs.length);
            if (groups.length === 1) { group.collapsibleState = State.Expanded; }
            return group;
        });
    });
    source.collapsibleState = State.Expanded;
    return source;
}
