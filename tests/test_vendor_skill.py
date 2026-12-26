from __future__ import annotations

import json
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - テストで git を固定の引数で起動する
import sys
from typing import TYPE_CHECKING

import pytest

import vendor_skill
from support import write_executable

if TYPE_CHECKING:
    from pathlib import Path

SHA = "0123456789abcdef0123456789abcdef01234567"
SPEC = vendor_skill.Spec("plugins/p/skills/s", "https://github.com/o/r", "skills/s", ("assets",))
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def git(repo: Path, *args: str) -> None:
    executable = shutil.which("git")
    assert executable is not None
    _ = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - テストで固定の引数の git を実行する
        [executable, "-C", str(repo), *args], check=True, capture_output=True, env={**os.environ, **GIT_ENV}
    )


def make_repo(repo: Path, files: dict[str, str]) -> Path:
    for relative, body in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(body, encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "init")
    return repo


PLUGIN_SPEC = vendor_skill.Spec("plugins/q", "https://github.com/o/r", "dist/q", ("skills/s/scripts/test",), "plugin")
PLUGIN_FILES = {
    "dist/q/.claude-plugin/plugin.json": '{"name": "q"}\n',
    "dist/q/LICENSE": "MIT (plugin)\n",
    "dist/q/agents/a.md": "---\nname: a\n---\n\n# a\n",
    "dist/q/skills/s/SKILL.md": "---\nname: s\n---\n\n# s\n",
    "dist/q/skills/s/scripts/run.sh": "#!/bin/sh\nexit 0\n",
    "dist/q/skills/s/scripts/test/run.test.ts": "test\n",
    "dist/q/skills/s/scripts/testing.ts": "keep\n",
}

SKILL_FILES = {
    "skills/s/SKILL.md": "---\nname: s\n---\n\n# s\n",
    "skills/s/scripts/a.py": "#!/usr/bin/env python3\nprint(1)\n",
    "skills/s/references/x.txt": "# list\nword\n",
    "skills/s/agents/openai.yaml": "interface: {}\n",
    "skills/s/assets/logo.png": "png",
    "skills/s/.claude-plugin/plugin.json": "{}",
    ".gitignore": "secret.txt\n",
}


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path / "upstream", {**SKILL_FILES, "skills/s/LICENSE": "MIT (skill)\n"})
    _ = (repo / "skills" / "s" / "secret.txt").write_text("token", encoding="utf-8")
    return repo


def copied(root: Path) -> list[str]:
    destination = root / SPEC.destination
    return sorted(path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file())


class TestLoadSpecs:
    def test_repository_config(self) -> None:
        specs = vendor_skill.load_specs()
        assert specs["plugins/ja-writing/skills/yomiyasu"].exclude == ("assets",)
        assert specs["plugins/productivity/skills/handoff"].repository == "https://github.com/mattpocock/skills"
        assert specs["plugins/pstack"].kind == "plugin"

    def test_kind(self, tmp_path: Path) -> None:
        path = tmp_path / "vendored.json"
        entry = {"repository": "r", "path": "p"}
        entries = [{**entry, "destination": "s"}, {**entry, "destination": "q", "kind": "plugin"}]
        _ = path.write_text(json.dumps(entries), encoding="utf-8")
        assert {name: spec.kind for name, spec in vendor_skill.load_specs(path).items()} == {
            "s": "skill",
            "q": "plugin",
        }

    @pytest.mark.parametrize(
        ("content", "message"),
        [
            ({}, "配列ではありません"),
            (["x"], "オブジェクトではありません"),
            ([{"destination": "d", "repository": "r"}], "path がありません"),
            ([{"destination": "d", "repository": "r", "path": "p", "exclude": "x"}], "exclude が配列ではありません"),
            (
                [{"destination": "d", "repository": "r", "path": "p", "kind": "x"}],
                "kind は skill か plugin にします: x",
            ),
        ],
    )
    def test_invalid(self, tmp_path: Path, content: object, message: str) -> None:
        path = tmp_path / "vendored.json"
        _ = path.write_text(json.dumps(content), encoding="utf-8")
        with pytest.raises(vendor_skill.VendorError, match=message):
            _ = vendor_skill.load_specs(path)


class TestAnnotate:
    def test_license_is_untouched(self) -> None:
        assert vendor_skill.annotate(SPEC, "MIT\n", "LICENSE", SHA) == "MIT\n"
        assert vendor_skill.annotate(SPEC, "x\n", "UNICODE-LICENSE.txt", SHA) == "x\n"

    def test_unknown_type(self) -> None:
        assert vendor_skill.annotate(SPEC, "x", "a.png", SHA) == "x"

    def test_shebang_stays_first(self) -> None:
        out = vendor_skill.annotate(SPEC, "#!/usr/bin/env python3\nx\n", "scripts/a.py", SHA)
        assert out.startswith(
            f"#!/usr/bin/env python3\n# 参照元: https://github.com/o/r/blob/{SHA}/skills/s/scripts/a.py "
        )

    def test_frontmatter_stays_first(self) -> None:
        out = vendor_skill.annotate(SPEC, "---\nname: x\n---\n\n# x\n", "SKILL.md", SHA)
        assert out.startswith("---\nname: x\n---\n\n<!-- 参照元: ")

    @pytest.mark.parametrize(
        ("relative", "prefix"), [("b.md", "<!-- 参照元: "), ("x.txt", "# 参照元: "), ("a.yaml", "# 参照元: ")]
    )
    def test_plain(self, relative: str, prefix: str) -> None:
        assert vendor_skill.annotate(SPEC, "x\n", relative, SHA).startswith(prefix)


class TestVendor:
    def test_copies_skill_with_its_license(self, upstream: Path, tmp_path: Path) -> None:
        sha = vendor_skill.vendor(upstream, SPEC, tmp_path)
        assert copied(tmp_path) == ["LICENSE", "SKILL.md", "agents/openai.yaml", "references/x.txt", "scripts/a.py"]
        destination = tmp_path / SPEC.destination
        assert (destination / "LICENSE").read_text(encoding="utf-8") == "MIT (skill)\n"
        assert sha in (destination / "agents" / "openai.yaml").read_text(encoding="utf-8")

    @pytest.mark.parametrize("name", ["LICENSE", "LICENSE.md"])
    def test_copies_root_license(self, tmp_path: Path, name: str) -> None:
        repo = make_repo(tmp_path / "upstream", {**SKILL_FILES, name: "MIT (root)\n"})
        _ = vendor_skill.vendor(repo, SPEC, tmp_path)
        assert (tmp_path / SPEC.destination / "LICENSE").read_text(encoding="utf-8") == "MIT (root)\n"

    def test_no_license(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path / "upstream", SKILL_FILES)
        with pytest.raises(vendor_skill.VendorError, match="ライセンスのファイルがありません"):
            _ = vendor_skill.vendor(repo, SPEC, tmp_path)

    def test_replaces_existing_copy(self, upstream: Path, tmp_path: Path) -> None:
        destination = tmp_path / SPEC.destination
        destination.mkdir(parents=True)
        _ = (destination / "stale.md").write_text("old", encoding="utf-8")
        _ = vendor_skill.vendor(upstream, SPEC, tmp_path)
        assert "stale.md" not in copied(tmp_path)
        assert sorted(path.name for path in destination.parent.iterdir()) == ["s"]

    def test_symlink_is_rejected_and_existing_copy_is_kept(self, upstream: Path, tmp_path: Path) -> None:
        (upstream / "skills" / "s" / "link").symlink_to("/etc/hosts")
        git(upstream, "add", ".")
        git(upstream, "commit", "-q", "-m", "link")
        destination = tmp_path / SPEC.destination
        destination.mkdir(parents=True)
        _ = (destination / "keep.md").write_text("keep", encoding="utf-8")
        with pytest.raises(vendor_skill.VendorError, match="シンボリックリンクは取り込めません"):
            _ = vendor_skill.vendor(upstream, SPEC, tmp_path)
        assert copied(tmp_path) == ["keep.md"]
        assert sorted(path.name for path in destination.parent.iterdir()) == ["s"]

    def test_dirty_tree(self, upstream: Path, tmp_path: Path) -> None:
        _ = (upstream / "new.txt").write_text("x", encoding="utf-8")
        with pytest.raises(vendor_skill.VendorError, match="作業ツリーに変更があります"):
            _ = vendor_skill.vendor(upstream, SPEC, tmp_path)

    def test_missing_skill(self, upstream: Path, tmp_path: Path) -> None:
        missing = vendor_skill.Spec("d", "r", "skills/none", ())
        with pytest.raises(vendor_skill.VendorError, match=r"SKILL\.md がありません"):
            _ = vendor_skill.vendor(upstream, missing, tmp_path)

    def test_not_a_repository(self, tmp_path: Path) -> None:
        with pytest.raises(vendor_skill.VendorError, match=r"git rev-parse HEAD が失敗しました"):
            _ = vendor_skill.vendor(tmp_path, SPEC, tmp_path)

    def test_bad_sha(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        bin_dir = tmp_path / "bin"
        _ = write_executable(bin_dir, "git", "print('not-a-sha')\n")
        monkeypatch.setenv("PATH", str(bin_dir))
        with pytest.raises(vendor_skill.VendorError, match="コミットを取得できません"):
            _ = vendor_skill.vendor(tmp_path, SPEC, tmp_path)

    def test_git_missing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", str(tmp_path))
        with pytest.raises(vendor_skill.VendorError, match="git が見つかりません"):
            _ = vendor_skill.vendor(tmp_path, SPEC, tmp_path)


class TestVendorPlugin:
    def test_copies_files_unchanged_and_records_source(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path / "upstream", PLUGIN_FILES)
        script = "skills/s/scripts/run.sh"
        (repo / "dist" / "q" / script).chmod(0o755)
        git(repo, "commit", "-q", "-a", "-m", "mode")
        sha = vendor_skill.vendor(repo, PLUGIN_SPEC, tmp_path)
        destination = tmp_path / PLUGIN_SPEC.destination
        files = {path.relative_to(destination).as_posix(): path for path in destination.rglob("*") if path.is_file()}
        record = files.pop("VENDORED.md").read_text(encoding="utf-8")
        assert {f"dist/q/{name}": path.read_text(encoding="utf-8") for name, path in files.items()} == {
            name: body for name, body in PLUGIN_FILES.items() if "/test/" not in name
        }
        assert [name for name, path in files.items() if os.access(path, os.X_OK)] == [script]
        assert f"https://github.com/o/r/tree/{sha}/dist/q\n" in record
        assert "同梱していないもの: `skills/s/scripts/test`" in record

    def test_license_of_nested_skill_is_not_the_license_of_plugin(self, tmp_path: Path) -> None:
        files = {name: body for name, body in PLUGIN_FILES.items() if name != "dist/q/LICENSE"}
        nested = {"dist/q/skills/s/LICENSE": "MIT (skill)\n", "LICENSE.md": "MIT (root)\n"}
        repo = make_repo(tmp_path / "upstream", {**files, **nested})
        _ = vendor_skill.vendor(repo, PLUGIN_SPEC, tmp_path)
        assert (tmp_path / PLUGIN_SPEC.destination / "LICENSE").read_text(encoding="utf-8") == "MIT (root)\n"

    def test_record_names_the_license_file(self, tmp_path: Path) -> None:
        files = {name.replace("LICENSE", "LICENSE.md"): body for name, body in PLUGIN_FILES.items()}
        _ = vendor_skill.vendor(make_repo(tmp_path / "upstream", files), PLUGIN_SPEC, tmp_path)
        record = (tmp_path / PLUGIN_SPEC.destination / "VENDORED.md").read_text(encoding="utf-8")
        assert "ライセンスと著作権表示: `LICENSE.md`" in record

    def test_missing_manifest(self, upstream: Path, tmp_path: Path) -> None:
        spec = vendor_skill.Spec("plugins/q", "r", "skills/none", (), "plugin")
        with pytest.raises(vendor_skill.VendorError, match=r"\.claude-plugin/plugin\.json がありません"):
            _ = vendor_skill.vendor(upstream, spec, tmp_path)

    def test_record_name_collision(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path / "upstream", {**PLUGIN_FILES, "dist/q/VENDORED.md": "x\n"})
        with pytest.raises(vendor_skill.VendorError, match="参照元の記録と重なります"):
            _ = vendor_skill.vendor(repo, PLUGIN_SPEC, tmp_path)


class TestRun:
    @pytest.fixture
    def config(self, tmp_path: Path) -> Path:
        path = tmp_path / "vendored.json"
        entry = {"destination": SPEC.destination, "repository": SPEC.repository, "path": SPEC.path}
        _ = path.write_text(json.dumps([entry]), encoding="utf-8")
        return path

    def test_usage(self) -> None:
        assert vendor_skill.run([]) == 2

    def test_unknown_destination(self, config: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert vendor_skill.run(["plugins/x", "."], config) == 1
        assert "tools/vendored.json に plugins/x がありません" in capsys.readouterr().err

    def test_success(self, upstream: Path, tmp_path: Path, config: Path, capsys: pytest.CaptureFixture[str]) -> None:
        root = tmp_path / "root"
        assert vendor_skill.run([f"{SPEC.destination}/", str(upstream)], config, root) == 0
        assert "に取り込みました" in capsys.readouterr().out
        assert (root / SPEC.destination / "SKILL.md").is_file()


def test_main(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["vendor_skill.py"])
    assert vendor_skill.main() == 2
