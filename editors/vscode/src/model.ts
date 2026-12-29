import { existsSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';

export type Artifacts = Record<string, string[] | { directory: string }>;

export interface Dependency {
    ref: string;
    pkg_types: string[];
    has_sources_yaml: boolean;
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

export function packageSources(remotes: string[], saved: string[] = []) {
    const available = saved.filter(source => !source || remotes.includes(source));
    return [
        { label: 'Local Cache', remote: undefined, picked: !available.length || available.includes(''), description: 'Offline' },
        ...remotes.map(remote => ({ label: remote, remote, picked: available.includes(remote), description: 'Remote' })),
    ];
}

export function listingError(source: string, error: unknown) {
    return new Error(source + ': ' + (typeof error === 'string' ? error : JSON.stringify(error)));
}

export function groupVersions(data: Record<string, Record<string, unknown>>) {
    const groups = new Map<string, string[]>();
    for (const [source, entries] of Object.entries(data)) {
        if (entries.error) {
            throw listingError(source, entries.error);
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

export function rtlDependencies(tree: RecipeTree) {
    const inputs = new Map<string, string>();
    function visit(node: Dependency) {
        if (node.scope === 'tool') { return; }
        if (node.has_sources_yaml) { inputs.set(node.ref.split('/')[0], node.ref); }
        node.children.forEach(visit);
    }
    tree.root.children.forEach(visit);
    return inputs;
}

const simulators = new Map([['xcelium', 'Xcelium'], ['vcs', 'VCS']]);

export function isSimulator(tool: string) { return simulators.has(tool); }

export function recipeActions(tree?: RecipeTree): CommandEntry[] {
    const commands: CommandEntry[] = [
        { label: 'Install inputs', icon: 'cloud-download', args: ['install'] },
        { label: 'Refresh lockfile', icon: 'lock', args: ['lock'] },
    ];
    if (!tree) { return commands; }
    const hasSources = tree.root.has_sources_yaml;
    if (!hasSources && !rtlDependencies(tree).size) {
        return commands;
    }
    const rtl: CommandEntry[] = [
        { label: 'Export file list', icon: 'list-ordered', args: ['rtl', 'sources'] },
    ];
    if (hasSources) {
        rtl.push({ label: 'Slang', icon: 'checklist', args: ['slang'] });
        for (const [tool, label] of simulators) {
            rtl.push({
                label, icon: 'circuit-board', children: [
                    { label: 'Sim', icon: 'play', args: [tool, 'sim'] },
                    { label: 'Elab', icon: 'tools', args: [tool, 'elab'] },
                    { label: 'GUI', icon: 'window', args: [tool, 'gui'] },
                ],
            });
        }
    }
    commands.push({ label: 'RTL', icon: 'code', children: rtl });
    return commands;
}

export type Targets = Record<string, string[]>;
export interface Launch {
    dev: boolean;
    target?: string;
    top?: string;
    excludeMacros?: boolean;
    setupOnly?: boolean;
}

export function validLaunch(saved: Launch, targets: Targets): Launch {
    const names = Object.keys(targets);
    const target = saved.target && names.includes(saved.target) ? saved.target :
        names.length === 1 ? names[0] : undefined;
    const tops = target ? targets[target] : [];
    const top = target === saved.target && saved.top && (!tops.length || tops.includes(saved.top))
        ? saved.top : undefined;
    return { ...saved, target, top };
}

export function launchArgs(command: string[], settings: Launch, input?: string): string[] {
    const [tool] = command;
    const args = [...command];
    if (tool === 'lock') { return args; }
    if (tool !== 'install') {
        if (input) { args.push('--input', input); }
        if (settings.target) { args.push('--target', settings.target); }
        if (!input && settings.top) { args.push(settings.top); }
        if (isSimulator(tool)) {
            if (settings.setupOnly) { args.push('--setup-only'); }
        } else if (settings.excludeMacros) { args.push('--exclude-macros'); }
    }
    args.push(settings.dev ? '--dev' : '--no-dev');
    return args;
}

export function rememberSearch(history: string[], pattern: string) {
    return [pattern, ...history.filter(value => value !== pattern)].slice(0, 10);
}
