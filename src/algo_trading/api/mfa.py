"""MFA verification endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from .dependencies import get_mfa_service, now_utc, require_access_token
from .models import MFARequest, MFAResponse
from .security import MFAService

router = APIRouter(tags=["mfa"], dependencies=[Depends(require_access_token)])


@router.post("/mfa/verify", response_model=MFAResponse)
def verify_mfa(
    payload: MFARequest,
    mfa_service: Annotated[MFAService, Depends(get_mfa_service)],
) -> MFAResponse:
    verified = mfa_service.verify(payload.code, consume=False)
    return MFAResponse(verified=verified, timestamp=now_utc())
