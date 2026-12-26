# latest/stable 更新通道（阶段④）设计（v1）

> 状态：**已实现（通道配置 + Release 选择 + 设置页 + 发布脚本 stable 标记）；晋级流程以说明标记为准**｜2026-12-05
> 关联：[`roadmap.md`](roadmap.md) §8（P1 发布）、[`design-release-quality-gaps.md`](design-release-quality-gaps.md)、
> [`updater.py`](../orcsy/updater/__init__.py)、[`release.py`](../build/release.py)

## 1. 定位

更新通道决定 **Orcsy 程序自身**在线检查/自动更新时选哪个 Release，不是受管项目的
依赖升级通道。默认 `latest`，保持旧行为；手动导入本地安装包不受通道限制。

| 通道 | 选择规则 | 适用 |
| --- | --- | --- |
| `latest` | 所有非草稿 Release 中**版本号最高**的（含预发行） | 尝鲜/快速获得修复 |
| `stable` | 说明（body）标注「发布通道：stable」的 Release 中版本号最高的 | 生产/长期运行 |

stable 无标记时明确报错提示，**不回退**到未标记版本，避免把候选版当稳定版。

## 2. 标记方式（方案 A）

同一个 Release、同一批附件，只在 Release 说明中加一行：

```markdown
发布通道：stable
```

- 发布 latest：正常发布 `V0.45.0`，不加标记；
- 晋级 stable：观察通过后编辑同一个 Release，追加这一行（附件/SHA256 不变）；
- 撤销 stable：删除该行；
- 晋级到新版本时，给新 Release 加标记，并移除旧版本的标记。

识别的标记（忽略大小写）：`发布通道：stable` / `发布通道: stable` /
`channel: stable` / `[stable]` / `orcsy-channel: stable`。

## 3. 客户端实现

`updater.check_update` 不再只请求 `/releases/latest`，改为拉取 releases 列表
（Gitee `/api/v1/repos/.../releases`、GitHub `/repos/.../releases`，每页 100，
最多 5 页）：

1. 过滤草稿与无法解析 tag 的条目；
2. `latest`：按 `parse_version(tag)` 取最大；
3. `stable`：先过滤说明带标记的条目，再取最大；无标记 → `UpdateError`；
4. 兼容只实现 `releases/latest` 的旧镜像：列表 404 时仅 `latest` 通道回退单条查询；
5. 附件选择、架构匹配、SHA256/digest 校验、下载/安装流程不变；
6. 返回结果新增 `channel`，检查日志与 `/api/state` 的 `update_cfg` 同步展示。

配置：`update.channel: latest | stable`（默认 latest），加载/保存/设置页/`/api/config`
均已接入；旧配置缺省 latest。

## 4. 发布辅助

`build/release.py`：

```bash
build.bat                                  # 只构建
uv run python build/release.py             # 发布 latest
uv run python build/release.py --channel stable   # 发布时直接写 stable 标记
uv run python build/release.py --promote   # 把当前版本已有 Release 标记为 stable（不重传）
```

手动在 Gitee 网页编辑 Release 说明加标记同样有效；CI 自动发布保持 latest，
stable 晋级是发布后的显式操作，不重新构建。

## 5. 验收

1. 旧配置无 `channel` → 加载为 latest，在线检查行为不变。
2. 假 Release 列表：latest 取最高版本；stable 取带标记的最高版本。
3. stable 无标记 → 明确报错（提示加标记或切 latest），不静默选择。
4. 标记变体（中文冒号/英文冒号/`[stable]`）均识别。
5. 手动导入本地包不受通道限制（既有升/降级语义不变）。
6. 设置页可切换通道并保存；`/api/state` 回显。

## 6. 已知边界与后续

- 列表分页最多 5×100 条；超长历史仓库的 stable 标记若在更早页会找不到（可后续按
  时间倒序分页或增加页数）。
- stable 标记是说明文本约定，不是 Gitee 原生字段；编辑说明即可晋级/撤销。
- 尚未实现“上一可用版本记录 + 一键回退”，当前回退仍用手动导入旧包。
- 通道只影响程序自更新；受管项目的依赖升级通道不在此范围。
