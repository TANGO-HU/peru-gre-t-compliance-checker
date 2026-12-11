"""Streamlit web application for Peru GRE-T vehicle ownership & subcontracting compliance checks."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from config import (
    ALL_CONCLUSIONS,
    DB_PATH,
    DEFAULT_CACHE_TTL_DAYS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_REQUEST_DELAY_SEC,
    DEFAULT_TIMEOUT_MS,
    RISK_HIGH,
    RISK_OK,
    RISK_WARN,
    SAMPLES_DIR,
)
from modules.cache_db import MTCCacheDB
from modules.compliance_engine import evaluate_batch, summarize_results
from modules.excel_exporter import export_audit_to_excel
from modules.models import AuditResult, GRERecord
from modules.mtc_scraper import MTCScraper
from modules.normalizer import normalize_plate, parse_ruc_list
from modules.tabular_loader import (
    NONE_OPTION,
    dataframe_to_gre_records,
    guess_column_mapping,
    read_tabular_bytes,
)
from modules.xml_parser import load_xml_samples_from_dir, parse_gre_xml_files

st.set_page_config(
    page_title="秘鲁 GRE-T 车牌归属与转包合规核对系统",
    page_icon="🚛",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
.kpi-card {
    border-radius: 10px;
    padding: 16px 18px;
    background: #ffffff;
    border: 1px solid #e5e7eb;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
    min-height: 150px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
}
.kpi-title {
    font-size: 0.88rem;
    color: #4b5563;
    margin-bottom: 6px;
    font-weight: 600;
}
.kpi-value {
    font-size: 2rem;
    font-weight: 700;
    line-height: 1.1;
}
.kpi-sub {
    font-size: 0.8rem;
    color: #6b7280;
    margin-top: 4px;
}
.kpi-total { border-top: 4px solid #1f4e78; }
.kpi-ok { border-top: 4px solid #16a34a; }
.kpi-warn { border-top: 4px solid #d97706; }
.kpi-high { border-top: 4px solid #dc2626; }
.kpi-total .kpi-value { color: #1f4e78; }
.kpi-ok .kpi-value { color: #15803d; }
.kpi-warn .kpi-value { color: #b45309; }
.kpi-high .kpi-value { color: #b91c1c; }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def _get_cache_db() -> MTCCacheDB:
    return MTCCacheDB(DB_PATH)


def _collect_unique_plates(records: list[GRERecord]) -> list[str]:
    plates: set[str] = set()
    for rec in records:
        if rec.main_plate:
            plates.add(normalize_plate(rec.main_plate))
        for tp in rec.trailer_plates:
            norm = normalize_plate(tp)
            if norm:
                plates.add(norm)
    return sorted(plates)


def _style_audit_dataframe(df: pd.DataFrame):
    def _row_style(row: pd.Series) -> list[str]:
        risk = row.get("风险等级", "")
        if risk == RISK_HIGH:
            return ["background-color: #FFC7CE; color: #9C0006"] * len(row)
        if risk == RISK_WARN:
            return ["background-color: #FFEB9C; color: #9C6500"] * len(row)
        if risk == RISK_OK:
            return ["background-color: #C6EFCE; color: #006100"] * len(row)
        return [""] * len(row)

    return df.style.apply(_row_style, axis=1)


def _render_kpi_cards(summary: dict[str, int]) -> None:
    total = summary["total"]
    ok_cnt = summary["ok"]
    warn_cnt = summary["warn"]
    high_cnt = summary["high"]

    def _pct(val: int) -> str:
        return f"{(val / total * 100):.1f}%" if total else "0.0%"

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(
            f"""
            <div class="kpi-card kpi-total">
                <div class="kpi-title">📋 核对总单数</div>
                <div class="kpi-value">{total}</div>
                <div class="kpi-sub">已全部完成规则判定</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f"""
            <div class="kpi-card kpi-ok">
                <div class="kpi-title">✅ 正常（自有 / 合规转包）</div>
                <div class="kpi-value">{ok_cnt}</div>
                <div class="kpi-sub">占比 {_pct(ok_cnt)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            f"""
            <div class="kpi-card kpi-warn">
                <div class="kpi-title">⚠️ 警告（漏填/不符转包方）</div>
                <div class="kpi-value">{warn_cnt}</div>
                <div class="kpi-sub">占比 {_pct(warn_cnt)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            f"""
            <div class="kpi-card kpi-high">
                <div class="kpi-title">❌ 高风险异常（主体不符/MTC失效）</div>
                <div class="kpi-value">{high_cnt}</div>
                <div class="kpi-sub">占比 {_pct(high_cnt)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def _render_sidebar(cache_db: MTCCacheDB) -> dict:
    with st.sidebar:
        st.header("⚙️ 核对参数配置")

        contracted_ruc_raw = st.text_input(
            "签约供应商 A 的 RUC（必填）",
            value=st.session_state.get("contracted_ruc_raw", "20100039207"),
            placeholder="例如：20100039207（多个请用逗号分隔）",
            help="输入与贵司签约的主物流供应商 RUC（支持逗号分隔多个签约供应商白名单）。若 Excel 模式下映射了行级签约供应商列，将优先使用行级值。",
        )
        st.session_state["contracted_ruc_raw"] = contracted_ruc_raw
        contracted_rucs = parse_ruc_list(contracted_ruc_raw)
        if contracted_rucs:
            st.caption(f"已识别签约 RUC：{', '.join(contracted_rucs)}")
        else:
            st.warning("请输入至少 1 个签约供应商 RUC（或在 Excel 中映射行级列）。")

        st.divider()
        st.subheader("🌐 MTC 查询与缓存策略")

        force_refresh = st.checkbox(
            "强制刷新 MTC 数据",
            value=False,
            help="勾选后忽略本地 SQLite 缓存，重新从 MTC 官网抓取最新数据并更新缓存。",
        )
        ttl_days = st.number_input(
            "本地缓存有效期（天）",
            min_value=1,
            max_value=90,
            value=DEFAULT_CACHE_TTL_DAYS,
            step=1,
        )
        delay_sec = st.slider(
            "MTC 请求防限流间隔（秒）",
            min_value=0.5,
            max_value=5.0,
            value=DEFAULT_REQUEST_DELAY_SEC,
            step=0.5,
        )
        timeout_sec = st.number_input(
            "单次查询超时（秒）",
            min_value=10,
            max_value=90,
            value=int(DEFAULT_TIMEOUT_MS / 1000),
            step=5,
        )
        strict_trailer_check = st.checkbox(
            "挂车异常联动升级整单风险",
            value=False,
            help="系统默认同时查询挂车牌并在独立列展示核查备注；开启此项后，若主车正常但挂车在 MTC 无记录/失效/归属不符，将同步升级整单风险级别。",
        )

        st.divider()
        st.subheader("💾 本地 SQLite 缓存")
        stats = cache_db.get_stats(ttl_days=int(ttl_days))
        m1, m2 = st.columns(2)
        m1.metric("已缓存车牌", stats["total"])
        m2.metric(f"{int(ttl_days)}天内有效", stats["fresh"])
        if stats["latest_queried_at"]:
            st.caption(f"最近写入：{str(stats['latest_queried_at'])[:19]} UTC")

        with st.expander("查看已缓存车牌明细"):
            cached_rows = cache_db.list_all_cached(limit=200)
            if cached_rows:
                st.dataframe(pd.DataFrame(cached_rows), width="stretch", height=220)
            else:
                st.info("暂无缓存记录。")

        if st.button("🗑️ 清空本地缓存", width="stretch"):
            deleted = cache_db.clear_cache()
            st.success(f"已清空 {deleted} 条缓存记录。")
            st.rerun()

    return {
        "contracted_rucs": contracted_rucs,
        "force_refresh": force_refresh,
        "ttl_days": int(ttl_days),
        "delay_sec": float(delay_sec),
        "timeout_ms": int(timeout_sec) * 1000,
        "strict_trailer_check": strict_trailer_check,
    }


def _render_import_section() -> list[GRERecord]:
    st.subheader("1️⃣ 导入 GRE-T 数据（双模式）")
    tab_xml, tab_table = st.tabs(
        ["📄 模式 A：批量上传 GRE-T 原始 .xml", "📊 模式 B：上传 .xlsx / .csv 表格（手动列映射）"]
    )

    loaded_records: list[GRERecord] = []

    with tab_xml:
        col_up, col_sample = st.columns([2.4, 1.6])
        with col_up:
            uploaded_xmls = st.file_uploader(
                "选择或拖拽一个或多个 SUNAT UBL 2.1 GRE-T (.xml) 文件",
                type=["xml"],
                accept_multiple_files=True,
                key="xml_uploader",
            )
        with col_sample:
            sample_files = sorted(SAMPLES_DIR.glob("*.xml")) if SAMPLES_DIR.exists() else []
            st.markdown("<div style='height: 28px'></div>", unsafe_allow_html=True)
            use_samples = st.checkbox(
                f"载入 samples/ 样本 ({len(sample_files)} 份)",
                value=False,
                disabled=(len(sample_files) == 0),
                help="直接读取项目 samples/ 目录下的 .xml 示例文件进行测试。",
            )

        xml_records: list[GRERecord] = []
        xml_errors: list[tuple[str, str]] = []

        if uploaded_xmls:
            payload = [(f.name, f.getvalue()) for f in uploaded_xmls]
            recs, errs = parse_gre_xml_files(payload)
            xml_records.extend(recs)
            xml_errors.extend(errs)

        if use_samples:
            s_recs, s_errs = load_xml_samples_from_dir(SAMPLES_DIR)
            xml_records.extend(s_recs)
            xml_errors.extend(s_errs)

        if xml_errors:
            with st.expander(f"⚠️ 有 {len(xml_errors)} 个 XML 文件解析失败", expanded=True):
                for fname, err in xml_errors:
                    st.error(f"`{fname}`：{err}")

        if xml_records:
            preview_df = pd.DataFrame(
                [
                    {
                        "来源文件": r.source_file,
                        "GRE单号": r.gre_number,
                        "开具日期": r.issue_date,
                        "开具方RUC": r.issuer_ruc,
                        "开具方名称": r.issuer_name,
                        "主车牌": r.main_plate,
                        "挂车牌": ", ".join(r.trailer_plates),
                        "XML转包方RUC": r.subcontractor_ruc,
                        "XML申报TUCE": r.xml_tuce,
                        "解析提示": "；".join(r.parse_warnings),
                    }
                    for r in xml_records
                ]
            )
            st.success(f"模式 A 已成功解析 **{len(xml_records)}** 份 GRE-T XML 单据。")
            st.dataframe(preview_df, width="stretch", height=220)
            loaded_records = xml_records

    with tab_table:
        uploaded_table = st.file_uploader(
            "上传已提取的 GRE-T 汇总表（支持 .xlsx / .xls / .csv）",
            type=["xlsx", "xls", "csv"],
            key="table_uploader",
        )
        if uploaded_table is not None:
            try:
                raw_df = read_tabular_bytes(uploaded_table.getvalue(), uploaded_table.name)
            except Exception as exc:
                st.error(f"表格读取失败：{exc}")
                raw_df = None

            if raw_df is not None and not raw_df.empty:
                st.caption(f"已读取 `{uploaded_table.name}`，共 {len(raw_df)} 行 × {len(raw_df.columns)} 列。请确认字段列映射：")
                cols = list(raw_df.columns)
                options = [NONE_OPTION] + cols
                guessed = guess_column_mapping(cols)

                def _default_idx(field: str) -> int:
                    val = guessed.get(field)
                    return options.index(val) if val in options else 0

                r1c1, r1c2, r1c3, r1c4 = st.columns(4)
                map_gre = r1c1.selectbox("GRE单号 *", options, index=_default_idx("gre_number"))
                map_issuer = r1c2.selectbox("GRE开具方RUC *", options, index=_default_idx("issuer_ruc"))
                map_plate = r1c3.selectbox("主车牌 *", options, index=_default_idx("main_plate"))
                map_trailer = r1c4.selectbox("挂车牌（可选）", options, index=_default_idx("trailer_plates"))

                r2c1, r2c2, r2c3, r2c4 = st.columns(4)
                map_sub = r2c1.selectbox("XML转包方RUC（可选）", options, index=_default_idx("subcontractor_ruc"))
                map_issuer_name = r2c2.selectbox("开具方名称（可选）", options, index=_default_idx("issuer_name"))
                map_date = r2c3.selectbox("开具日期（可选）", options, index=_default_idx("issue_date"))
                map_contracted = r2c4.selectbox(
                    "签约供应商RUC（行级覆盖，可选）",
                    options,
                    index=_default_idx("contracted_ruc_override"),
                )

                mapping = {
                    "gre_number": map_gre,
                    "issuer_ruc": map_issuer,
                    "main_plate": map_plate,
                    "trailer_plates": map_trailer,
                    "subcontractor_ruc": map_sub,
                    "issuer_name": map_issuer_name,
                    "issue_date": map_date,
                    "contracted_ruc_override": map_contracted,
                }

                if map_issuer == NONE_OPTION or map_plate == NONE_OPTION:
                    st.warning("请至少映射【GRE开具方RUC】与【主车牌】两列。")
                else:
                    table_records = dataframe_to_gre_records(
                        raw_df, mapping=mapping, source_name=uploaded_table.name
                    )
                    st.success(f"模式 B 已映射 **{len(table_records)}** 条 GRE-T 记录。")
                    preview_df = pd.DataFrame(
                        [
                            {
                                "GRE单号": r.gre_number,
                                "开具日期": r.issue_date,
                                "开具方RUC": r.issuer_ruc,
                                "主车牌": r.main_plate,
                                "挂车牌": ", ".join(r.trailer_plates),
                                "XML转包方RUC": r.subcontractor_ruc,
                                "行级签约供应商RUC": r.contracted_ruc_override,
                            }
                            for r in table_records[:20]
                        ]
                    )
                    st.dataframe(preview_df, width="stretch", height=200)
                    # If user uploaded a table (and no XML records or wants table), prioritize active data
                    if not loaded_records:
                        loaded_records = table_records
                    else:
                        merge_choice = st.radio(
                            "检测到模式 A 与模式 B 同时有数据，请选择本次核对数据源：",
                            ["仅核对模式 A (XML)", "仅核对模式 B (表格)", "合并两者一起核对"],
                            horizontal=True,
                        )
                        if merge_choice == "仅核对模式 B (表格)":
                            loaded_records = table_records
                        elif merge_choice == "合并两者一起核对":
                            loaded_records = loaded_records + table_records

    return loaded_records


def _render_results_section(results: list[AuditResult]) -> None:
    st.divider()
    st.subheader("3️⃣ 合规核对结果与报告导出")

    summary = summarize_results(results)
    _render_kpi_cards(summary)
    st.markdown("<div style='height: 14px'></div>", unsafe_allow_html=True)

    # Filter toolbar
    present_conclusions = [c for c in ALL_CONCLUSIONS if any(r.conclusion == c for r in results)]
    f1, f2, f3 = st.columns([3, 2, 1])
    selected_conclusions = f1.multiselect(
        "按核对结论筛选",
        options=ALL_CONCLUSIONS,
        default=present_conclusions,
    )
    keyword = f2.text_input(
        "关键词搜索（单号 / 车牌 / RUC / 公司名）",
        placeholder="例如：A6G989 或 V001 或 20100039207",
    ).strip().lower()
    only_trailer = f3.checkbox("仅看含挂车单据", value=False)

    filtered: list[AuditResult] = []
    for res in results:
        if selected_conclusions and res.conclusion not in selected_conclusions:
            continue
        if only_trailer and not res.trailer_plates_str:
            continue
        if keyword:
            haystack = " ".join(
                [
                    res.gre_number,
                    res.issuer_ruc,
                    res.issuer_name,
                    res.main_plate,
                    res.trailer_plates_str,
                    res.mtc_owner_ruc,
                    res.mtc_owner_name,
                    res.subcontractor_ruc,
                    res.audit_detail,
                ]
            ).lower()
            if keyword not in haystack:
                continue
        filtered.append(res)

    st.caption(f"当前显示 **{len(filtered)}** / {len(results)} 条记录")

    if filtered:
        df_show = pd.DataFrame([r.to_display_dict() for r in filtered])
        st.dataframe(
            _style_audit_dataframe(df_show),
            width="stretch",
            height=420,
        )
    else:
        st.info("当前筛选条件下没有匹配的记录。")

    # Export buttons
    ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    e1, e2, _ = st.columns([1.4, 1.4, 2])
    with e1:
        full_xlsx = export_audit_to_excel(results)
        st.download_button(
            label=f"📥 导出全部核对报告 ({len(results)} 条 .xlsx)",
            data=full_xlsx,
            file_name=f"GRE_T_合规核对报告_{ts_str}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
            width="stretch",
        )
    with e2:
        if len(filtered) != len(results) and filtered:
            filt_xlsx = export_audit_to_excel(filtered)
            st.download_button(
                label=f"📥 仅导出当前筛选结果 ({len(filtered)} 条 .xlsx)",
                data=filt_xlsx,
                file_name=f"GRE_T_筛选结果_{ts_str}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )


def main() -> None:
    cache_db = _get_cache_db()
    cfg = _render_sidebar(cache_db)

    st.title("🚛 秘鲁 GRE-T 车牌归属与转包合规自动核对系统")
    st.caption(
        "自动提取 SUNAT Guía de Remisión Electrónica - Transportista (Tipo 31) 数据，实时对接秘鲁 MTC 货运车辆登记库（带本地 SQLite 缓存与防限流），核查开具主体、车牌归属与转包合规性。"
    )

    with st.expander("📖 查看 5 大合规判定规则说明"):
        st.markdown(
            """
            - **场景 1（✅ 自有正常）**：`GRE开具方 == MTC车牌所属 == 签约供应商A`
            - **场景 2（✅ 合规转包）**：`GRE开具方 == MTC车牌所属(B)` 且 `B ≠ A`，且 `XML转包方 == 签约供应商A`
            - **场景 3（⚠️ 漏填转包方 / 转包方不符）**：`GRE开具方 == MTC车牌所属(B)` 且 `B ≠ A`，但 `XML转包方为空`（或填报的转包方不等于 A）
            - **场景 4（❌ 高风险不符）**：`GRE开具方 != MTC车牌所属(B)`（系统将自动提示：应由 B 开具 GRE-T 并注明 A 转包）
            - **场景 5（❌ MTC无记录/失效）**：MTC 无此车牌记录、状态非 `Habilitado/Vigente`、授权已过期或查询失败
            """
        )

    records = _render_import_section()

    if records:
        st.divider()
        st.subheader("2️⃣ MTC 批量查询与合规核对")

        unique_plates = _collect_unique_plates(records)
        cached_hits = cache_db.get_plates_bulk(
            unique_plates,
            ttl_days=cfg["ttl_days"],
            force_refresh=cfg["force_refresh"],
        )
        need_live = len(unique_plates) - len(cached_hits)
        est_sec = round(need_live * (cfg["delay_sec"] + 3.0), 1)

        info1, info2, info3, info4 = st.columns(4)
        info1.metric("待核对单据数", len(records))
        info2.metric("去重车牌总数（含挂车）", len(unique_plates))
        info3.metric("预计缓存直接命中", len(cached_hits))
        info4.metric("需联网查询 MTC", f"{need_live} 辆（约 {est_sec}s）")

        has_any_contracted = bool(cfg["contracted_rucs"]) or any(
            r.contracted_ruc_override for r in records
        )

        if st.button(
            "🚀 开始自动核对 MTC 与转包合规性",
            type="primary",
            disabled=not has_any_contracted,
            width="stretch",
        ):
            progress_bar = st.progress(0.0)
            status_box = st.empty()
            stats_box = st.empty()

            def _on_progress(
                current: int,
                total: int,
                plate: str,
                message: str,
                stats: dict[str, int],
            ) -> None:
                ratio = (current / total) if total else 1.0
                progress_bar.progress(min(max(ratio, 0.0), 1.0))
                status_box.info(message)
                stats_box.caption(
                    f"进度：{current}/{total} | 缓存命中：{stats['cache_hits']} | "
                    f"实时查询成功：{stats['live_ok']} | 失败：{stats['live_failed']}"
                )

            scraper = MTCScraper(
                timeout_ms=cfg["timeout_ms"],
                max_retries=DEFAULT_MAX_RETRIES,
                delay_sec=cfg["delay_sec"],
                headless=True,
            )

            with st.spinner("正在执行车牌去重、缓存检索与 MTC 顺序查询..."):
                mtc_map = scraper.batch_query_plates(
                    plates=unique_plates,
                    cache_db=cache_db,
                    ttl_days=cfg["ttl_days"],
                    force_refresh=cfg["force_refresh"],
                    progress_callback=_on_progress,
                )

            audit_results = evaluate_batch(
                records=records,
                global_contracted_rucs=cfg["contracted_rucs"],
                mtc_map=mtc_map,
                strict_trailer_check=cfg["strict_trailer_check"],
            )
            st.session_state["audit_results"] = audit_results
            progress_bar.progress(1.0)
            status_box.success("✅ 全部车牌查询与合规规则判定已完成！")
            st.rerun()

    if st.session_state.get("audit_results"):
        _render_results_section(st.session_state["audit_results"])


if __name__ == "__main__":
    main()
