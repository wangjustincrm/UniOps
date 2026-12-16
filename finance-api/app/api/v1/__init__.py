from fastapi import APIRouter
from app.api.v1.budget import router as budget_router
from app.api.v1.ap import router as ap_router
from app.api.v1.ap_invoices import router as ap_invoices_router
from app.api.v1.ar import router as ar_router
from app.api.v1.payments import router as payments_router
from app.api.v1.posting import router as posting_router
from app.api.v1.periods import router as periods_router
from app.api.v1.coa import router as coa_router
from app.api.v1.bank import router as bank_router
from app.api.v1.fx import router as fx_router
from app.api.v1.bank_recon import router as bank_recon_router
from app.api.v1.taxreturn import router as taxreturn_router
from app.api.v1.gl import router as gl_router
from app.api.v1.journal_voucher import router as journal_voucher_router
from app.api.v1.account_balance import router as account_balance_router
from app.api.v1.jv_validation import router as jv_validation_router
from app.api.v1.admin import router as admin_router
from app.api.v1.health import router as health_router
from app.api.v1.nc_sync import router as nc_sync_router
from app.api.v1.nc_ap_sync import router as nc_ap_sync_router
from app.api.v1.ap_reconciliation import router as ap_recon_router
from app.api.v1.ap_cash_flow import router as ap_cash_flow_router
from app.api.v1.ap_ledger_health import router as ap_ledger_health_router
from app.api.v1.ap_duplicate_invoices import router as ap_duplicate_invoices_router
from app.api.v1.nc_coa_sync import router as nc_coa_sync_router
from app.api.v1.qbo import router as qbo_router
from app.api.v1.vendor_credit_import import router as qbo_credit_import_router
from app.api.v1.vendor_credits import router as vendor_credits_router
from app.api.v1.cost_analysis import router as cost_analysis_router
from app.api.v1.assistant_data import router as assistant_data_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(budget_router)
api_router.include_router(ap_router)
api_router.include_router(ap_invoices_router)
api_router.include_router(ar_router)
api_router.include_router(payments_router)
api_router.include_router(posting_router)
api_router.include_router(periods_router)
api_router.include_router(coa_router)
api_router.include_router(bank_router)
api_router.include_router(fx_router)
api_router.include_router(bank_recon_router)
api_router.include_router(taxreturn_router)
api_router.include_router(gl_router)
api_router.include_router(journal_voucher_router)
api_router.include_router(account_balance_router)
api_router.include_router(jv_validation_router)
api_router.include_router(admin_router)
api_router.include_router(nc_sync_router)
api_router.include_router(nc_ap_sync_router)
api_router.include_router(ap_recon_router)
api_router.include_router(ap_ledger_health_router)
api_router.include_router(ap_duplicate_invoices_router)
api_router.include_router(ap_cash_flow_router)
api_router.include_router(nc_coa_sync_router)
api_router.include_router(qbo_router)
api_router.include_router(vendor_credits_router)
api_router.include_router(qbo_credit_import_router)
api_router.include_router(cost_analysis_router)
api_router.include_router(assistant_data_router)
