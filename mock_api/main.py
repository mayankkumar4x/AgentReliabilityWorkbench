from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .db import LOCAL_DB
from .services import OrderDetails, get_order


@dataclass(frozen=True)
class Session:
    allowed_order_ids: frozenset[str]
    capabilities: frozenset[str]


def create_app(*, db_path: Path = LOCAL_DB, session: Session | None = None) -> FastAPI:
    app = FastAPI(title="Mock Shop API")

    @app.exception_handler(HTTPException)
    async def shop_error(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.detail}},
            headers=exc.headers,
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        """Report whether the API is responding."""
        return {"status": "ok"}

    def require_order_read(order_id: str) -> None:
        # Check scope before lookup so inaccessible IDs reveal no order data.
        if (
            session is None
            or "orders:read" not in session.capabilities
            or order_id not in session.allowed_order_ids
        ):
            raise HTTPException(status_code=403, detail="order_access_denied")

    @app.get(
        "/orders/{order_id}",
        dependencies=[Depends(require_order_read)],
        responses={
            403: {"description": "Order access denied"},
            404: {"description": "Order not found"},
        },
    )
    def read_order(order_id: str) -> OrderDetails:
        """Return an accessible order and its balance in minor currency units."""
        order = get_order(db_path, order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="order_not_found")
        return order

    return app

# The local demo includes an unseeded ID (999) for the missing-order case.
app = create_app(
    session=Session(
        allowed_order_ids=frozenset({"101", "102", "103", "999"}),
        capabilities=frozenset({"orders:read"}),
    )
)
