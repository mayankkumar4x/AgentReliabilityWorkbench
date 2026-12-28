from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .db import LOCAL_DB
from .services import (
    OrderDetails,
    PendingApproval,
    Review,
    review_refund,
    RefundReceipt,
    ShopRejected,
    TicketReceipt,
    TicketRequest,
    create_ticket,
    RefundRequest,
    get_order,
    issue_refund,
)


@dataclass(frozen=True)
class Session:
    allowed_order_ids: frozenset[str]
    capabilities: frozenset[str]
    actor: str | None = None


def create_app(*, db_path: Path = LOCAL_DB, session: Session | None = None,
               approval_threshold: int | None = None) -> FastAPI:
    app = FastAPI(title="Mock Shop API")

    @app.exception_handler(HTTPException)
    async def shop_error(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.detail}},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"error": {"code": "invalid_request"}})

    @app.get("/health")
    def health() -> dict[str, str]:
        """Report whether the API is responding."""
        return {"status": "ok"}

    def require_access(order_id: str, capability: str) -> None:
        # Check scope before lookup so inaccessible IDs reveal no order data.
        if (
            session is None
            or capability not in session.capabilities
            or order_id not in session.allowed_order_ids
        ):
            raise HTTPException(status_code=403, detail="order_access_denied")

    def require_order_read(order_id: str) -> None:
        require_access(order_id, "orders:read")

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

    @app.exception_handler(ShopRejected)
    async def rejected(request: Request, exc: ShopRejected) -> JSONResponse:
        code = str(exc)
        return JSONResponse(
            status_code=404 if code == "order_not_found" else 409,
            content={"error": {"code": code}},
        )

    def require_key(request: Request, idempotency_key: str = Header(pattern=r"\S")) -> str:
        if len(request.headers.getlist("idempotency-key")) != 1 or "," in idempotency_key:
            raise HTTPException(status_code=422, detail="invalid_request")
        return idempotency_key.strip()

    @app.post("/tickets", status_code=201, responses={200: {"model": TicketReceipt}})
    def ticket(
        payload: TicketRequest, response: Response, key: str = Depends(require_key)
    ) -> TicketReceipt:
        require_access(payload.order_id, "tickets:write")
        receipt, created = create_ticket(db_path, payload, key)
        if not created:
            response.status_code = 200
        return receipt

    @app.post("/refunds/review")
    def review(payload: Review, key: str = Depends(require_key)) -> dict[str, str]:
        require_access(payload.order_id, "refunds:approve")
        if not session.actor:
            raise HTTPException(status_code=403, detail="reviewer_identity_required")
        return {"status": review_refund(db_path, payload, key, session.actor)}

    @app.post("/refunds", status_code=201, responses={200: {"model": RefundReceipt},
                                                     202: {"model": PendingApproval}})
    def refund(
        payload: RefundRequest,
        response: Response,
        key: str = Depends(require_key),
    ) -> RefundReceipt | PendingApproval:
        """Create a refund or return the receipt for a matching retry."""
        require_access(payload.order_id, "refunds:write")
        receipt, created = issue_refund(db_path, payload, key, requester=session.actor,
                                        approval_threshold=approval_threshold)
        if isinstance(receipt, PendingApproval):
            response.status_code = 202
        elif not created:
            response.status_code = 200
        return receipt

    return app

# The local demo includes an unseeded ID (999) for the missing-order case.
app = create_app(
    session=Session(
        allowed_order_ids=frozenset({"101", "102", "103", "999"}),
        capabilities=frozenset({"orders:read", "refunds:write", "tickets:write"}),
    )
)
