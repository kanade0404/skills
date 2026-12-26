from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal, TypeVar, Union

import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIRS = sorted(path.parent.parent for path in ROOT.glob("plugins/*/.claude-plugin/plugin.json"))
# 上流が Claude Code 用に生成したプラグイン。Cursor には上流が別の版を配っているので、ここからは配らない。
CLAUDE_ONLY = frozenset({"pstack"})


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

    dependencies: list[str] = []


class CursorPlugin(PluginInfo):
    skills: str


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


Model = TypeVar("Model", bound=BaseModel)


def read(path: Path, model: type[Model]) -> Model:
    return model.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("directory", PLUGIN_DIRS, ids=[path.name for path in PLUGIN_DIRS])
def test_cursor_manifest_matches_claude(directory: Path) -> None:
    claude = read(directory / ".claude-plugin" / "plugin.json", ClaudePlugin)
    cursor = read(directory / ".cursor-plugin" / "plugin.json", CursorPlugin)
    shared = set(PluginInfo.model_fields)
    assert cursor.model_dump(include=shared) == claude.model_dump(include=shared)
    assert cursor.skills == "./skills/"


def test_claude_marketplace_lists_every_local_plugin() -> None:
    marketplace = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    local = {entry.name: entry.source for entry in marketplace.plugins if isinstance(entry, MarketplaceEntry)}
    assert local == {path.name: f"./plugins/{path.name}" for path in PLUGIN_DIRS}


def test_external_plugins_are_claude_only() -> None:
    claude = read(ROOT / ".claude-plugin" / "marketplace.json", ClaudeMarketplace)
    cursor = read(ROOT / ".cursor-plugin" / "marketplace.json", CursorMarketplace)
    assert {entry.name for entry in claude.plugins if isinstance(entry, ExternalEntry)} == CLAUDE_ONLY
    assert CLAUDE_ONLY.isdisjoint(entry.name for entry in cursor.plugins)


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
