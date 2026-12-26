from __future__ import annotations

from pathlib import Path
from typing import ClassVar, TypeVar

import pytest
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIRS = sorted(path.parent.parent for path in ROOT.glob("plugins/*/.claude-plugin/plugin.json"))
# Claude Code 用に生成されたものを同梱しているプラグイン。Cursor には上流が別の版を配っているので、ここからは配らない。
CLAUDE_ONLY = frozenset({"pstack"})
SHARED_DIRS = [path for path in PLUGIN_DIRS if path.name not in CLAUDE_ONLY]


class Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)


class Person(Strict):
    name: str


class PluginInfo(Strict):
    name: str
    display_name: str = Field(alias="displayName")
    version: str
    description: str
    author: Person
    repository: str
    license: str
    keywords: list[str]


class ClaudePlugin(PluginInfo):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow", frozen=True, strict=True)


class ClaudeOnlyPlugin(BaseModel):
    """上流の manifest。手を加えないので、marketplace への登録に要る項目だけを見る."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow", frozen=True, strict=True)

    name: str
    version: str
    license: str


class CursorPlugin(PluginInfo):
    skills: str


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


Model = TypeVar("Model", bound=BaseModel)


def read(path: Path, model: type[Model]) -> Model:
    return model.model_validate_json(path.read_text(encoding="utf-8"))


def test_claude_marketplace_lists_every_plugin() -> None:
    marketplace = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    assert {entry.name: entry.source for entry in marketplace.plugins} == {
        path.name: f"./plugins/{path.name}" for path in PLUGIN_DIRS
    }


@pytest.mark.parametrize("name", sorted(CLAUDE_ONLY))
def test_claude_only_plugin_is_not_offered_to_cursor(name: str) -> None:
    directory = ROOT / "plugins" / name
    assert read(directory / ".claude-plugin" / "plugin.json", ClaudeOnlyPlugin).name == name
    assert not (directory / ".cursor-plugin").exists()
    cursor = read(ROOT / ".cursor-plugin" / "marketplace.json", CursorMarketplace)
    assert name not in {entry.name for entry in cursor.plugins}


@pytest.mark.parametrize("directory", SHARED_DIRS, ids=[path.name for path in SHARED_DIRS])
def test_cursor_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    cursor = read(directory / ".cursor-plugin" / "plugin.json", CursorPlugin)
    shared = set(PluginInfo.model_fields)
    assert cursor.model_dump(include=shared) == claude.model_dump(include=shared)
    assert cursor.skills == "./skills/"


def test_cursor_marketplace_matches_claude() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    cursor = read(ROOT / ".cursor-plugin" / "marketplace.json", CursorMarketplace)
    assert cursor.name == claude.name
    assert cursor.owner == claude.owner
    assert cursor.metadata == Metadata(description=claude.description)
    expected = [
        entry.model_copy(update={"source": entry.source.removeprefix("./")})
        for entry in claude.plugins
        if entry.name not in CLAUDE_ONLY
    ]
    assert cursor.plugins == expected
