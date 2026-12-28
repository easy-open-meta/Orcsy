"""外部技能来源扫描容错自检：单个受保护装入点不得拖垮整个来源。

模拟 Windows 扫描目录联接时出现的 WinError 448（ERROR_UNTRUSTED_MOUNT_POINT）：
- 无法直接遍历的链接条目改走 os.readlink 的目标路径，技能仍可见、可导入；
- 真正无法访问的条目只跳过自身，同来源其它技能不受影响。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.runtime.skills import import_skill, scan_source_dir


def _write_skill(d: Path, name: str) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {name} 描述\n---\n\n# {name}\n",
        encoding="utf-8",
    )


def _make_dir_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            check=True, capture_output=True,
        )
    else:
        os.symlink(target, link, target_is_directory=True)


def check_scan_and_import() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="skillscan-"))
    try:
        base = tmp / "sources"
        base.mkdir()
        shared = tmp / "shared"
        lib = tmp / "lib"
        plain = base / "plain-skill"
        blocked = base / "blocked-dir"
        link = base / "linked-skill"
        target = shared / "linked-skill"
        _write_skill(plain, "plain-skill")
        _write_skill(blocked, "blocked-skill")
        _write_skill(target, "linked-skill")
        _make_dir_link(link, target)

        real_is_dir = Path.is_dir

        def fake_is_dir(self: Path) -> bool:
            if self in (blocked, link):
                raise OSError(448, "untrusted mount point", str(self))
            return real_is_dir(self)

        with mock.patch.object(Path, "is_dir", fake_is_dir):
            group = scan_source_dir("测试来源", base, target=lib)
            assert group is not None, "单个坏条目不应让整个来源被跳过"
            skills = {k["name"]: k for k in group["skills"]}
            assert list(skills) == ["linked-skill", "plain-skill"], skills
            assert "blocked-skill" not in skills, skills
            assert Path(skills["linked-skill"]["path"]) == target, skills
            assert skills["plain-skill"]["path"] == str(plain), skills

            # 从链接目标路径导入（扫描结果给的就是目标路径）
            s = import_skill(Path(skills["linked-skill"]["path"]), lib)
            assert s.name == "linked-skill" and not s.error, s
            # 手动选择受保护链接目录导入时也同样退回目标路径
            lib2 = tmp / "lib2"
            s2 = import_skill(link, lib2)
            assert s2.name == "linked-skill" and not s2.error, s2
            assert (lib2 / "linked-skill" / "SKILL.md").is_file()
        print("ok: 技能来源扫描按条目容错（WinError 448 链接回退目标、坏条目不影响其它技能）")
    finally:
        # 先移除链接再删临时目录，避免 Windows 清理联接时误删目标
        try:
            for p in (tmp / "sources" / "linked-skill",):
                if p.exists() or p.is_symlink():
                    if os.name == "nt":
                        p.rmdir()
                    else:
                        p.unlink()
        except OSError:
            pass
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    check_scan_and_import()


if __name__ == "__main__":
    main()
