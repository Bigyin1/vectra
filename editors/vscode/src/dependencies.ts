import type { Dependency } from './model';

export interface DependencyView {
    key: string;
    label: string;
    nodes: Dependency[];
}

export function dependencyViews(root: Dependency): DependencyView[] {
    // Visit direct edges first so a shared package keeps its direct scope.
    // The full subtree may be attached to a different occurrence.
    const unique = new Map<string, Dependency>();
    const queue = [...root.children];
    for (const node of queue) {
        const key = node.scope === 'tool' ? 'tool:' + node.ref : node.ref;
        if (!unique.has(key)) { unique.set(key, node); }
        for (const child of node.children) { queue.push(child); }
    }

    const flat = [...unique.values()].sort((a, b) => a.ref.localeCompare(b.ref));
    const types = new Map<string, Dependency[]>();
    for (const node of flat) {
        for (const type of node.pkg_types) {
            const group = types.get(type) ?? [];
            group.push(node);
            types.set(type, group);
        }
    }
    return [
        {key: 'tree', label: 'Full tree', nodes: [root]},
        {key: 'direct', label: 'Direct dependencies', nodes: root.children},
        {key: 'flat', label: 'Flat list', nodes: flat},
        ...[...types].sort(([a], [b]) => a.localeCompare(b)).map(([type, nodes]) => ({
            key: 'type:' + type, label: type, nodes,
        })),
    ];
}

export function lockedReferenceOffset(text: string, ref: string): number | undefined {
    // A native lock entry can include a timestamp after the exact recipe revision.
    for (const suffix of ['"', '%']) {
        const index = text.indexOf('"' + ref + suffix);
        if (index >= 0) { return index + 1; }
    }
}

export function referenceText(ref: string, part: 'full' | 'name' | 'version') {
    switch (part) {
        case 'name': return ref.split('/')[0];
        case 'version': return ref.split('#')[0];
        case 'full': return ref;
    }
}
