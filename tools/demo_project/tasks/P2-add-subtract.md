---
title: 新增 subtract 函数与单元测试
priority: P2
status: open
labels: [feature]
assignee:
---

## 需求

在 `calc.py` 增加 `subtract(a, b)`，返回 `a - b`。

## 验收标准

- [ ] `subtract(5, 3) == 2`
- [ ] `subtract(3, 5) == -2`
- [ ] `test_calc.py` 覆盖正数与负数结果
- [ ] `python -m unittest -q` 通过
