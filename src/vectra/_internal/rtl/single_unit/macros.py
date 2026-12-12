"""Find potential cross-file macro effects with the Slang lexer."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ...log_sections import source_location
from ..syntax import buffer_text

if TYPE_CHECKING:
    from pyslang import BufferID, SourceLocation, SourceManager
    from pyslang.parsing import Token
    from pyslang.syntax import SyntaxNode

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs


class _DirectiveKind(Enum):
    DEFINE = "define"
    UNDEF = "undef"
    UNDEFINE_ALL = "undefineall"
    IFDEF = "ifdef"
    IFNDEF = "ifndef"
    ELSIF = "elsif"
    ELSE = "else"
    ENDIF = "endif"
    INCLUDE = "include"
    READ = "read"
    STATE = "state"


_RAW_DIRECTIVES = {
    kind.value: kind
    for kind in _DirectiveKind
    if kind not in {_DirectiveKind.READ, _DirectiveKind.STATE}
}
_OPEN_CONDITIONS = {_DirectiveKind.IFDEF, _DirectiveKind.IFNDEF}
_CONDITIONS = _OPEN_CONDITIONS | {_DirectiveKind.ELSIF}
_BRANCHES = _CONDITIONS | {_DirectiveKind.ELSE, _DirectiveKind.ENDIF}
_SYMBOL_DIRECTIVES = _CONDITIONS | {_DirectiveKind.UNDEF}
_READS = _CONDITIONS | {_DirectiveKind.READ}
_WRITES = {_DirectiveKind.DEFINE, _DirectiveKind.UNDEF}
_BUILT_INS = {"__FILE__", "__LINE__"}
_STATE_DIRECTIVES = {
    "accelerate",
    "begin_keywords",
    "celldefine",
    "default_decay_time",
    "default_nettype",
    "default_trireg_strength",
    "delay_mode_distributed",
    "delay_mode_path",
    "delay_mode_unit",
    "delay_mode_zero",
    "disable_portfaults",
    "enable_portfaults",
    "end_keywords",
    "endcelldefine",
    "endprotect",
    "endprotected",
    "line",
    "noaccelerate",
    "nosuppress_faults",
    "nounconnected_drive",
    "pragma",
    "protect",
    "protected",
    "resetall",
    "suppress_faults",
    "timescale",
    "unconnected_drive",
    "uselib",
}


_STATE_TOKENS = frozenset("`" + name for name in _STATE_DIRECTIVES | {"undefineall"})


def _state_tokens(node: object) -> Iterator[Token]:
    from pyslang.parsing import Token, TriviaKind

    if not isinstance(node, Token):
        return
    for item in node.trivia:
        if item.kind == TriviaKind.Directive:
            directive = item.syntax().getFirstToken()
            if directive.rawText in _STATE_TOKENS:
                yield directive


def _directive_buffers(compiled: CompiledInputs) -> set[BufferID]:
    """Filter Slang's loaded inputs before visiting the active syntax."""
    from pyslang import BufferKind

    manager = compiled.driver.sourceManager
    candidates = set()
    for buffer in compiled.buffers:
        if manager.getBufferKind(buffer) not in {BufferKind.DesignFile, BufferKind.IncludeFile}:
            continue
        text = buffer_text(manager, buffer)
        if "`" in text and any(token in text for token in _STATE_TOKENS):
            candidates.add(buffer)
    return candidates


def _boundary_tokens(root: SyntaxNode) -> Iterator[Token]:
    """Directives between declarations attach to the next declaration or EOF."""
    from pyslang.syntax import CompilationUnitSyntax

    if isinstance(root, CompilationUnitSyntax):
        for member in root.members:
            yield member.getFirstToken()
        yield root.endOfFile


def _active_directives(compiled: CompiledInputs) -> list[Token]:
    pending = _directive_buffers(compiled)
    directives: list[Token] = []
    for tree in compiled.model.getSyntaxTrees():
        if tree.isLibraryUnit or not pending:
            continue
        found = [d for token in _boundary_tokens(tree.root) for d in _state_tokens(token)]
        # One directive already pins the entire file. Slang assigns each
        # textual inclusion a separate source buffer.
        pending.difference_update(d.location.buffer for d in found)
        if pending:
            # A directive can also appear inside a declaration.
            tree.root.visit(lambda node: directives.extend(_state_tokens(node)))
        else:
            directives.extend(found)
    return directives


def active_barriers(compiled: CompiledInputs) -> frozenset[Path]:
    """Find primary inputs that change compilation-unit state, including via headers."""
    return frozenset(
        location.owner
        for directive in _active_directives(compiled)
        if (location := compiled.location(directive.location))
    )


@dataclass(frozen=True)
class MacroLocation:
    """A physical directive and the input file responsible for it."""

    owner: Path
    path: Path
    line: int
    conditional: bool = False
    required: bool = False
    expansion: tuple[str, ...] = ()

    def describe(self) -> str:
        position = source_location(self.path, self.line)
        if self.expansion:
            return f"{position} (expanded through {' -> '.join(self.expansion)})"
        return position


@dataclass(frozen=True)
class MacroWrite:
    location: MacroLocation
    unconditional: bool
    is_define: bool


@dataclass(frozen=True)
class MacroInventory:
    writes: dict[str, tuple[MacroWrite, ...]]
    reads: dict[str, tuple[MacroLocation, ...]]
    barriers: frozenset[Path]
    unknown_effects: tuple[MacroLocation, ...]
    shared_defines: frozenset[str]


@dataclass(frozen=True)
class _Directive:
    kind: _DirectiveKind
    location: SourceLocation
    names: tuple[str, ...] = ()
    body_reads: tuple[str, ...] = ()
    include: str | None = None
    system_include: bool = False
    opaque: bool = False
    simple_condition: bool = False
    alias: str | None = None


@dataclass(frozen=True)
class _FileDirectives:
    directives: tuple[_Directive, ...]
    guard: str | None


@dataclass(frozen=True)
class _LocatedDirective:
    directive: _Directive
    location: MacroLocation


def _identifier(token: Token) -> bool:
    from pyslang.parsing import TokenKind

    return bool(token.kind == TokenKind.Identifier or token.kind.name.endswith("Keyword"))


def _logical_line(tokens: tuple[Token, ...], start: int) -> int:
    from pyslang.parsing import TokenKind

    end = start
    continued = False
    while end < len(tokens) and (continued or tokens[end].isOnSameLine):
        continued = tokens[end].kind == TokenKind.LineContinuation
        end += 1
    return end


def _operand_end(tokens: tuple[Token, ...], start: int) -> int:
    """End of a directive's single name or parenthesized expression."""
    from pyslang.parsing import TokenKind

    if start >= len(tokens) or not tokens[start].isOnSameLine:
        return start
    if tokens[start].kind != TokenKind.OpenParenthesis:
        return start + 1
    depth = 1
    for end in range(start + 1, _logical_line(tokens, start + 1)):
        depth += tokens[end].kind == TokenKind.OpenParenthesis
        depth -= tokens[end].kind == TokenKind.CloseParenthesis
        if depth == 0:
            return end + 1
    return start


def _read_include(tokens: tuple[Token, ...], start: int) -> tuple[str | None, bool, int]:
    from pyslang.parsing import TokenKind

    end = _operand_end(tokens, start)
    if start == end:
        return None, False, end
    operand = tokens[start]
    if operand.kind == TokenKind.StringLiteral:
        return operand.valueText, False, end
    if operand.kind == TokenKind.LessThan:
        for index in range(start + 1, _logical_line(tokens, start + 1)):
            if tokens[index].kind == TokenKind.GreaterThan:
                name = "".join(token.rawText for token in tokens[start + 1 : index])
                return name or None, True, index + 1
    # Leave a macro-valued operand visible to the inventory as an ordinary read.
    return None, False, start


def _define(tokens: tuple[Token, ...], index: int, end: int) -> _Directive:
    from pyslang.parsing import TokenKind

    name, *body = tokens[index + 1 : end] or (tokens[index],)
    macros = [token.rawText[1:] for token in body if token.kind == TokenKind.Directive]
    reads = tuple(name for name in macros if name not in _BUILT_INS)
    opaque = any(name in _STATE_DIRECTIVES or name in _RAW_DIRECTIVES for name in reads)
    return _Directive(
        _DirectiveKind.DEFINE,
        tokens[index].location,
        (name.rawText,) if _identifier(name) else (),
        reads,
        opaque=opaque,
        alias=reads[0] if len(body) == len(reads) == 1 and not opaque else None,
    )


def _read_directive(tokens: tuple[Token, ...], index: int) -> tuple[_Directive, int]:
    token = tokens[index]
    name = token.rawText[1:]
    kind = _RAW_DIRECTIVES.get(name)
    start = index + 1
    if kind == _DirectiveKind.DEFINE:
        end = _logical_line(tokens, start)
        return _define(tokens, index, end), end
    if kind == _DirectiveKind.INCLUDE:
        include, system, end = _read_include(tokens, start)
        return _Directive(kind, token.location, include=include, system_include=system), end
    if kind is not None and kind in _SYMBOL_DIRECTIVES:
        end = _operand_end(tokens, start)
        names = tuple(item.rawText for item in tokens[start:end] if _identifier(item))
        simple = end == start + 1 and len(names) == 1
        return _Directive(kind, token.location, names, simple_condition=simple), end
    if kind is None and name not in _STATE_DIRECTIVES:
        return _Directive(_DirectiveKind.READ, token.location, (name,)), start
    return _Directive(kind or _DirectiveKind.STATE, token.location), start


def _directives(tokens: tuple[Token, ...]) -> Iterator[_Directive]:
    from pyslang.parsing import TokenKind

    index = 0
    while index < len(tokens):
        if tokens[index].kind != TokenKind.Directive:
            index += 1
            continue
        directive, index = _read_directive(tokens, index)
        yield directive


def _whole_file_guard(directives: tuple[_Directive, ...], tokens: tuple[Token, ...]) -> str | None:
    if len(directives) < 3:  # noqa: PLR2004 - Opening, definition, and closing directives.
        return None
    first, define, *body, last = directives
    if (first.kind, define.kind, last.kind) != (
        _DirectiveKind.IFNDEF,
        _DirectiveKind.DEFINE,
        _DirectiveKind.ENDIF,
    ):
        return None
    if first.location != tokens[0].location or last.location != tokens[-1].location:
        return None
    if not first.simple_condition or define.names != first.names:
        return None
    return first.names[0] if _single_guard_branch(body) else None


def _single_guard_branch(body: list[_Directive]) -> bool:
    # The outer guard must enclose all non-trivial content of the file.
    depth = 1
    for directive in body:
        depth += directive.kind in _OPEN_CONDITIONS
        depth -= directive.kind == _DirectiveKind.ENDIF
        if depth == 0 or (
            depth == 1 and directive.kind in {_DirectiveKind.ELSE, _DirectiveKind.ELSIF}
        ):
            return False
    return depth == 1


class _DirectiveIndex:
    def __init__(self, incdirs: tuple[Path, ...]) -> None:
        from pyslang import SourceLibrary, SourceManager

        manager = SourceManager()
        for directory in incdirs:
            manager.addUserDirectories(str(directory.resolve()))
        self.manager: SourceManager = manager
        self.library = SourceLibrary()
        self.files: dict[Path, _FileDirectives] = {}
        self.headers: dict[SourceLocation, Path | None] = {}
        self.guarded: set[Path] = set()
        self.opaque = False

    def _read(self, path: Path) -> _FileDirectives:
        from pyslang import BumpAllocator, Diagnostics
        from pyslang.parsing import Lexer, TokenKind

        if path not in self.files:
            try:
                buffer = self.manager.readSource(str(path))
            except OSError as error:
                raise InvalidPackage(f"Cannot read single-unit source {path}: {error}") from error
            if "`" not in buffer_text(self.manager, buffer.id):
                data = _FileDirectives((), None)
                self.files[path] = data
                return data
            allocator = BumpAllocator()
            diagnostics = Diagnostics()
            lexer = Lexer(buffer, allocator, diagnostics, self.manager)
            tokens = []
            while (token := lexer.lex()).kind != TokenKind.EndOfFile:
                tokens.append(token)
            ordered = tuple(tokens)
            directives = tuple(_directives(ordered))
            self.files[path] = _FileDirectives(directives, _whole_file_guard(directives, ordered))
        return self.files[path]

    def _header(self, directive: _Directive) -> Path | None:
        if directive.include is None:
            return None
        try:
            buffer = self.manager.readHeader(
                directive.include, directive.location, self.library, directive.system_include
            )
        except OSError:
            return None
        return Path(self.manager.getFullPath(buffer.id)).resolve()

    def index(self, paths: Iterable[Path], predefined: set[str]) -> set[str]:
        """Resolve each literal include once before expanding it for individual owners."""
        pending = list(paths)
        while pending:
            path = pending.pop()
            if path not in self.files:
                pending.extend(self._includes(path))
        guards = self.private_include_guards(predefined)
        if not self.opaque:
            self.guarded = {path for path, data in self.files.items() if data.guard in guards}
        return guards

    def _includes(self, path: Path) -> Iterator[Path]:
        for directive in self._read(path).directives:
            if directive.kind == _DirectiveKind.INCLUDE:
                header = self._header(directive)
                self.headers[directive.location] = header
                if header is not None:
                    yield header
                else:
                    self.opaque = True
            elif directive.opaque or directive.kind == _DirectiveKind.UNDEFINE_ALL:
                self.opaque = True

    def visit(
        self,
        owner: Path,
        path: Path,
        seen: set[Path],
        parents: frozenset[Path] = frozenset(),
    ) -> Iterator[_LocatedDirective]:
        parents = parents | {path}
        # Only a guaranteed first visit can suppress a later expansion in this owner.
        guarded = path in self.guarded
        if guarded:
            if path in seen:
                return
            seen.add(path)
        depth = 0
        for directive in self.files[path].directives:
            line = self.manager.getLineNumber(directive.location)
            location = MacroLocation(owner, path, line, directive.kind in _CONDITIONS)
            if directive.kind != _DirectiveKind.INCLUDE:
                depth += directive.kind in _OPEN_CONDITIONS
                depth -= directive.kind == _DirectiveKind.ENDIF
                yield _LocatedDirective(directive, location)
                continue
            header = self.headers[directive.location]
            if header is not None and header not in parents:
                yield from self.visit(
                    owner, header, seen if depth == int(guarded) else set(), parents
                )
            else:
                kind = _DirectiveKind.INCLUDE if directive.include is None else _DirectiveKind.STATE
                yield _LocatedDirective(replace(directive, kind=kind, opaque=True), location)

    def private_include_guards(self, predefined: set[str]) -> set[str]:
        names: Counter[str] = Counter()
        for data in self.files.values():
            for directive in data.directives:
                names.update(directive.names)
                names.update(directive.body_reads)
        return {
            data.guard
            for data in self.files.values()
            if data.guard is not None and names[data.guard] == 2  # noqa: PLR2004 - Guard and define.
        } - predefined

    def guard_boundaries(
        self, events: tuple[_LocatedDirective, ...] | None = None
    ) -> set[tuple[Path, int]]:
        bounds = {
            path: (data.directives[0].location.offset, data.directives[-1].location.offset)
            for path, data in self.files.items()
            if path in self.guarded
        }
        if events is None:
            return {(path, offset) for path, offsets in bounds.items() for offset in offsets}
        visits = Counter(
            event.location.path
            for event in events
            if event.directive.kind == _DirectiveKind.IFNDEF
            and event.location.path in bounds
            and event.directive.location.offset == bounds[event.location.path][0]
        )
        # A private guard around a single occurrence cannot suppress that occurrence.
        return {
            (path, offset)
            for path, offsets in bounds.items()
            if visits[path] == 1
            for offset in offsets
        }


class _BranchState:
    """Track branches that the initial defines prove always inactive."""

    def __init__(self, predefined: set[str], varying: set[str], unknown_writes: bool) -> None:
        self.predefined = predefined
        self.varying = varying
        self.unknown_writes = unknown_writes
        self.active = True
        self.nesting: list[tuple[bool, bool]] = []

    def _matches(self, directive: _Directive) -> bool | None:
        if directive.kind == _DirectiveKind.ELSE:
            return True
        if not directive.simple_condition or self.unknown_writes:
            return None
        name = directive.names[0]
        if name in self.varying or name.startswith("__"):
            return None
        present = name in self.predefined
        return not present if directive.kind == _DirectiveKind.IFNDEF else present

    def transition(self, directive: _Directive) -> bool:
        if directive.kind in _OPEN_CONDITIONS:
            outer = eligible = self.active
        elif not self.nesting:
            return False
        else:
            outer, eligible = self.nesting.pop()
        if directive.kind == _DirectiveKind.ENDIF:
            self.active = outer
            return False
        matches = self._matches(directive)
        self.nesting.append((outer, eligible and matches is not True))
        self.active = eligible and matches is not False
        return eligible and directive.kind in _CONDITIONS


def _possible(
    events: tuple[_LocatedDirective, ...],
    state: _BranchState,
    guard_boundaries: set[tuple[Path, int]],
) -> Iterator[tuple[_LocatedDirective, bool]]:
    for event in events:
        if (event.location.path, event.directive.location.offset) in guard_boundaries:
            continue
        if event.directive.kind in _BRANCHES:
            if state.transition(event.directive):
                yield event, False
        elif state.active:
            yield event, not state.nesting


def _forwarded_names(name: str, aliases: dict[str, str]) -> set[str]:
    forwarded = set()
    while name in aliases and aliases[name] not in forwarded:
        name = aliases[name]
        forwarded.add(name)
    return forwarded


def _expanded_reads(
    reads: dict[str, list[MacroLocation]], depends: dict[str, set[str]], aliases: dict[str, str]
) -> dict[str, tuple[MacroLocation, ...]]:
    effective = {name: list(locations) for name, locations in reads.items()}
    for name, locations in reads.items():
        expansions = [location for location in locations if not location.conditional]
        if not expansions:
            continue
        required = _forwarded_names(name, aliases)
        for used in _dependencies(name, depends):
            effective.setdefault(used, []).extend(
                replace(location, required=location.required and used in required)
                for location in expansions
            )
    return {name: tuple(dict.fromkeys(locs)) for name, locs in effective.items()}


def _dependencies(name: str, depends: dict[str, set[str]]) -> Iterator[str]:
    pending = sorted(depends.get(name, ()), reverse=True)
    seen = {name}
    while pending:
        used = pending.pop()
        if used not in seen:
            yield used
            pending.extend(sorted(depends.get(used, ()), reverse=True))
            seen.add(used)


def _summarize(
    originals: dict[Path, tuple[_LocatedDirective, ...]],
    predefined: set[str],
    index: _DirectiveIndex,
    guards: set[str],
) -> MacroInventory:
    all_events = tuple(event for events in originals.values() for event in events)
    raw = [event.directive for event in all_events]
    varying = {name for directive in raw if directive.kind in _WRITES for name in directive.names}
    unknown_writes = any(
        directive.kind == _DirectiveKind.UNDEFINE_ALL or directive.opaque for directive in raw
    )
    guard_boundaries = set() if unknown_writes else index.guard_boundaries(all_events)
    facts = _MacroFacts()
    for events in originals.values():
        state = _BranchState(predefined, varying, unknown_writes)
        for event, unconditional in _possible(events, state, guard_boundaries):
            facts.record(event, unconditional, guards)
    shared = (
        _shared_defines(originals, index, predefined, varying)
        if index.guarded and not unknown_writes
        else frozenset()
    )
    return facts.inventory(predefined, shared, allow_aliases=not unknown_writes)


def _shared_defines(
    originals: dict[Path, tuple[_LocatedDirective, ...]],
    index: _DirectiveIndex,
    predefined: set[str],
    varying: set[str],
) -> frozenset[str]:
    """Prove that every reader already includes the same guarded definition."""
    providers: dict[str, SourceLocation] = {}
    unsafe = set(predefined)
    # A private guard either executes here or already ran in an earlier input.
    boundaries = index.guard_boundaries()
    for events in originals.values():
        available: set[str] = set()
        state = _BranchState(predefined, varying, unknown_writes=False)
        for event, unconditional in _possible(events, state, boundaries):
            directive = event.directive
            kind = directive.kind
            unsafe.update(directive.body_reads)
            if kind in _READS:
                unsafe.update(name for name in directive.names if name not in available)
            if kind not in _WRITES or not directive.names:
                continue
            name = directive.names[0]
            if (
                kind != _DirectiveKind.DEFINE
                or not unconditional
                or event.location.path not in index.guarded
                or providers.setdefault(name, directive.location) != directive.location
            ):
                unsafe.add(name)
            available.add(name)
    return frozenset(providers.keys() - unsafe)


class _MacroFacts:
    def __init__(self) -> None:
        self.writes: dict[str, list[MacroWrite]] = defaultdict(list)
        self.reads: dict[str, list[MacroLocation]] = defaultdict(list)
        self.depends: dict[str, set[str]] = defaultdict(set)
        self.aliases: dict[str, str] = {}
        self.barriers: set[Path] = set()
        self.unknown_effects: list[MacroLocation] = []
        self.opaque_macros: set[str] = set()

    def record(self, event: _LocatedDirective, unconditional: bool, guards: set[str]) -> None:
        directive = event.directive
        location = event.location
        if (
            directive.kind in {_DirectiveKind.STATE, _DirectiveKind.UNDEFINE_ALL}
            or directive.opaque
        ):
            self.barriers.add(location.owner)
        if directive.kind in {_DirectiveKind.INCLUDE, _DirectiveKind.UNDEFINE_ALL}:
            self.unknown_effects.append(location)
        if directive.kind in _WRITES:
            self._record_write(event, unconditional, guards)
        elif directive.kind in _READS:
            observed = replace(
                location, required=unconditional and directive.kind == _DirectiveKind.READ
            )
            for name in sorted(set(directive.names) - guards - _BUILT_INS):
                self.reads[name].append(observed)

    def _record_write(
        self, event: _LocatedDirective, unconditional: bool, guards: set[str]
    ) -> None:
        directive = event.directive
        location = event.location
        is_define = directive.kind == _DirectiveKind.DEFINE
        for name in directive.names:
            if name not in guards:
                self.writes[name].append(MacroWrite(location, unconditional, is_define))
                self.depends[name].update(directive.body_reads)
                if directive.opaque:
                    self.opaque_macros.add(name)
                if unconditional and directive.alias is not None:
                    self.aliases[name] = directive.alias

    def inventory(
        self,
        predefined: set[str],
        shared_defines: frozenset[str],
        *,
        allow_aliases: bool,
    ) -> MacroInventory:
        writes = {name: tuple(dict.fromkeys(writers)) for name, writers in self.writes.items()}
        aliases = {
            name: target
            for name, target in self.aliases.items()
            if allow_aliases and name not in predefined and len(writes[name]) == 1
        }
        reads = _expanded_reads(self.reads, self.depends, aliases)
        for name in sorted(self.opaque_macros):
            for location in reads.get(name, ()):
                if not location.conditional:
                    self.unknown_effects.append(location)
                    self.barriers.add(location.owner)
        return MacroInventory(
            writes,
            reads,
            frozenset(self.barriers),
            tuple(dict.fromkeys(self.unknown_effects)),
            shared_defines,
        )


def scan_macros(sources: SourceList) -> MacroInventory:
    """Catalog directives in primary inputs and in their literal textual includes."""
    index = _DirectiveIndex(sources.incdirs)
    predefined = {define.partition("=")[0].partition("(")[0].strip() for define in sources.defines}
    owners = {owner: owner.resolve() for owner in sources.files}
    guards = index.index(owners.values(), predefined)
    events = {owner: tuple(index.visit(owner, path, set())) for owner, path in owners.items()}
    return _summarize(events, predefined, index, guards)
