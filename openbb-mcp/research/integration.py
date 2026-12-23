from fastapi import Request
from fastapi.responses import JSONResponse
from openbb_core.api.rest_api import app
from openbb_core.provider.utils.errors import EmptyDataError
from uk_research import router

app.include_router(router, prefix="/research")


@app.exception_handler(EmptyDataError)
async def empty_data(_: Request, error: EmptyDataError) -> JSONResponse:
    # HTTP 204 discards the provider error and becomes a successful empty MCP result.
    return JSONResponse(status_code=404, content={"detail": str(error) or "The provider returned no data."})
