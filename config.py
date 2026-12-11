"""Global configuration and constants for the Peru GRE-T Compliance Checker."""

import sys
from pathlib import Path


def _get_base_dirs() -> tuple[Path, Path]:
    """Return (resource_dir, writable_dir) safely for both source runs and PyInstaller .exe."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        bundle_dir = Path(getattr(sys, "_MEIPASS", exe_dir))
        return bundle_dir, exe_dir
    src_dir = Path(__file__).resolve().parent
    return src_dir, src_dir


RESOURCE_DIR, WRITABLE_DIR = _get_base_dirs()
BASE_DIR = WRITABLE_DIR
DATA_DIR = WRITABLE_DIR / "data"

# Prefer user-placed samples/ beside the .exe, fallback to bundled samples/
_user_samples = WRITABLE_DIR / "samples"
SAMPLES_DIR = _user_samples if _user_samples.exists() else (RESOURCE_DIR / "samples")
DB_PATH = DATA_DIR / "mtc_cache.db"

# MTC Cargo Transport Registry Query Pages
MTC_BASE_URL = "https://www.mtc.gob.pe/tramitesenlinea/tweb_tLinea/tw_consultadgtt/"
MTC_QUERY_URL = MTC_BASE_URL + "Frm_rep_intra_mercancia.aspx"
MTC_DISPLAY_URL = MTC_BASE_URL + "Frm_rep_intra_mercancia_display.aspx"
MTC_DETAIL_URL = MTC_BASE_URL + "Frm_rep_intra_mercancia_datos.aspx"

# Scraping & Caching Defaults
DEFAULT_CACHE_TTL_DAYS = 15
DEFAULT_REQUEST_DELAY_SEC = 1.5
DEFAULT_TIMEOUT_MS = 30_000
DEFAULT_MAX_RETRIES = 3

# Compliance Conclusions
CONCLUSION_OWN_OK = "✅ 自有正常"
CONCLUSION_SUBCONTRACT_OK = "✅ 合规转包"
CONCLUSION_MISSING_SUBCONTRACTOR = "⚠️ 漏填转包方"
CONCLUSION_WRONG_SUBCONTRACTOR = "⚠️ 转包方不符"
CONCLUSION_HIGH_RISK_MISMATCH = "❌ 高风险不符"
CONCLUSION_MTC_INVALID = "❌ MTC无记录/失效"

ALL_CONCLUSIONS = [
    CONCLUSION_OWN_OK,
    CONCLUSION_SUBCONTRACT_OK,
    CONCLUSION_MISSING_SUBCONTRACTOR,
    CONCLUSION_WRONG_SUBCONTRACTOR,
    CONCLUSION_HIGH_RISK_MISMATCH,
    CONCLUSION_MTC_INVALID,
]

# Risk Levels
RISK_OK = "正常"
RISK_WARN = "警告"
RISK_HIGH = "高风险异常"

CONCLUSION_TO_RISK = {
    CONCLUSION_OWN_OK: RISK_OK,
    CONCLUSION_SUBCONTRACT_OK: RISK_OK,
    CONCLUSION_MISSING_SUBCONTRACTOR: RISK_WARN,
    CONCLUSION_WRONG_SUBCONTRACTOR: RISK_WARN,
    CONCLUSION_HIGH_RISK_MISMATCH: RISK_HIGH,
    CONCLUSION_MTC_INVALID: RISK_HIGH,
}
