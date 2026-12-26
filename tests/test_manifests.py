from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal, TypeVar

import pytest
from pydantic import BaseModel, ConfigDict, Field

from protocol import parse_object

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIRS = sorted(path.parent.parent for path in ROOT.glob("plugins/*/.claude-plugin/plugin.json"))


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


class AntigravityPlugin(BasePluginInfo):
    display_name: str = Field(alias="displayName")


class PluginInfo(AntigravityPlugin):
    license: str
    keywords: list[str]


class ClaudePlugin(PluginInfo):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow", frozen=True, strict=True)


class CursorPlugin(PluginInfo):
    skills: str
    hooks: str


class CodexInterface(Strict):
    display_name: str = Field(alias="displayName")
    short_description: str = Field(alias="shortDescription")
    category: str


class CodexPlugin(BasePluginInfo):
    license: str
    keywords: list[str]
    skills: str
    hooks: str
    interface: CodexInterface


class MarketplaceEntry(Strict):
    name: str
    source: str
    description: str


class ClaudeMarketplace(Strict):
    name: str
    owner: Person
    description: str
    plugins: list[MarketplaceEntry]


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


class PluginPolicy(Strict):
    installation: Literal["AVAILABLE", "INSTALLED_BY_DEFAULT"]
    authentication: Literal["ON_INSTALL"]


class AgentsMarketplaceEntry(Strict):
    name: str
    source: LocalPluginSource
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


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_cursor_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    cursor = read(directory / ".cursor-plugin" / "plugin.json", CursorPlugin)
    shared = set(PluginInfo.model_fields)
    assert cursor.model_dump(include=shared) == claude.model_dump(include=shared)
    assert cursor.skills == "./skills/"
    assert cursor.hooks == "./hooks/cursor/hooks.json"
    assert_valid_json_object(directory / cursor.hooks)


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_codex_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    codex = read(directory / ".codex-plugin" / "plugin.json", CodexPlugin)
    shared = {*BasePluginInfo.model_fields, "license", "keywords"}
    assert codex.model_dump(include=shared) == claude.model_dump(include=shared)
    assert codex.skills == "./skills/"
    assert codex.hooks == "./hooks/codex/hooks.json"
    assert codex.interface.display_name == claude.display_name
    assert codex.interface.short_description
    assert codex.interface.category
    assert_valid_json_object(directory / codex.hooks)


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_antigravity_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    antigravity = read(directory / ".antigravity-plugin" / "plugin.json", AntigravityPlugin)
    shared = set(AntigravityPlugin.model_fields)
    assert antigravity.model_dump(include=shared) == claude.model_dump(include=shared)
    assert_valid_json_object(directory / "hooks.json")


def test_cursor_marketplace_matches_claude() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    cursor = read(ROOT / ".cursor-plugin" / "marketplace.json", CursorMarketplace)
    assert cursor.name == claude.name
    assert cursor.owner == claude.owner
    assert cursor.metadata == Metadata(description=claude.description)
    expected = [entry.model_copy(update={"source": entry.source.removeprefix("./")}) for entry in claude.plugins]
    assert cursor.plugins == expected


def test_agents_marketplace_matches_claude() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    agents = read(ROOT / ".agents" / "plugins" / "marketplace.json", AgentsMarketplace)
    assert agents.name == claude.name
    assert agents.interface.display_name == claude.name
    actual = [(entry.name, entry.source.path) for entry in agents.plugins]
    expected = [(entry.name, entry.source) for entry in claude.plugins]
    assert actual == expected
    for entry in agents.plugins:
        codex = read(ROOT / entry.source.path / ".codex-plugin" / "plugin.json", CodexPlugin)
        assert entry.category == codex.interface.category
        assert entry.policy == PluginPolicy(installation="AVAILABLE", authentication="ON_INSTALL")
