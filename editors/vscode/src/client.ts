import { execFile } from 'node:child_process';
import { dirname } from 'node:path';
import { promisify } from 'node:util';
import * as vscode from 'vscode';
import type { UpdateStatus } from './revisions';
import { newerVersion, recipeRevisions, revisionStatus, updatePattern } from './revisions';
import { isListings, isRemotes, isRequirements, isTargets, isTree } from './responses';
import { groupVersions, tools } from './model';

const exec = promisify(execFile);

export class Client {
    private readonly programs;
    private readonly env: Record<string, string>;
    private readonly globalArgs: string[];
    private readonly cwd: string;
    readonly remote: string;

    constructor(readonly folder: vscode.WorkspaceFolder, recipe?: vscode.Uri) {
        const config = vscode.workspace.getConfiguration('vectra', folder.uri);
        const home = config.get<string>('conanHome', '');
        this.env = home ? { CONAN_HOME: home } : {};
        this.remote = config.get<string>('remote', '');
        this.globalArgs = this.remote ? ['--remote', this.remote] : [];
        this.cwd = recipe ? dirname(recipe.fsPath) : folder.uri.fsPath;
        this.programs = tools(
            folder.uri.fsPath, config.get<string>('executable', ''), config.get<string>('conanExecutable', ''),
        );
    }

    private async read(program: string, args: string[], signal: AbortSignal): Promise<unknown> {
        const child = exec(program, args, {
            cwd: this.cwd,
            env: { ...process.env, ...this.env, NO_COLOR: '1', CONAN_NON_INTERACTIVE: '1' },
            timeout: 90000, maxBuffer: 32 * 1024 * 1024, signal,
        });
        child.child.stdin?.end();
        const { stdout } = await child;
        try {
            return JSON.parse(stdout);
        } catch {
            throw new Error('Invalid JSON from ' + program + '. Check the installed CLI version.');
        }
    }

    async tree(dev: boolean, signal: AbortSignal) {
        const args = [...this.globalArgs, 'tree', '--json'];
        if (dev) { args.push('--dev'); }
        const data = await this.read(this.programs.vectra, args, signal);
        if (!isTree(data)) {
            throw new Error('Expected a Vectra recipe tree. Check vectra tree --json.');
        }
        return data;
    }

    async targets(signal: AbortSignal, input?: { name: string; dev: boolean }) {
        const args = [...this.globalArgs, 'rtl', 'targets', '--json'];
        if (input) { args.push('--input', input.name, input.dev ? '--dev' : '--no-dev'); }
        const data = await this.read(this.programs.vectra, args, signal);
        if (!isTargets(data)) {
            throw new Error('Expected RTL declarations from vectra rtl targets --json.');
        }
        return data;
    }

    async remotes(signal: AbortSignal) {
        const remotes = await this.read(
            this.programs.conan, ['remote', 'list', '--format=json'], signal);
        if (!isRemotes(remotes)) { throw new Error('Expected a list of Conan remotes.'); }
        return remotes.filter(r => r.enabled).map(r => r.name);
    }

    private async list(pattern: string, remote: string | undefined, signal: AbortSignal) {
        const args = ['list', pattern, '--format=json'];
        if (remote) { args.push('--remote', remote); }
        const data = await this.read(this.programs.conan, args, signal);
        if (!isListings(data)) { throw new Error('Expected Conan package listings.'); }
        return data;
    }

    async versions(pattern: string, remote: string | undefined, signal: AbortSignal) {
        return groupVersions(await this.list(pattern, remote, signal));
    }

    async revisions(ref: string, remote: string | undefined, signal: AbortSignal) {
        return recipeRevisions(await this.list(ref + '#*', remote, signal), ref);
    }

    async updateStatus(ref: string, remote: string | undefined, signal: AbortSignal): Promise<UpdateStatus> {
        const versions = await this.list(updatePattern(ref), remote, signal);
        const newer = newerVersion(versions, ref);
        if (newer) { return {kind: 'available', label: '↑ ' + newer}; }
        const revisions = await this.revisions(ref.split('#')[0], remote, signal);
        return revisionStatus(ref, revisions);
    }

    async requirements(ref: string, remote: string | undefined, signal: AbortSignal) {
        const source = remote ? ['--remote', remote] : ['--no-remote'];
        const result = await this.read(
            this.programs.vectra, [...source, 'requirements', ref, '--json'], signal);
        if (!isRequirements(result)) {
            throw new Error('Expected published requirements for ' + ref);
        }
        return result;
    }

    async run(title: string, args: string[]) {
        const execution = new vscode.ProcessExecution(this.programs.vectra, [...this.globalArgs, ...args],
            { cwd: this.cwd, env: this.env });
        const task = new vscode.Task({ type: 'vectra', cwd: this.cwd, args }, this.folder, title, 'Vectra', execution);
        task.presentationOptions = { reveal: vscode.TaskRevealKind.Always, panel: vscode.TaskPanelKind.Dedicated };
        return vscode.tasks.executeTask(task);
    }
}
