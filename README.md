# 秘鲁 GRE-T 车牌归属与转包合规自动核对系统

基于 **Python + Streamlit + Playwright + SQLite + OpenPyXL** 开发的本地 Web 应用，用于批量核对秘鲁 SUNAT **Guía de Remisión Electrónica - Transportista (GRE-T, Tipo 31)** 的车牌 MTC 登记归属、资质状态（`Habilitado` / `Vigente Hasta` / `N° Constancia`）及转包合规性。

## 功能特性

1. **双模式数据导入**
   - **模式 A（XML 批量解析）**：支持一次上传多份 SUNAT UBL 2.1 GRE-T `.xml` 文件（或一键加载 `samples/` 目录样本），自动提取单号、开具方 RUC/名称、主车牌、挂车牌、XML 转包方 RUC/名称及 XML 申报 TUCE。
   - **模式 B（Excel / CSV 列映射）**：支持 `.xlsx` / `.xls` / `.csv`，提供智能列名猜测与下拉框手动列映射（支持可选行级签约供应商 RUC 覆盖）。
2. **本地 SQLite 缓存（`data/mtc_cache.db`）**
   - 自动缓存已查车牌（默认 TTL 15 天，可自定义 1–90 天），重复车牌直接读库；支持一键**强制刷新 MTC 数据**与清空缓存。
3. **MTC 批量查询与防限流**
   - 主车牌与挂车牌自动去重并清洗连字符 `-`，通过 Playwright 顺序访问 MTC 官网（`Frm_rep_intra_mercancia.aspx` → `display.aspx` → `datos.aspx`），默认请求间隔 1.5 秒，支持多授权抓取、超时自动重试与实时进度条。
4. **5 大合规场景规则引擎**
   - `✅ 自有正常`：`GRE开具方 == MTC车牌所属 == 签约供应商A`
   - `✅ 合规转包`：`GRE开具方 == MTC车牌所属(B)` 且 `XML转包方 == 签约供应商A`
   - `⚠️ 漏填转包方` / `⚠️ 转包方不符`：`GRE开具方 == MTC车牌所属(B)` 但 `B != A` 且转包方为空或不等于 A
   - `❌ 高风险不符`：`GRE开具方 != MTC车牌所属`（提示应由 B 开具并注明 A 转包）
   - `❌ MTC无记录/失效`：未查到记录、状态非 `Habilitado` 或已过期
5. **可视化看板与一键导出彩色 Excel**
   - 顶部统计卡片 + 结论筛选 + 关键词搜索；使用 `openpyxl` 导出带红/黄/绿底色的明细表与汇总统计表。

## 快速启动

```bash
pip install -r requirements.txt
playwright install chromium
streamlit run app.py
```

## 运行自动化测试

```bash
pytest -v
```
