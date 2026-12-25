# dsh-plugin-embedded-agent-desktop

embedded-agent Desktop 的预置外观层（DSH bundle）：

- `cordis.patch.yml`：把 `system-prompt` 的部署人格前缀替换为嵌入式开发专家人格；停用上游 `ui-brand-official` 行；
- `client.js`：占用 `sidebar.brand.mark`、`sidebar.brand.name`、`conversation.hero.brand.mark` 三个品牌槽位；
- `index.js`：Host 半边的空实现，仅用于 bundle 组合。

与 `dsh-plugin-embedded-agent`（23 个技能）配合使用，由桌面应用首启预置。
