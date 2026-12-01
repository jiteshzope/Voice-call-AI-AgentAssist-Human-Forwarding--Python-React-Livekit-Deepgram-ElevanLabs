from __future__ import annotations

import uuid

from fastapi import APIRouter, File, Request, Response, UploadFile, status

from app.api.business import CurrentBusiness
from app.api.receptionist import AssignedBusiness
from app.deps import BusinessUser, RedisDep, SessionDep, SettingsDep
from app.services import documents as document_service
from app.services.documents import DocumentOut, FileTooLarge
from app.services.storage import S3Storage
from app.telemetry import metrics as tm

business_router = APIRouter(prefix="/api/business/documents", tags=["documents"])
receptionist_router = APIRouter(prefix="/api/receptionist/businesses/{business_id}/documents", tags=["documents"])

READ_CHUNK = 1024 * 1024


def get_storage(request: Request) -> S3Storage:
    storage = getattr(request.app.state, "storage", None)
    if storage is None:
        storage = request.app.state.storage = S3Storage(request.app.state.settings)
    return storage


async def _read_limited(file: UploadFile, limit_bytes: int, limit_mb: int) -> bytes:
    """Read at most limit+1 bytes so an oversized upload is rejected without holding it all in memory."""
    buffer = bytearray()
    while chunk := await file.read(READ_CHUNK):
        buffer.extend(chunk)
        if len(buffer) > limit_bytes:
            raise FileTooLarge(limit_mb)
    return bytes(buffer)


@business_router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request,
    business: CurrentBusiness,
    user: BusinessUser,
    session: SessionDep,
    settings: SettingsDep,
    file: UploadFile = File(...),
) -> DocumentOut:
    limit = settings.max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    try:
        if declared and declared.isdigit() and int(declared) > limit + 64 * 1024:
            raise FileTooLarge(settings.max_upload_mb)
        data = await _read_limited(file, limit, settings.max_upload_mb)
    except FileTooLarge:
        tm.document_uploads.add(1, {"outcome": "rejected_size"})
        raise
    return await document_service.upload_document(
        session,
        get_storage(request),
        business_id=business.id,
        uploaded_by=user.id,
        filename=file.filename or "document",
        data=data,
    )


@business_router.get("", response_model=list[DocumentOut])
async def list_documents(business: CurrentBusiness, session: SessionDep) -> list[DocumentOut]:
    return await document_service.list_documents(session, business.id)


@business_router.get("/{document_id}/download")
async def download(document_id: uuid.UUID, request: Request, business: CurrentBusiness, session: SessionDep) -> dict:
    return await document_service.download_url(session, get_storage(request), business.id, document_id)


@business_router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID, business: CurrentBusiness, session: SessionDep, redis: RedisDep
) -> Response:
    """Removes the document, its versions and chunks at once; the stored files are purged by the dispatcher."""
    await document_service.delete_document(session, redis, business_id=business.id, document_id=document_id)
    return Response(status_code=204)


@receptionist_router.get("", response_model=list[DocumentOut])
async def receptionist_list(business: AssignedBusiness, session: SessionDep) -> list[DocumentOut]:
    return await document_service.list_documents(session, business.id)


@receptionist_router.get("/{document_id}/download")
async def receptionist_download(
    document_id: uuid.UUID, request: Request, business: AssignedBusiness, session: SessionDep
) -> dict:
    return await document_service.download_url(session, get_storage(request), business.id, document_id)
