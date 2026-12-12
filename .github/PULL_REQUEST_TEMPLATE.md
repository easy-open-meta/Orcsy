## Summary / 变更说明

<!-- What changed and why? Link the user-visible problem or feature. -->
<!-- 改了什么、为什么改？关联用户可见的问题或功能。 -->

## Related issue / 关联 Issue

<!-- e.g. Closes #123 -->
Closes #

## Changes / 主要改动

- 
- 

## Verification / 验证

<!-- Paste commands and results; note anything that could not be tested. -->
<!-- 粘贴实际运行的命令与结果；无法验证的项目请说明原因。 -->

- [ ] `uv run python tests/run_all.py --unit-only`
- [ ] `npx --yes pyright@1.1.390`
- [ ] Dashboard changed: `cd dashboard && npm run build`, then `uv run python tools/gen_page.py`
- [ ] Docs / CHANGELOG updated when behavior or configuration changed

## Risk and rollout / 风险与上线

<!-- Any migration, compatibility, security, or rollback notes. -->
<!-- 是否有配置/数据迁移、兼容性、安全或回滚注意事项？ -->

## Checklist / 检查清单

- [ ] One logical change in this PR / 本 PR 只包含一个逻辑改动
- [ ] Tests added or updated / 已新增或更新测试
- [ ] No API keys, tokens, private paths, or personal `config.yaml` / 不包含密钥、令牌、私有路径或个人配置
- [ ] UI changes include screenshots and were checked in light/dark themes and a narrow viewport / UI 改动附截图，并检查明暗主题与窄屏
- [ ] I have read and agree to follow the [Code of Conduct](../CODE_OF_CONDUCT.md) / 我已阅读并遵守[行为准则](../CODE_OF_CONDUCT.md)
