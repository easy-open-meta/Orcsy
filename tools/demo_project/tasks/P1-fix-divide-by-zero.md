---
title: divide 在除数为 0 时抛出清晰的 ValueError
priority: P1
status: open
labels: [bug]
assignee:
---

## 现象

`divide(1, 0)` 直接抛 `ZeroDivisionError`，调用方拿不到可读的错误信息。

## 期望

- 除数为 0 时抛出 `ValueError("division by zero")`。
- 在 `test_calc.py` 增加覆盖该场景的单元测试。
- 不改变 `divide(6, 3)` 的正常行为。

## 验收标准

- [ ] `divide(1, 0)` raises `ValueError`
- [ ] `python -m unittest -q` 通过
