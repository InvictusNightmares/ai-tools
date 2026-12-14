# Apify Store 只读选品扫描器

通过 Apify 公开只读接口（`https://api.apify.com/v2/store` 与 `https://api.apify.com/v2/acts/<id>`，无需 API Key）自动筛出**有真实月活与付费意愿、但现有竞品很弱**的细分缺口：

- 30 天运行失败/超时率偏高（`FAILED + TIMED-OUT`）
- 用户评分偏低或高调用零评论
- 长期未构建（`taggedBuilds.latest.finishedAt` 距今超过 120/180/365 天）或已废弃
- 采用高门槛按月订阅（`FLAT_PRICE_PER_MONTH`），适合用按次付费（`PAY_PER_EVENT`）+ MCP 降维替代

自动排除 `apify/` 官方自营与通用大型社交/搜索红海，仅使用 Python 3 标准库，自动遵循 `HTTP_PROXY` / `HTTPS_PROXY`（可直接在本机或 `agentbox` 青龙/定时任务中运行）。

## 用法

```bash
# 运行离线单元测试
python3 -m unittest discover -s script/apify-opportunity-scanner -p 'test_*.py' -v

# 默认扫描（Top 1000 热门目录 + 23 个细分赛道关键词，精选 140 个深度拉取成败率与构建时间）
python3 script/apify-opportunity-scanner/scan_store.py

# 自定义关键词只扫中国供应链/跨境/ATS
python3 script/apify-opportunity-scanner/scan_store.py \
  --pages 0 \
  --queries 1688 xiaohongshu rednote taobao xianyu greenhouse lever ashby
```

输出文件默认保存在 `script/apify-opportunity-scanner/output/`（已写入本目录 `.gitignore`）：
- `opportunities.md`：全站弱竞品 Top 20 + 细分赛道 Top 15 Markdown 报告
- `opportunities.csv`：全部深度采样候选明细（便于筛选排序）
- `opportunities.json`：完整结构化快照
