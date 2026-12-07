"""Antigravity / Claude Code 両対応プラグインパッケージの構造・互換性検証テスト。"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO_ROOT / "plugins" / "agent-design-patterns"
KEBAB_CASE_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def _split_frontmatter(md_path: Path) -> tuple[dict[str, Any], str]:
    text = md_path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{md_path} must start with YAML frontmatter"
    _, fm_raw, body = text.split("---\n", 2)
    parsed = yaml.safe_load(fm_raw)
    assert isinstance(parsed, dict), f"{md_path} frontmatter must parse as a mapping"
    return parsed, body


class TestPluginPackage:
    """`plugins/agent-design-patterns/` の両ツール互換性と品質規約を検証する。"""

    def test_plugin_manifests_are_aligned_and_valid(self) -> None:
        native_path = PLUGIN_DIR / "plugin.json"
        claude_path = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
        marketplace_path = REPO_ROOT / ".claude-plugin" / "marketplace.json"
        bridge_path = REPO_ROOT / ".agents" / "plugins.json"

        assert native_path.is_file()
        assert claude_path.is_file()
        assert marketplace_path.is_file()
        assert bridge_path.is_file()
        # Antigravity の --strict で shadowed manifest 警告が出ないよう重複配置を禁止
        assert not (PLUGIN_DIR / ".antigravity-plugin" / "plugin.json").exists()

        native = json.loads(native_path.read_text(encoding="utf-8"))
        claude = json.loads(claude_path.read_text(encoding="utf-8"))
        marketplace = json.loads(marketplace_path.read_text(encoding="utf-8"))
        bridge = json.loads(bridge_path.read_text(encoding="utf-8"))

        assert native["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
        assert KEBAB_CASE_RE.match(native["name"])
        assert native["name"] == claude["name"] == "agent-design-patterns"
        assert native["version"] == claude["version"]
        assert "skills" not in native, "Agent Plugins 1.0.0 では plugin.json の skills 配列は禁止"
        assert 1 <= len(native.get("suggestedPrompts", [])) <= 3
        assert (PLUGIN_DIR / native["logo"]).is_file()

        assert KEBAB_CASE_RE.match(marketplace["name"])
        assert marketplace["owner"]["name"]
        entry = marketplace["plugins"][0]
        assert entry["name"] == claude["name"]
        assert "strict" not in entry and "skills" not in entry
        resolved_source = (REPO_ROOT / entry["source"]).resolve()
        assert resolved_source == PLUGIN_DIR.resolve()

        assert bridge["entries"] == [{"path": "plugins"}]
        assert not (REPO_ROOT / ".agents" / "skills").exists()

    def test_all_skills_have_valid_frontmatter_and_no_symlinks(self) -> None:
        expected_skills = {
            "agent-pattern-selector",
            "agent-production-hardening",
            "agent-eval-and-testing",
            "adk-implementation",
            "agent-interop-and-deploy",
        }
        skills_dir = PLUGIN_DIR / "skills"
        actual_skills = {p.name for p in skills_dir.iterdir() if p.is_dir()}
        assert actual_skills == expected_skills

        rel_link_re = re.compile(r"\]\(\./([^)]+)\)")
        for skill_name in sorted(expected_skills):
            skill_md = skills_dir / skill_name / "SKILL.md"
            assert skill_md.is_file()
            fm, body = _split_frontmatter(skill_md)
            assert fm.get("name") == skill_name
            desc = fm.get("description")
            assert isinstance(desc, str) and len(desc.strip()) >= 30
            # 日英どちらのプロンプトでも発火できるよう日本語キーワード併記を保証
            assert re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", desc)
            assert len(body.strip()) >= 200
            for rel_target in rel_link_re.findall(body):
                assert (skill_md.parent / rel_target).is_file(), (
                    f"Broken relative link ./{rel_target} in {skill_md}"
                )

        # Zip/Git 導入時に拒否されるためプラグイン内にシンボリックリンクを含めない
        for path in PLUGIN_DIR.rglob("*"):
            assert not path.is_symlink(), f"Symlink is forbidden inside plugin package: {path}"

    def test_subagents_are_cross_tool_portable(self) -> None:
        expected_agents = {"pattern-architect", "pattern-code-reviewer"}
        agents_dir = PLUGIN_DIR / "agents"
        actual_agents = {p.stem for p in agents_dir.glob("*.md")}
        assert actual_agents == expected_agents

        for agent_name in sorted(expected_agents):
            agent_md = agents_dir / f"{agent_name}.md"
            fm, body = _split_frontmatter(agent_md)
            assert fm.get("name") == agent_name
            desc = fm.get("description")
            assert isinstance(desc, str) and len(desc.strip()) >= 30
            assert re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", desc)
            # Antigravity と Claude Code で語彙が衝突するフィールドを置かない
            assert "tools" not in fm
            assert "model" not in fm
            # Antigravity の Markdown セクション分割のため H1 見出しを必須化
            assert "\n# " in f"\n{body}"

    def test_bundled_ci_eval_gate_script_pass_and_category_block(self, tmp_path: Path) -> None:
        script_path = (
            PLUGIN_DIR / "skills" / "agent-eval-and-testing" / "scripts" / "ci_eval_gate.py"
        )
        assert script_path.is_file()
        spec = importlib.util.spec_from_file_location("bundled_ci_eval_gate", script_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        ok_file = tmp_path / "pass.json"
        ok_file.write_text(
            json.dumps(
                {
                    "summary_metrics": [
                        {"metric_name": "custom_response_quality", "mean_score": 0.92},
                        {"metric_name": "non_empty_structured_answer", "mean_score": 1.0},
                        {"metric_name": "agent_turn_count", "mean_score": 1.0},
                    ],
                    "category_metrics": {"diagnosis": 0.90, "refusal": 0.95},
                }
            ),
            encoding="utf-8",
        )
        assert mod.main(["--result-file", str(ok_file)]) == 0

        degraded_file = tmp_path / "fail_cat.json"
        degraded_file.write_text(
            json.dumps(
                {
                    "summary_metrics": [
                        {"metric_name": "custom_response_quality", "mean_score": 0.90},
                        {"metric_name": "non_empty_structured_answer", "mean_score": 1.0},
                        {"metric_name": "agent_turn_count", "mean_score": 1.0},
                    ],
                    "category_metrics": {"diagnosis": 1.0, "refusal": 0.50},
                }
            ),
            encoding="utf-8",
        )
        assert mod.main(["--result-file", str(degraded_file)]) == 1
