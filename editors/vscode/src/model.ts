import { existsSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';

export interface Dependency {
    ref: string;
    kind: string | null;
    scope: 'runtime' | 'build' | 'dev' | 'tool' | null;
    options: Record<string, string>;
    editable: boolean;
    repeated: boolean;
    children: Dependency[];
}

export interface RecipeTree {
    recipe: 'rtl' | 'package';
    output_manifest: string | null;
    root: Dependency;
}

export function tools(root: string, executable: string, conan: string) {
    const windows = process.platform === 'win32';
    const bin = join(root, '.venv', windows ? 'Scripts' : 'bin');
    const local = (folder: string, name: string) => {
        const path = join(folder, windows ? name + '.exe' : name);
        return existsSync(path) ? path : name;
    };
    const vectra = executable || local(bin, 'vectra');
    return { vectra, conan: conan || (isAbsolute(vectra) ? local(dirname(vectra), 'conan') : 'conan') };
}

export function packagePattern(text: string): string {
    const name = text.trim();
    if (!/^[\w*][\w.*+-]*(\/[\w*][\w.*+-]*)?$/.test(name)) {
        throw new Error('Enter a package name or a pattern such as demo.* or demo.cpu/1.*');
    }
    return name.includes('/') ? name : name + '/*';
}

export function groupVersions(data: Record<string, Record<string, unknown>>) {
    const groups = new Map<string, string[]>();
    for (const [source, entries] of Object.entries(data)) {
        if (entries.error) {
            throw new Error(source + ': ' + entries.error);
        }
        for (const ref of Object.keys(entries)) {
            const [name, version] = ref.split('/');
            if (!name || !version) {
                continue;
            }
            const list = groups.get(name) ?? [];
            list.push(ref);
            groups.set(name, list);
        }
    }
    for (const refs of groups.values()) {
        refs.sort((a, b) => b.localeCompare(a, 'en', { numeric: true }));
    }
    return [...groups].sort(([a], [b]) => a.localeCompare(b));
}

export function packageDetails(node: Dependency) {
    const options = Object.entries(node.options).map(([key, value]) => key + '=' + value);
    return [node.scope, node.kind, node.editable && 'editable', node.repeated && 'shared', ...options]
        .filter(Boolean).join(' · ');
}

export const actions = [
    { label: 'Install inputs', icon: 'cloud-download', args: ['install'] },
    { label: 'Refresh lockfile', icon: 'lock', args: ['lock'] },
    { label: 'Export RTL file list', icon: 'list-ordered', args: ['rtl', 'sources'] },
    { label: 'Run Slang', icon: 'checklist', args: ['slang'] },
    { label: 'Run Icarus', icon: 'play', args: ['icarus', 'run'] },
    { label: 'Simulate with Xcelium', icon: 'play', args: ['xcelium', 'sim'] },
    { label: 'Elaborate with Xcelium', icon: 'circuit-board', args: ['xcelium', 'elab'] },
    { label: 'Open Xcelium GUI', icon: 'window', args: ['xcelium', 'gui'] },
];

export function recipeActions(tree?: RecipeTree) {
    return actions.filter(({ args }) => {
        switch (args[0]) {
            case 'lock':
            case 'install': return true;
            case 'rtl': return tree?.recipe === 'rtl' || !!tree?.root.children.some(n => n.kind && n.scope !== 'tool');
            default: return tree?.recipe === 'rtl';
        }
    });
}
