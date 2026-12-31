# 数字科技部AI网关 · 2026 年度回顾

面向部门全景与 8 个业务组（云平台研发、测试、大数据、架构、产品、嵌入式、运营、端边产品）的交互式 2026 年度总结静态 Web 应用，基于 [CPA Usage Keeper](https://github.com/Willxup/cpa-usage-keeper)（MIT）的 WebGL2 千级卡片矩阵 3D 飞舞引擎、18 轨 CC0 弦乐/打击乐动态配乐与纯前端 PNG 海报渲染架构深度定制。

## 核心特性

- **9 套视角一键切换**：支持「全部门」全景与 8 个业务组独立视角切换（支持 URL `?scope=<team_key>` 参数定位指定小组）。
- **16 幕动效与专属定制**：保留封面、总量、陪伴天数天际线、24 小时花瓣、所有模型脊线、主力模型之河、缓存万花筒、工具贴纸、读与写冰山、峰值并发光速跑道、折算价值金币堆、最久等待沙漏、2026 年轮、24 项专属称号与总结海报，并新增 **8 大业务组能量版图（Squarified Treemap）** 与 **月度同行人数阶梯** 2 幕部门专属可视化。
- **动态配乐与数据音乐化**：内置 18 条 CC0 管弦乐/打击乐采样，换幕自动平滑增减声部，支持总结页「听这一年」按全年每日用量曲线实时演奏。
- **隐私与脱敏设计**：
  - 采集阶段即完成聚合脱敏，静态 JSON 中**零个人姓名、零邮箱、零 API Key、零 IP、零私密节点地址**；
  - 折算金额采用官方目录价（`total_cost`）体现等效价值，分享海报默认隐藏金额（提供切换开关）；
  - 真实导出的 `web/public/data/wrapped.json` 与编译产物 `web/dist/` 已纳入 `.gitignore`，仓库仅跟踪脱敏示例数据 `demo-wrapped.json`。

## 目录结构

| 路径 | 用途 |
| --- | --- |
| `collect_wrapped_2026.py` | 只读采集脚本：合并迁移前旧单库归档备份与现网 8 个业务组独立库，输出脱敏聚合 JSON |
| `test_collect_wrapped_2026.py` | 采集与归并逻辑单元测试 |
| `web/` | 纯静态 Vite + TypeScript + WebGL2 前端工程 |
| `web/scripts/build_font_subset.py` | 按当前中文文案与业务组名重建 Noto Sans SC 900 精简子集 (`hans.woff2`) |
| `web/scripts/generate_demo_bundle.py` | 生成无真实数据的演示包 (`public/data/demo-wrapped.json`) |

## 使用方式

### 1. 采集 2026 真实聚合数据（只读）

复用 `script/gateway/token-usage/daily/` 的既有采集配置与排除口径（自动排除内部测试账号、独立归口渠道及中转池重复记账）：

```sh
python3 script/gateway/wrapped-2026/collect_wrapped_2026.py \
  --year 2026 \
  --brand "数字科技部AI网关"
```

如需手工补充历史未匹配人员的归组，可在当前目录放置未入库的 `extra_team_mapping.local.csv`（列：`identifier,team_key`）后重跑。

### 2. 本地预览与静态构建

```sh
cd script/gateway/wrapped-2026/web
npm install
npm test
npm run build
npm run preview
```

若 `web/public/data/wrapped.json` 存在，页面优先加载真实数据；否则自动回退到脱敏演示包 `demo-wrapped.json`。构建完成后的 `web/dist/` 为纯静态目录，可直接部署至任意内网 Nginx 或静态文件托管服务。

### 3. 开源许可与致谢

完整第三方许可声明见 `web/public/third-party-notices.txt`（包含 CPA Usage Keeper MIT 许可、VSCO 2 CE CC0 音频采样、Sofia Sans / Noto Sans SC SIL OFL 1.1 字体与品牌图标许可）。
