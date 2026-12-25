import * as vscode from 'vscode';
import type { Revision } from './revisions';
import { latestRevision } from './revisions';
import type { Client } from './client';
import { artifactItems, Item } from './views';

const State = vscode.TreeItemCollapsibleState;

/** Each result branch keeps the source and lifetime of its original search. */
export function packageSource(
    client: Client, pattern: string, remote: string | undefined, signal: AbortSignal,
    log: vscode.OutputChannel, selected: ReadonlySet<string> = new Set(),
) {
    function query(label: string, icon: string, load: () => Promise<Item[]>, ref?: string) {
        const item = new Item(label, icon, [], ref);
        item.collapsibleState = State.Collapsed;
        let pending: Promise<Item[]> | undefined;
        item.getChildren = () => {
            if (signal.aborted) { return []; }
            return pending ??= load().catch((error: unknown) => {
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

    function details(ref: string, ancestors: string[], revision?: Revision, latest = false): Item {
        const [name, hash] = ref.split('#');
        const label = revision ? '#' + hash.slice(0, 8) : name;
        const item = query(label, revision ? 'git-commit' : 'package', async () => {
            const result = await client.requirements(ref, remote, signal);
            item.tooltip = [result.ref, result.pkg_types.join(', ')].join('\n');
            const path = [...ancestors, result.ref];
            const children = [
                ...artifactItems(result.artifacts),
                ...result.requires.map(child => details(child, path)),
            ];
            return children.length ? children : [new Item('No published dependencies', 'info')];
        }, ref);
        item.contextValue = 'vectra.dependency';
        item.tooltip = ref;
        if (revision) {
            const date = revision.timestamp === undefined ? '' : new Date(revision.timestamp * 1000).toLocaleString();
            item.description = [latest && 'latest', selected.has(ref) && 'selected', date].filter(Boolean).join(' · ');
        } else if (hash) {
            item.description = hash.slice(0, 8);
        }
        if (ancestors.includes(ref)) {
            item.description = 'cycle';
            item.collapsibleState = State.None;
        }
        return item;
    }

    const selectedVersions = new Set([...selected].map(ref => ref.split('#')[0]));
    function version(ref: string): Item {
        const item = query(ref.slice(ref.indexOf('/') + 1), 'tag', async () => {
            const rows = await client.revisions(ref, remote, signal);
            if (!rows.length) { return [new Item('No recipe revisions found', 'info')]; }
            const latest = latestRevision(rows);
            return rows.map(row => details(row.ref, [], row, row === latest));
        }, ref);
        item.contextValue = 'vectra.version';
        item.tooltip = ref;
        if (selectedVersions.has(ref)) {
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
