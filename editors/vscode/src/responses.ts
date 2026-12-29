import type { Artifacts, Dependency, PublishedRequirements, RecipeTree, Targets } from './model';
import type { Listings } from './revisions';

export function record(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function strings(value: unknown): value is string[] {
    return Array.isArray(value) && value.every(item => typeof item === 'string');
}

function artifacts(value: unknown): value is Artifacts {
    return record(value) && Object.values(value).every(role =>
        strings(role) || (record(role) && typeof role.directory === 'string'));
}

function dependency(value: unknown): value is Dependency {
    return record(value) && typeof value.ref === 'string' && strings(value.pkg_types) &&
        typeof value.has_sources_yaml === 'boolean' &&
        (value.scope === null || value.scope === 'runtime' || value.scope === 'build' ||
            value.scope === 'dev' || value.scope === 'tool') &&
        typeof value.editable === 'boolean' && typeof value.repeated === 'boolean' &&
        record(value.options) && strings(Object.values(value.options)) && artifacts(value.artifacts) &&
        Array.isArray(value.children) && value.children.every(dependency);
}

export function isTree(value: unknown): value is RecipeTree {
    return record(value) && (value.output_manifest === null || typeof value.output_manifest === 'string') &&
        dependency(value.root);
}

export function isRequirements(value: unknown): value is PublishedRequirements {
    return record(value) && typeof value.ref === 'string' && strings(value.pkg_types) &&
        strings(value.requires) && artifacts(value.artifacts);
}

export function isTargets(value: unknown): value is {ref: string; targets: Targets} {
    return record(value) && typeof value.ref === 'string' &&
        record(value.targets) && Object.values(value.targets).every(strings);
}

export function isRemotes(value: unknown): value is {name: string; enabled: boolean}[] {
    return Array.isArray(value) && value.every(remote =>
        record(remote) && typeof remote.name === 'string' && typeof remote.enabled === 'boolean');
}

export function isListings(value: unknown): value is Listings {
    return record(value) && Object.values(value).every(record);
}
