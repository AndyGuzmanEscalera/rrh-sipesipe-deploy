import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI,Depends
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from app.core.config import get_settings
from app.core.cors import configure_cors
from app.core.error_middleware import SafeErrorMiddleware
from app.core.logging import configure_logging
from app.core.security import get_actor
from app.external.correspondencia.errors import CorrespondenciaError
from app.biometric.api_client.errors import BiometricApiError
from app.biometric.router import router as biometric
from app.attendance.router import router as attendance
from app.shifts.router import router as shifts
from app.shift_roles.router import router as shift_roles
from app.reports.router import router as reports
from app.attendance.exit_slips_router import router as exit_slips
from app.attendance.mark_justifications_router import router as mark_justifications
from app.exports.router import router as exports
from app.dashboard.router import router as dashboard
from app.external.correspondencia.router import router as masters
from app.external.correspondencia.session_router import router as session_router
from app.db.session import get_db

configure_logging()
logger=logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        from app.biometric.photo_sync import recover_orphan_photo_jobs
        from app.exports.worker import recover_interrupted_jobs

        recover_orphan_photo_jobs()
        recover_interrupted_jobs()
    except Exception:
        logger.warning('Startup recovery skipped; database unavailable.', exc_info=True)
    yield


app=FastAPI(title='RRHH Sipe Sipe API',version='0.1.0',lifespan=lifespan)
app.add_middleware(SafeErrorMiddleware)
configure_cors(app,get_settings())
for router in (biometric,attendance,shifts,shift_roles,reports,exit_slips,mark_justifications,exports,dashboard,masters):
    app.include_router(router,dependencies=[Depends(get_actor)])
app.include_router(session_router)


@app.get('/rrhh/capabilities')
def capabilities_endpoint(actor=Depends(get_actor)):
    from app.core.permissions import capabilities
    return capabilities(actor)


from fastapi.exceptions import RequestValidationError
@app.exception_handler(RequestValidationError)
async def invalid_request(request,exc):
    # Never echo a login password in validation diagnostics.
    return JSONResponse({'detail':{'code':'invalid_request','message':'Revise los campos de la solicitud.'}},status_code=422)


@app.get('/health')
def health():
    return {'status':'ok','service':'rrhh-sipe-sipe-api'}


@app.get('/health/export-worker')
def health_export_worker(db=Depends(get_db)):
    from sqlalchemy import func, select
    from app.attendance.models import BulkExportJob

    pending = db.scalar(select(func.count()).select_from(BulkExportJob).where(
        BulkExportJob.status == 'pending')) or 0
    processing = db.scalar(select(func.count()).select_from(BulkExportJob).where(
        BulkExportJob.status == 'processing')) or 0
    return {'status': 'ok', 'pending': pending, 'processing': processing}


@app.exception_handler(CorrespondenciaError)
async def external_error(request,exc):
    logger.warning('Correspondencia request failed code=%s path=%s',exc.code,request.url.path)
    return JSONResponse({'detail':{'code':exc.code,'message':'No se pudo cargar la información de funcionarios. Intente nuevamente.'}},status_code=exc.status)


@app.exception_handler(BiometricApiError)
async def biometric_error(request,exc):
    logger.warning('Biometric API request failed code=%s path=%s',exc.code,request.url.path)
    return JSONResponse({'detail':{'code':exc.code,'message':exc.message}},status_code=503)


@app.exception_handler(IntegrityError)
async def conflict(request,exc):
    return JSONResponse({'detail':{'code':'data_conflict','message':'Restricción de integridad o concurrencia.'}},status_code=409)
