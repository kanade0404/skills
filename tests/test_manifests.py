from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal, Optional, TypeVar, Union

import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from protocol import parse_object

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIRS = sorted(path.parent.parent for path in ROOT.glob("plugins/*/.claude-plugin/plugin.json"))
# 上流を参照する外部プラグイン。Cursor には上流が別の版を配っているので、Cursor の marketplace には載せない。
NOT_IN_CURSOR = frozenset({"pstack"})
# Claude Code 専用のフック(compact の引き継ぎ)を持つプラグイン。他ホスト向けのフックは持たない。
CLAUDE_ONLY_HOOKS = frozenset({"productivity"})


class Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)


class Person(Strict):
    name: str


class BasePluginInfo(Strict):
    name: str
    version: str
    description: str
    author: Person
    repository: str
    license: str
    keywords: list[str]


class PluginInfo(BasePluginInfo):
    display_name: str = Field(alias="displayName")


class ClaudePlugin(PluginInfo):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow", frozen=True, strict=True)

    dependencies: list[str] = []


class CursorPlugin(PluginInfo):
    skills: str
    # pydantic は Python 3.9 で注釈の `|` を評価できない。
    hooks: Optional[str] = None  # ruff: ignore[non-pep604-annotation-optional]


class CodexInterface(Strict):
    display_name: str = Field(alias="displayName")
    short_description: str = Field(alias="shortDescription")
    category: str


class EmptyCodexHooks(Strict):
    hooks: dict[str, object] = Field(max_length=0)


# pydantic は Python 3.9 で注釈の `|` を評価できない。
CodexHooks = Union[str, EmptyCodexHooks]


class CodexPlugin(BasePluginInfo):
    skills: str
    hooks: Optional[CodexHooks] = None  # ruff: ignore[non-pep604-annotation-optional]
    interface: CodexInterface


class AntigravityPlugin(PluginInfo):
    schema_url: Literal["https://antigravity.google/schemas/v1/plugin.json"] = Field(alias="$schema")


class GitSubdir(Strict):
    source: Literal["git-subdir"]
    url: str = Field(pattern=r"^https://")
    path: str
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")


class MarketplaceEntry(Strict):
    name: str
    source: str
    description: str


class ExternalEntry(Strict):
    name: str
    source: GitSubdir
    description: str


# pydantic は Python 3.9 で注釈の `|` を評価できない。
ClaudeEntry = Union[MarketplaceEntry, ExternalEntry]


class ClaudeMarketplace(Strict):
    name: str
    owner: Person
    description: str
    plugins: list[ClaudeEntry]


class Metadata(Strict):
    description: str


class CursorMarketplace(Strict):
    name: str
    owner: Person
    metadata: Metadata
    plugins: list[MarketplaceEntry]


class MarketplaceInterface(Strict):
    display_name: str = Field(alias="displayName")


class LocalPluginSource(Strict):
    source: Literal["local"]
    path: str


AgentsSource = Union[LocalPluginSource, GitSubdir]


class PluginPolicy(Strict):
    installation: Literal["AVAILABLE", "INSTALLED_BY_DEFAULT"]
    authentication: Literal["ON_INSTALL"]


class AgentsMarketplaceEntry(Strict):
    name: str
    source: AgentsSource
    policy: PluginPolicy
    category: str


class AgentsMarketplace(Strict):
    name: str
    interface: MarketplaceInterface
    plugins: list[AgentsMarketplaceEntry]


Model = TypeVar("Model", bound=BaseModel)


def read(path: Path, model: type[Model]) -> Model:
    return model.model_validate_json(path.read_text(encoding="utf-8"))


def assert_valid_json_object(path: Path) -> None:
    assert path.is_file()
    assert parse_object(path.read_text(encoding="utf-8")) is not None


def has_cross_host_hooks(directory: Path) -> bool:
    return (directory / "hooks" / "hooks.json").is_file() and directory.name not in CLAUDE_ONLY_HOOKS


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_cursor_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    cursor = read(directory / ".cursor-plugin" / "plugin.json", CursorPlugin)
    shared = set(PluginInfo.model_fields)
    assert cursor.model_dump(include=shared) == claude.model_dump(include=shared)
    assert cursor.skills == "./skills/"
    if has_cross_host_hooks(directory):
        assert cursor.hooks == "./hooks/cursor/hooks.json"
        assert_valid_json_object(directory / cursor.hooks)
    else:
        assert cursor.hooks is None


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_codex_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    codex = read(directory / ".codex-plugin" / "plugin.json", CodexPlugin)
    shared = set(BasePluginInfo.model_fields)
    assert codex.model_dump(include=shared) == claude.model_dump(include=shared)
    assert codex.skills == "./skills/"
    assert codex.interface.display_name == claude.display_name
    assert codex.interface.short_description
    assert codex.interface.category
    if has_cross_host_hooks(directory):
        expected = "./hooks/codex/hooks.json"
        assert codex.hooks == expected
        assert_valid_json_object(directory / expected)
    elif (directory / "hooks" / "hooks.json").is_file():
        # Codex は hooks 省略時に hooks/hooks.json を既定で読むため、空のインライン定義で無効化する。
        assert codex.hooks == EmptyCodexHooks(hooks={})
    else:
        assert codex.hooks is None


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_antigravity_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    antigravity = read(directory / ".antigravity-plugin" / "plugin.json", AntigravityPlugin)
    shared = set(PluginInfo.model_fields)
    assert antigravity.model_dump(include=shared) == claude.model_dump(include=shared)
    if has_cross_host_hooks(directory):
        assert_valid_json_object(directory / "hooks.json")
    else:
        assert not (directory / "hooks.json").exists()


def test_claude_only_hooks_have_claude_hooks() -> None:
    with_hooks = {path.name for path in PLUGIN_DIRS if (path / "hooks" / "hooks.json").is_file()}
    assert with_hooks >= CLAUDE_ONLY_HOOKS


def test_claude_marketplace_lists_every_local_plugin() -> None:
    marketplace = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    local = {entry.name: entry.source for entry in marketplace.plugins if isinstance(entry, MarketplaceEntry)}
    assert local == {path.name: f"./plugins/{path.name}" for path in PLUGIN_DIRS}


def test_external_plugins_are_not_in_cursor_marketplace() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    cursor = read(ROOT / ".cursor-plugin" / "marketplace.json", CursorMarketplace)
    assert {entry.name for entry in claude.plugins if isinstance(entry, ExternalEntry)} == NOT_IN_CURSOR
    assert NOT_IN_CURSOR.isdisjoint(entry.name for entry in cursor.plugins)


@pytest.mark.parametrize("sha", ["master", "3f7f415", "3F7F415A493A0D5D42C8A178469F0146E8E7F6A1", None])
def test_external_source_requires_full_sha(sha: str | None) -> None:
    source = {"source": "git-subdir", "url": "https://github.com/o/r.git", "path": "p", "sha": "0" * 40}
    assert GitSubdir.model_validate(source).sha == "0" * 40
    with pytest.raises(ValidationError):
        _ = GitSubdir.model_validate({**source, "sha": sha})


def test_dependencies_are_in_the_same_marketplace() -> None:
    marketplace = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    dependencies = {
        path.name: read(path / ".claude-plugin" / "plugin.json", ClaudePlugin).dependencies for path in PLUGIN_DIRS
    }
    assert dependencies["productivity"] == ["pstack"]
    assert {name for names in dependencies.values() for name in names} <= {entry.name for entry in marketplace.plugins}


def test_cursor_marketplace_matches_claude() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    cursor = read(ROOT / ".cursor-plugin" / "marketplace.json", CursorMarketplace)
    assert cursor.name == claude.name
    assert cursor.owner == claude.owner
    assert cursor.metadata == Metadata(description=claude.description)
    expected = [
        entry.model_copy(update={"source": entry.source.removeprefix("./")})
        for entry in claude.plugins
        if isinstance(entry, MarketplaceEntry)
    ]
    assert cursor.plugins == expected


def test_agents_marketplace_matches_claude() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    agents = read(ROOT / ".agents" / "plugins" / "marketplace.json", AgentsMarketplace)
    assert agents.name == claude.name
    assert agents.interface.display_name == claude.name
    actual = [(entry.name, entry.source) for entry in agents.plugins]
    expected: list[tuple[str, AgentsSource]] = [
        (entry.name, LocalPluginSource(source="local", path=entry.source))
        if isinstance(entry, MarketplaceEntry)
        else (entry.name, entry.source)
        for entry in claude.plugins
    ]
    assert actual == expected
    for entry in agents.plugins:
        assert entry.policy == PluginPolicy(installation="AVAILABLE", authentication="ON_INSTALL")
        if isinstance(entry.source, LocalPluginSource):
            codex = read(ROOT / entry.source.path / ".codex-plugin" / "plugin.json", CodexPlugin)
            assert entry.category == codex.interface.category
        else:
            assert entry.category
