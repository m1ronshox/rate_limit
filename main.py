from fastapi import FastAPI, Request, status
from fastapi.openapi.docs import get_swagger_ui_html
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.extension import _rate_limit_exceeded_handler

app = FastAPI(docs_url=None)

# Mijoz IP manzili bo‘yicha hisoblagich
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)

@app.exception_handler(RateLimitExceeded)
def rate_limit_exceeded(request: Request, exc: RateLimitExceeded):
    response = _rate_limit_exceeded_handler(request, exc)
    response.status_code = status.HTTP_409_CONFLICT
    return response


rate_limit_response = {409: {"description": "Rate limit exceeded"}}


@app.get("/docs", include_in_schema=False)
@limiter.limit("1/minute")
async def swagger_docs(request: Request):
    root_path = request.scope.get("root_path", "").rstrip("/")
    return get_swagger_ui_html(
        openapi_url=f"{root_path}{app.openapi_url}",
        title=f"{app.title} - Swagger UI",
    )


@app.get("/", responses=rate_limit_response)
@limiter.limit("1/minute")
async def home(request: Request):
    return {"message": "API ishlayapti"}

@app.get("/products", responses=rate_limit_response)
@limiter.limit("4/minute")
async def products(request: Request):
    return {"products": ["Laptop", "Phone", "Tablet"]}
