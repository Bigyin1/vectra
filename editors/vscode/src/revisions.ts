import type { Dependency } from './model';
import { listingError } from './model';
import { record } from './responses';

export interface UpdateStatus {
    kind: 'available' | 'current' | 'unknown' | 'error';
    label: string;
}

export type Listings = Record<string, Record<string, unknown>>;
export type Revision = { ref: string; timestamp?: number };

export function recipeRevisions(data: Listings, ref: string): Revision[] {
    const rows: Revision[] = [];
    for (const [source, entries] of Object.entries(data)) {
        if (entries.error) { throw listingError(source, entries.error); }
        const entry = entries[ref];
        if (!record(entry) || !record(entry.revisions)) { continue; }
        for (const [id, info] of Object.entries(entry.revisions)) {
            const timestamp = record(info) && typeof info.timestamp === 'number' ? info.timestamp : undefined;
            rows.push({ ref: ref + '#' + id, timestamp });
        }
    }
    return rows.sort((a, b) => (b.timestamp ?? 0) - (a.timestamp ?? 0));
}

export function dependencyRefs(root: Dependency): Set<string> {
    const refs = new Set<string>();
    function visit(node: Dependency) {
        if (!node.editable) { refs.add(node.ref); }
        node.children.forEach(visit);
    }
    root.children.forEach(visit);
    return refs;
}

// Ask Conan to apply its own version range and prerelease rules.
export function updatePattern(ref: string): string {
    const [coordinate, channel] = ref.split('#')[0].split('@');
    const [name, version] = coordinate.split('/');
    return name + '/[>' + version + ']@' + (channel ?? '');
}

export function newerVersion(data: Listings, ref: string): string | undefined {
    const [coordinate, channel] = ref.split('#')[0].split('@');
    const name = coordinate.split('/')[0];
    for (const [source, entries] of Object.entries(data)) {
        // An empty range is returned as an error even for a successful list command.
        if (entries.error === "Recipe '" + updatePattern(ref) + "' not found") { continue; }
        if (entries.error) { throw listingError(source, entries.error); }
        // Conan lists matching references in ascending version order.
        const match = Object.keys(entries).reverse().find(candidate =>
            candidate.startsWith(name + '/') && candidate.split('@')[1] === channel);
        if (match) { return match.split('@')[0].split('/')[1]; }
    }
}

export function latestRevision(rows: Revision[]): Revision | undefined {
    if (rows.length <= 1) { return rows[0]; }
    if (rows.some(row => row.timestamp === undefined) || rows[0].timestamp === rows[1].timestamp) {
        return undefined;
    }
    return rows[0];
}

export function revisionStatus(ref: string, rows: Revision[]): UpdateStatus {
    if (!rows.length) { return {kind: 'unknown', label: 'Version not found'}; }
    const selected = rows.find(row => row.ref === ref);
    if (!selected) { return {kind: 'unknown', label: 'Revision not found'}; }
    const latest = latestRevision(rows);
    if (!latest) { return {kind: 'unknown', label: 'Revision order unknown'}; }
    if (latest === selected) { return {kind: 'current', label: 'Up to date'}; }
    return {kind: 'available', label: '↑ Revision ' + latest.ref.split('#')[1].slice(0, 8)};
}

export async function checkUpdates(
    refs: Set<string>, signal: AbortSignal, lookup: (ref: string) => Promise<UpdateStatus>,
    report: (ref: string) => void, log: (reason: string) => void,
): Promise<Map<string, UpdateStatus>> {
    const results = new Map<string, UpdateStatus>();
    const queue = refs.values();
    async function worker() {
        for (const ref of queue) {
            if (signal.aborted) { return; }
            try {
                results.set(ref, await lookup(ref));
            } catch (error) {
                if (signal.aborted) { return; }
                results.set(ref, {kind: 'error', label: 'Check failed'});
                log(ref + ': ' + String(error));
            }
            if (!signal.aborted) { report(ref); }
        }
    }
    await Promise.all([worker(), worker(), worker()]);
    return results;
}
