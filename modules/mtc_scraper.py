"""MTC cargo transport registry scraper supporting lightweight HTTP (default) and optional Playwright."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Callable

import requests
from lxml import html as lxml_html

from config import (
    DEFAULT_CACHE_TTL_DAYS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_REQUEST_DELAY_SEC,
    DEFAULT_TIMEOUT_MS,
    MTC_DETAIL_URL,
    MTC_DISPLAY_URL,
    MTC_QUERY_URL,
)
from modules.cache_db import MTCCacheDB
from modules.models import MTCAuthRecord, MTCQueryResult
from modules.normalizer import (
    clean_html_text,
    evaluate_mtc_validity,
    normalize_plate,
    normalize_ruc,
    parse_mtc_date,
)

ProgressCallback = Callable[[int, int, str, str, dict[str, int]], None]

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


def _pick_primary_auth(records: list[MTCAuthRecord]) -> MTCAuthRecord | None:
    """Choose the best representative MTC authorization when a plate has multiple entries."""
    if not records:
        return None

    def _sort_key(rec: MTCAuthRecord) -> tuple[int, int, int, int]:
        exp = parse_mtc_date(rec.vigente_hasta)
        exp_ord = exp.toordinal() if exp else 0
        is_cng = 1 if "cng" in rec.codigo.lower() or "general" in rec.modalidad.lower() else 0
        return (
            1 if rec.is_valid else 0,
            1 if rec.constancia_tuce else 0,
            is_cng,
            exp_ord,
        )

    return max(records, key=_sort_key)


class MTCScraper:
    """Sequential MTC registry scraper with rate limiting, retries, and SQLite caching.

    Uses pure HTTP (`requests` + `lxml`) by default so packaged Windows `.exe` builds need
    zero browser binaries (~45MB instead of ~450MB), with optional Playwright backend support.
    """

    def __init__(
        self,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        delay_sec: float = DEFAULT_REQUEST_DELAY_SEC,
        headless: bool = True,
        backend: str = "http",
    ) -> None:
        self.timeout_ms = timeout_ms
        self.timeout_sec = max(5.0, timeout_ms / 1000.0)
        self.max_retries = max_retries
        self.delay_sec = delay_sec
        self.headless = headless
        self.backend = backend

    # ------------------------------------------------------------------
    # Lightweight pure-HTTP backend (default, zero Chromium required)
    # ------------------------------------------------------------------
    def _parse_detail_html(self, html_text: str, norm_plate: str) -> MTCAuthRecord:
        doc = lxml_html.fromstring(html_text)

        def _by_id(elem_id: str) -> str:
            nodes = doc.xpath(f"//*[@id='{elem_id}']")
            return clean_html_text(nodes[0].text_content()) if nodes else ""

        codigo = _by_id("lblCodigo")
        razon_social = _by_id("lblRazonSocial")
        ruc = normalize_ruc(_by_id("lblRuc"))
        modalidad = _by_id("lblModalidad")
        estado = _by_id("lblEstado")
        vigencia = _by_id("lblVigencia")
        is_valid, validity_reason = evaluate_mtc_validity(estado, vigencia)

        vehicle: dict[str, str] = {}
        rows = doc.xpath(
            "//form[@id='frmDatos']//tr[contains(concat(' ', normalize-space(@class), ' '), ' textDisplay ')]"
        )
        for row in rows:
            cells = [clean_html_text(td.text_content()) for td in row.xpath("./td")]
            if len(cells) >= 3 and normalize_plate(cells[1]) == norm_plate:
                vehicle = {
                    "placa": normalize_plate(cells[1]),
                    "constancia_tuce": cells[2] if len(cells) > 2 else "",
                    "categoria": cells[3] if len(cells) > 3 else "",
                    "serie_chasis": cells[4] if len(cells) > 4 else "",
                    "anio_fabricacion": cells[5] if len(cells) > 5 else "",
                    "ejes": cells[6] if len(cells) > 6 else "",
                    "carga_util": cells[7] if len(cells) > 7 else "",
                    "peso_seco": cells[8] if len(cells) > 8 else "",
                }
                break

        return MTCAuthRecord(
            codigo=codigo,
            ruc=ruc,
            razon_social=razon_social,
            modalidad=modalidad,
            estado=estado,
            vigente_hasta=vigencia,
            is_valid=is_valid,
            validity_reason=validity_reason,
            placa=vehicle.get("placa", norm_plate),
            constancia_tuce=vehicle.get("constancia_tuce", ""),
            categoria=vehicle.get("categoria", ""),
            serie_chasis=vehicle.get("serie_chasis", ""),
            anio_fabricacion=vehicle.get("anio_fabricacion", ""),
            ejes=vehicle.get("ejes", ""),
            carga_util=vehicle.get("carga_util", ""),
            peso_seco=vehicle.get("peso_seco", ""),
        )

    def _query_plate_http_once(
        self,
        session: requests.Session,
        norm_plate: str,
    ) -> MTCQueryResult:
        now_iso = datetime.now(timezone.utc).isoformat()

        # MTC's ValidaForm strictly requires 6 alphanumeric characters for Placa (opc=4)
        if len(norm_plate) != 6:
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="格式不符(非6位车牌)",
                is_valid=False,
                queried_at=now_iso,
                source="实时查询",
            )

        resp1 = session.post(
            MTC_DISPLAY_URL,
            data={
                "hdopcion": "4",
                "hdvalore": norm_plate,
                "rbOpciones": "4",
                "txtValor": norm_plate,
            },
            headers={"Referer": MTC_QUERY_URL},
            timeout=self.timeout_sec,
        )
        resp1.raise_for_status()

        doc1 = lxml_html.fromstring(resp1.text)
        msg_nodes = doc1.xpath("//*[@id='lblMensaje']")
        if msg_nodes and clean_html_text(msg_nodes[0].text_content()):
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="No encontrado",
                is_valid=False,
                queried_at=now_iso,
                source="实时查询",
            )

        onclicks = doc1.xpath("//*[@id='lblHtml']//table//a/@onclick")
        pairs: list[tuple[str, str]] = []
        for oc in onclicks:
            m = re.search(r"toDetalle\('([^']+)','([^']+)'\)", str(oc))
            if m:
                pairs.append((m.group(1), m.group(2)))

        if not pairs:
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="No encontrado",
                is_valid=False,
                queried_at=now_iso,
                source="实时查询",
            )

        auth_records: list[MTCAuthRecord] = []
        for idx, (codigo, ruc) in enumerate(pairs):
            if idx > 0:
                time.sleep(0.3)
            resp2 = session.post(
                MTC_DETAIL_URL,
                data={"hdpartida": codigo, "hdruc": ruc},
                headers={"Referer": MTC_DISPLAY_URL},
                timeout=self.timeout_sec,
            )
            resp2.raise_for_status()
            auth_records.append(self._parse_detail_html(resp2.text, norm_plate))

        primary = _pick_primary_auth(auth_records)
        if primary is None:
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="No encontrado",
                is_valid=False,
                queried_at=now_iso,
                source="实时查询",
            )

        return MTCQueryResult(
            plate=norm_plate,
            found=True,
            owner_ruc=primary.ruc,
            owner_name=primary.razon_social,
            status=primary.estado,
            vigente_hasta=primary.vigente_hasta,
            is_valid=any(r.is_valid for r in auth_records),
            constancia_tuce=primary.constancia_tuce,
            codigo_mtc=primary.codigo,
            modalidad=primary.modalidad,
            all_records=auth_records,
            queried_at=now_iso,
            source="实时查询",
        )

    def _query_plate_http_with_retry(
        self,
        session: requests.Session,
        plate: str,
    ) -> MTCQueryResult:
        norm_plate = normalize_plate(plate)
        if not norm_plate:
            return MTCQueryResult(
                plate="",
                found=False,
                status="车牌为空",
                is_valid=False,
                queried_at=datetime.now(timezone.utc).isoformat(),
                source="查询失败",
                error_msg="车牌号为空",
            )

        last_error = ""
        for attempt in range(1, self.max_retries + 1):
            try:
                return self._query_plate_http_once(session, norm_plate)
            except Exception as exc:
                last_error = str(exc)
                if attempt < self.max_retries:
                    time.sleep(2.0 * attempt)

        return MTCQueryResult(
            plate=norm_plate,
            found=False,
            status="查询超时/失败",
            is_valid=False,
            queried_at=datetime.now(timezone.utc).isoformat(),
            source="查询失败",
            error_msg=f"重试 {self.max_retries} 次后失败: {last_error}",
        )

    # ------------------------------------------------------------------
    # Optional Playwright backend (lazy-imported only when explicitly selected)
    # ------------------------------------------------------------------
    def _batch_query_playwright(
        self,
        to_fetch: list[str],
        results: dict[str, MTCQueryResult],
        cache_db: MTCCacheDB,
        total: int,
        processed: int,
        stats: dict[str, int],
        progress_callback: ProgressCallback | None,
    ) -> None:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=self.headless)
            except Exception:
                # Fallback to pre-installed Microsoft Edge on Windows if bundled Chromium absent
                browser = p.chromium.launch(channel="msedge", headless=self.headless)

            context = browser.new_context(locale="es-PE", user_agent=BROWSER_USER_AGENT)
            page = context.new_page()
            page.set_default_timeout(self.timeout_ms)

            try:
                for idx, plate in enumerate(to_fetch):
                    if progress_callback:
                        progress_callback(
                            processed,
                            total,
                            plate,
                            f"正在实时查询 MTC [Playwright] ({idx + 1}/{len(to_fetch)})：{plate}",
                            dict(stats),
                        )

                    res = self._query_plate_pw_with_retry(page, plate)
                    results[plate] = res
                    processed += 1

                    if res.error_msg:
                        stats["live_failed"] += 1
                    else:
                        stats["live_ok"] += 1
                        cache_db.upsert_plate(res)

                    if progress_callback:
                        label = (
                            f"{plate} -> {res.owner_ruc or res.status}"
                            if not res.error_msg
                            else f"{plate} -> 查询失败"
                        )
                        progress_callback(processed, total, plate, label, dict(stats))

                    if idx < len(to_fetch) - 1 and self.delay_sec > 0:
                        time.sleep(self.delay_sec)
            finally:
                context.close()
                browser.close()

    def _query_plate_pw_with_retry(self, page, plate: str) -> MTCQueryResult:
        norm_plate = normalize_plate(plate)
        last_error = ""
        for attempt in range(1, self.max_retries + 1):
            try:
                return self._query_plate_pw_once(page, norm_plate)
            except Exception as exc:
                last_error = str(exc)
                if attempt < self.max_retries:
                    time.sleep(2.0 * attempt)
        return MTCQueryResult(
            plate=norm_plate,
            found=False,
            status="查询超时/失败",
            is_valid=False,
            queried_at=datetime.now(timezone.utc).isoformat(),
            source="查询失败",
            error_msg=f"重试 {self.max_retries} 次后失败: {last_error}",
        )

    def _query_plate_pw_once(self, page, norm_plate: str) -> MTCQueryResult:
        now_iso = datetime.now(timezone.utc).isoformat()
        dialog_messages: list[str] = []

        def _handle_dialog(dialog) -> None:
            dialog_messages.append(dialog.message)
            try:
                dialog.dismiss()
            except Exception:
                pass

        def _submit() -> str:
            dialog_messages.clear()
            page.on("dialog", _handle_dialog)
            try:
                page.goto(MTC_QUERY_URL, wait_until="domcontentloaded", timeout=self.timeout_ms)
                page.locator("#rbOpciones_2").wait_for(state="visible", timeout=self.timeout_ms)
                page.locator("#rbOpciones_2").click()
                page.locator("#txtValor").fill(norm_plate)
                page.locator("#btnBuscar").click()
                deadline = time.monotonic() + self.timeout_sec
                while time.monotonic() < deadline:
                    if dialog_messages:
                        return f"dialog:{dialog_messages[0]}"
                    if page.locator("#lblHtml table").count() > 0:
                        return "results"
                    if page.locator("#lblMensaje").count() > 0:
                        if clean_html_text(page.locator("#lblMensaje").first.inner_text()):
                            return "not_found"
                    page.wait_for_timeout(150)
                raise TimeoutError(f"查询车牌 {norm_plate} 等待 MTC 超时")
            finally:
                try:
                    page.remove_listener("dialog", _handle_dialog)
                except Exception:
                    pass

        outcome = _submit()
        if outcome.startswith("dialog:"):
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="格式被MTC拒绝",
                is_valid=False,
                queried_at=now_iso,
                source="查询失败",
                error_msg=f"MTC 前端提示: {outcome.split(':', 1)[1]}",
            )
        if outcome == "not_found":
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="No encontrado",
                is_valid=False,
                queried_at=now_iso,
                source="实时查询",
            )

        links = page.locator("#lblHtml table tr:not(:first-child) a")
        total_rows = links.count()
        auth_records: list[MTCAuthRecord] = []
        for idx in range(total_rows):
            if idx > 0:
                time.sleep(0.5)
                if _submit() != "results":
                    break
                links = page.locator("#lblHtml table tr:not(:first-child) a")
                if idx >= links.count():
                    break
            with page.expect_navigation(wait_until="domcontentloaded", timeout=self.timeout_ms):
                links.nth(idx).click()
            page.locator("#lblRuc").wait_for(state="visible", timeout=self.timeout_ms)
            auth_records.append(self._parse_detail_html(page.content(), norm_plate))

        primary = _pick_primary_auth(auth_records)
        if primary is None:
            return MTCQueryResult(
                plate=norm_plate,
                found=False,
                status="No encontrado",
                is_valid=False,
                queried_at=now_iso,
                source="实时查询",
            )

        return MTCQueryResult(
            plate=norm_plate,
            found=True,
            owner_ruc=primary.ruc,
            owner_name=primary.razon_social,
            status=primary.estado,
            vigente_hasta=primary.vigente_hasta,
            is_valid=any(r.is_valid for r in auth_records),
            constancia_tuce=primary.constancia_tuce,
            codigo_mtc=primary.codigo,
            modalidad=primary.modalidad,
            all_records=auth_records,
            queried_at=now_iso,
            source="实时查询",
        )

    # ------------------------------------------------------------------
    # Unified batch entry point
    # ------------------------------------------------------------------
    def batch_query_plates(
        self,
        plates: list[str],
        cache_db: MTCCacheDB,
        ttl_days: int = DEFAULT_CACHE_TTL_DAYS,
        force_refresh: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> dict[str, MTCQueryResult]:
        """Deduplicate plates, serve fresh cache hits, and sequentially query remaining via MTC."""
        unique_plates = sorted({normalize_plate(p) for p in plates if normalize_plate(p)})
        total = len(unique_plates)
        results: dict[str, MTCQueryResult] = {}

        if total == 0:
            return results

        cache_hits = cache_db.get_plates_bulk(
            unique_plates, ttl_days=ttl_days, force_refresh=force_refresh
        )
        results.update(cache_hits)
        to_fetch = [p for p in unique_plates if p not in results]

        stats = {
            "total": total,
            "cache_hits": len(cache_hits),
            "live_ok": 0,
            "live_failed": 0,
        }

        processed = len(cache_hits)
        if progress_callback and cache_hits:
            progress_callback(
                processed,
                total,
                "",
                f"已从本地 SQLite 缓存命中 {len(cache_hits)} 个车牌，待实时查询 {len(to_fetch)} 个车牌...",
                dict(stats),
            )

        if not to_fetch:
            return results

        if self.backend == "playwright":
            self._batch_query_playwright(
                to_fetch=to_fetch,
                results=results,
                cache_db=cache_db,
                total=total,
                processed=processed,
                stats=stats,
                progress_callback=progress_callback,
            )
            return results

        # Default lightweight HTTP session
        with requests.Session() as session:
            session.headers.update({"User-Agent": BROWSER_USER_AGENT})
            for idx, plate in enumerate(to_fetch):
                if progress_callback:
                    progress_callback(
                        processed,
                        total,
                        plate,
                        f"正在实时查询 MTC ({idx + 1}/{len(to_fetch)})：{plate}",
                        dict(stats),
                    )

                res = self._query_plate_http_with_retry(session, plate)
                results[plate] = res
                processed += 1

                if res.error_msg:
                    stats["live_failed"] += 1
                else:
                    stats["live_ok"] += 1
                    cache_db.upsert_plate(res)

                if progress_callback:
                    label = (
                        f"{plate} -> {res.owner_ruc or res.status}"
                        if not res.error_msg
                        else f"{plate} -> 查询失败"
                    )
                    progress_callback(processed, total, plate, label, dict(stats))

                if idx < len(to_fetch) - 1 and self.delay_sec > 0:
                    time.sleep(self.delay_sec)

        return results
