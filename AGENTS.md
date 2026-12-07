# RemoteWindowsControl

- 代码提交、PR 合并、同步与共享边界遵守 [CONTRIBUTING.md](CONTRIBUTING.md)。历史任务授权、私人账号及生产数据权限不随源码共享转移给其他成员或 Agent。

## 合并前验证

向 `main` 的改动通过 PR 提交。在 Windows 执行 Python 单测、`tests/Test-Student.ps1` 和 `tests/Test-UniversalPairing.ps1`。运行时、依赖、打包与连接生命周期变化还要用已校验的构建依赖执行 Build-Runtime.ps1 及对应隔离运行时测试。 仅在当前候选提交的 GitHub Actions 检查 `pr-gate` 成功、没有冲突或有效的变更请求时合并。更新候选提交后重新验证。
