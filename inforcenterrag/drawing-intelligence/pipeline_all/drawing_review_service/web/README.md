# 内置 Demo 页面（非独立前端工程）

本目录是 **review-gateway 自带的示例 UI**，用于本地演示与调试，**不是**必须单独部署的前端项目。

| 文件 | 说明 |
|------|------|
| `index.html` | 单页壳：Tab 切换（新建任务 / 解析 / 报告 / 历史 / 规则 / 配置 / 标准） |
| `static/app.js` | 全部交互逻辑，通过 `fetch('/api/...')` 调 gateway |
| `static/style.css` | 样式 |

## 架构关系

```
浏览器 ──► review-gateway（本目录静态页 + /api/*）
              ├──► text-extract-service（文本解析）
              ├──► dimension-service（标注解析 + 规则编辑器 schema）
              ├──► audit-model-service（自然语言规则审核）
              ├──► audit-engine-service（结构化规则代码审核）
              └──► Redis + Worker（异步任务）
```

- **你自己用**：继续 `python -m drawing_review_service` 启动 gateway，浏览器打开 `/` 即可。
- **别人写前端**：只需对接 gateway 的 REST API，**不必** fork 或复制本目录；详见  
  `drawing-intelligence/docs/engineering/review-gateway-api.md`。
- **Swagger**：gateway 启动后访问 `/docs` 可看自动生成的接口列表。
- **审核分流**：由规则类别自动决定；报告页展示「模型审核 / 代码审核」徽章。

## 说明

- 无构建步骤（无 Vite/Webpack），改完 JS 刷新浏览器即可（注意 CSS/JS 的 `?v=` 缓存参数）。
- `app.js` 体积较大，属历史累积；功能上以「能用、好改」为主，未按现代前端工程拆分模块。
- 若将来需要专业前端团队接手，可将本目录作为**交互与接口参考**，在新仓库重写 UI，仍只调 `/api/*`。
