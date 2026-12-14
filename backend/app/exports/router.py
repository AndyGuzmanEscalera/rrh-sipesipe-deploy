import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from app.exports.service import (
    BulkExportInput, enqueue_export, get_export_job, list_export_jobs, preview_export, zip_file_for_job,
)
from app.core.security import make_client, require_permission
from app.db.session import get_db

router = APIRouter(tags=['exports'])


@router.post('/rrhh/attendance/exports/preview')
def preview_bulk_export(payload: BulkExportInput, db=Depends(get_db),
                          client=Depends(make_client),
                          actor=Depends(require_permission('rrhh.read'))):
    return preview_export(db, client, payload)


@router.post('/rrhh/attendance/exports', status_code=202)
def create_bulk_export(payload: BulkExportInput, db=Depends(get_db),
                       client=Depends(make_client),
                       actor=Depends(require_permission('rrhh.manage'))):
    return enqueue_export(db, client, payload, actor.id)


@router.get('/rrhh/attendance/exports')
def bulk_export_history(db=Depends(get_db),
                        actor=Depends(require_permission('rrhh.read')),
                        limit: int = Query(25, ge=1, le=100),
                        offset: int = Query(0, ge=0)):
    return {'items': list_export_jobs(db, actor.id, limit=limit, offset=offset)}


@router.get('/rrhh/attendance/exports/{job_id}')
def bulk_export_status(job_id: uuid.UUID, db=Depends(get_db),
                       actor=Depends(require_permission('rrhh.read'))):
    return get_export_job(db, job_id, actor_id=actor.id)


@router.get('/rrhh/attendance/exports/{job_id}/download')
def download_bulk_export(job_id: uuid.UUID, db=Depends(get_db),
                         actor=Depends(require_permission('rrhh.read'))):
    path = zip_file_for_job(db, job_id, actor.id)
    job = get_export_job(db, job_id, actor_id=actor.id)
    media_type = 'application/pdf' if job['output_format'] == 'pdf' else 'application/zip'
    return FileResponse(path, media_type=media_type, filename=job['filename'])
