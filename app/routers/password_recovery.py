"""Public recovery endpoints, with bounded bodies and redacted validation."""
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,EmailStr,Field,SecretStr

from app.core.config import get_cached_settings
from app.core.auth_attempts import PostgresAuthAttemptStore
from app.core.turnstile import TurnstileVerifier,TurnstileVerificationError
from app.database import AsyncSessionLocal,get_async_session
from app.services.security_audit import get_security_audit
from app.services.password_recovery import RecoveryLimiter,enqueue_request,confirm_reset,reset_identity,unavailable


class RecoveryRoute(APIRoute):
    validation_code = "password_reset_validation"

    def get_route_handler(self):
        handler=super().get_route_handler()
        async def safe(request):
            try:
                if request.method=='POST':
                    body=bytearray()
                    async for chunk in request.stream():
                        if len(body)+len(chunk)>16384:
                            raise HTTPException(413,detail={'code':self.validation_code,'message':'Request is too large.'})
                        body.extend(chunk)
                    request._body=bytes(body)
                response=await handler(request)
            except RequestValidationError:
                response=JSONResponse(status_code=422,content={'detail':{'code':self.validation_code,'message':'Check the supplied fields.'}})
            except HTTPException as exc:
                response=JSONResponse(status_code=exc.status_code,content={'detail':exc.detail},headers=exc.headers)
            response.headers['Cache-Control']='no-store'
            response.headers['Referrer-Policy']='no-referrer'
            return response
        return safe


router=APIRouter(route_class=RecoveryRoute)


class RecoveryRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    email: EmailStr=Field(max_length=254)
    captcha_token: SecretStr=Field(min_length=1,max_length=2048,exclude=True,repr=False)
    language: Literal['en','it','fr','de']='en'


class RecoveryProof(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    token: SecretStr=Field(max_length=2048,exclude=True,repr=False)


class RecoveryConfirm(RecoveryProof):
    new_password: SecretStr=Field(min_length=1,max_length=1024,exclude=True,repr=False)
    confirm_password: SecretStr=Field(min_length=1,max_length=1024,exclude=True,repr=False)
    language: Literal['en','it','fr','de']='en'


def get_recovery_settings():
    from app.core.password_recovery_config import validate_recovery_api
    root=get_cached_settings()
    config=root.password_recovery
    if not config.enabled:raise unavailable()
    try:validate_recovery_api(root)
    except RuntimeError:raise unavailable() from None
    return config


def get_recovery_limiter(settings=Depends(get_recovery_settings)):
    config=get_cached_settings()
    return RecoveryLimiter(PostgresAuthAttemptStore(AsyncSessionLocal,config.secret_key),settings)


def get_recovery_captcha():
    return TurnstileVerifier(get_cached_settings().turnstile)


@router.get('/config')
async def recovery_availability():
    return {'enabled':get_cached_settings().password_recovery.enabled}


@router.post('/request',status_code=202)
async def request_recovery(data: RecoveryRequest,request:Request,settings=Depends(get_recovery_settings),
    limits=Depends(get_recovery_limiter),captcha=Depends(get_recovery_captcha),db=Depends(get_async_session),audit=Depends(get_security_audit)):
    email=str(data.email).strip().casefold()
    try:
        await limits.enforce('request',request,subject=email)
        try:await captcha.verify(data.captcha_token.get_secret_value(),action='password_reset_request')
        except TurnstileVerificationError as exc:
            raise HTTPException(503 if exc.code=='captcha_unavailable' else 403,detail={'code':exc.code,'message':'Security verification is required or temporarily unavailable.'}) from None
    except HTTPException as exc:
        await audit.rejected(request,exc,endpoint='password_reset_request',subject=email)
        raise
    await enqueue_request(db,str(data.email).strip(),data.language,settings)
    await audit.recovery(request,accepted=True,subject=email)
    return {'status':'accepted','message':'If the address is registered, you will receive an email with instructions.'}


@router.post('/context')
async def recovery_context(data:RecoveryProof,request:Request,settings=Depends(get_recovery_settings),
    limits=Depends(get_recovery_limiter),db=Depends(get_async_session),audit=Depends(get_security_audit)):
    from app.services.recovery_crypto import token_digest
    token=data.token.get_secret_value()
    subject=token_digest(token).hex() if token.isascii() else 'malformed'
    try:
        # Context and confirmation share the bounded proof/IP budget.
        await limits.enforce('confirm',request,subject=subject)
        return await reset_identity(db,token,settings)
    except HTTPException as exc:
        await audit.rejected(request,exc,endpoint='password_reset_confirm',subject=subject)
        if exc.status_code==400:await audit.recovery(request,accepted=False)
        raise


@router.post('/confirm')
async def confirm_recovery(data:RecoveryConfirm,request:Request,settings=Depends(get_recovery_settings),
    limits=Depends(get_recovery_limiter),db=Depends(get_async_session),audit=Depends(get_security_audit)):
    from app.services.recovery_crypto import token_digest
    token=data.token.get_secret_value()
    # No raw token becomes a counter identity, exception, audit subject or URL.
    subject=token_digest(token).hex() if token.isascii() else 'malformed'
    try:
        await limits.enforce('confirm',request,subject=subject)
        await confirm_reset(db,token,data.new_password.get_secret_value(),data.confirm_password.get_secret_value(),
                            data.language,settings,request,audit)
    except HTTPException as exc:
        await audit.rejected(request,exc,endpoint='password_reset_confirm')
        if exc.status_code==400:await audit.recovery(request,accepted=False)
        raise
    return {'status':'completed','message':'Password reset completed. Sign in with your new password.'}
