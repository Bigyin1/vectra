import { existsSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';

export type Artifacts = Record<string, string[] | { directory: string }>;

export interface Dependency {
    ref: string;
    pkg_types: string[];
    scope: 'runtime' | 'build' | 'dev' | 'tool' | null;
    options: Record<string, string>;
    editable: boolean;
    repeated: boolean;
    artifacts: Artifacts;
    children: Dependency[];
}

export interface RecipeTree {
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

export interface PublishedRequirements {
    ref: string;
    requires: string[];
    pkg_types: string[];
    artifacts: Artifacts;
}

export function packageSources(remotes: string[]) {
    return [
        { label: 'Local Cache', remote: undefined, picked: true, description: 'Offline' },
        ...remotes.map(remote => ({ label: remote, remote, picked: false, description: 'Remote' })),
    ];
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
    return [node.scope, node.pkg_types.join(', '), node.editable && 'editable', node.repeated && 'shared', ...options]
        .filter(Boolean).join(' · ');
}

export type CommandEntry = { label: string; icon: string } & (
    { args: string[] } | { children: CommandEntry[] }
);

export function rtlInputs(tree: RecipeTree) {
    const names = new Set<string>();
    function visit(node: Dependency) {
        if (node.scope === 'tool') { return; }
        if (node.pkg_types.includes('rtl')) { names.add(node.ref.split('/')[0]); }
        node.children.forEach(visit);
    }
    tree.root.children.forEach(visit);
    return [...names];
}

export function recipeActions(tree?: RecipeTree): CommandEntry[] {
    const commands: CommandEntry[] = [
        { label: 'Install inputs', icon: 'cloud-download', args: ['install'] },
        { label: 'Refresh lockfile', icon: 'lock', args: ['lock'] },
    ];
    if (!tree) { return commands; }
    const isRtl = tree.root.pkg_types.includes('rtl');
    if (!isRtl && !rtlInputs(tree).length) {
        return commands;
    }
    const rtl: CommandEntry[] = [
        { label: 'Export file list', icon: 'list-ordered', args: ['rtl', 'sources'] },
    ];
    if (isRtl) {
        rtl.push(
            { label: 'Slang', icon: 'checklist', args: ['slang'] },
            {
                label: 'Xcelium', icon: 'circuit-board', children: [
                    { label: 'Sim', icon: 'play', args: ['xcelium', 'sim'] },
                    { label: 'Elab', icon: 'tools', args: ['xcelium', 'elab'] },
                    { label: 'GUI', icon: 'window', args: ['xcelium', 'gui'] },
                ],
            },
        );
    }
    commands.push({ label: 'RTL', icon: 'code', children: rtl });
    return commands;
}
