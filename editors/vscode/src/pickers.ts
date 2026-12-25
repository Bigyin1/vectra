import * as vscode from 'vscode';
import type { Client } from './client';
import type { Launch, Targets } from './model';
import { validLaunch, packagePattern } from './model';

const { window } = vscode;

export async function chooseTarget(targets: Targets, current?: string, input?: string) {
    const choices = Object.entries(targets).map(([label, tops]) => ({
        label, description: [label === current && 'selected', tops.join(', ')].filter(Boolean).join(' · '),
    }));
    if (choices.length === 1) { return choices[0].label; }
    const selected = await window.showQuickPick(choices, {
        title: input ? 'RTL target for ' + input : 'Choose RTL target',
        matchOnDescription: true,
    });
    return selected?.label;
}

export async function chooseTop(target: string, tops: string[], current?: string) {
    if (!tops.length) {
        return window.showInputBox({
            title: 'Top for ' + target, value: current,
            prompt: 'No tops declared. Enter a module name or leave empty to use the tool default.',
            validateInput: text => text && !/^[a-zA-Z_][a-zA-Z_0-9]*$/.test(text) ? 'Enter a module name' : undefined,
        });
    }
    const choices = ['', ...tops].map(name => ({
        name, label: name || 'All declared tops', description: name === (current ?? '') ? 'selected' : '',
    }));
    return (await window.showQuickPick(choices, { title: 'Choose top for ' + target }))?.name;
}

export async function inputTarget(client: Client, ref: string, dev: boolean, signal: AbortSignal) {
    const name = ref.split('/')[0];
    const data = await window.withProgress({
        location: vscode.ProgressLocation.Window, title: 'Resolving RTL targets for ' + name,
    }, () => client.targets(signal, { name, dev }));
    if (signal.aborted) { return; }
    if (data.ref !== ref) {
        throw new Error('The selected RTL dependency changed. Refresh the recipe and select it again.');
    }
    return chooseTarget(data.targets, undefined, name);
}

export async function selectLaunch(
    settings: Launch, targets: Targets, field: 'target' | 'top',
): Promise<Launch | undefined> {
    const name = field === 'target' || !settings.target
        ? await chooseTarget(targets, settings.target) : settings.target;
    if (!name) { return; }
    const next = validLaunch({ ...settings, target: name,
        top: name === settings.target ? settings.top : undefined }, targets);
    if (field === 'top') {
        const top = await chooseTop(name, targets[name], next.top);
        if (top === undefined) { return; }
        next.top = top || undefined;
    }
    return next;
}

export function searchPattern(history: string[]): Promise<string | undefined> {
    return new Promise(resolve => {
        const picker = window.createQuickPick();
        const title = 'Search Conan Packages';
        picker.title = title;
        picker.placeholder = 'Package name or pattern, e.g. demo.* or demo.cpu/1.*';
        const recent = history.map(label => ({ label, description: 'Recent' }));
        picker.items = recent;
        picker.onDidChangeValue(value => {
            picker.title = title;
            const query = value.trim();
            picker.items = query ? [{ label: query, alwaysShow: true }, ...recent.filter(row => row.label !== query)] : recent;
            picker.activeItems = picker.items.slice(0, 1);
        });
        picker.onDidAccept(() => {
            const text = picker.selectedItems[0]?.label ?? picker.value;
            try {
                resolve(packagePattern(text));
                picker.hide();
            } catch (error) {
                picker.title = error instanceof Error ? error.message : String(error);
            }
        });
        picker.onDidHide(() => { resolve(undefined); picker.dispose(); });
        picker.show();
    });
}
