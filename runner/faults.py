"""Transport faults applied outside the shop's transaction."""

from typing import Literal

import httpx

TimeoutKind = Literal["timeout_before", "timeout_after"]


class RefundFaultTransport(httpx.AsyncBaseTransport):
    """Apply a schedule indexed by refund attempt, starting at one."""

    def __init__(self, inner: httpx.AsyncBaseTransport, schedule: dict[int, TimeoutKind]):
        self.inner = inner
        self.schedule = dict(schedule)
        self.attempts = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or request.url.path != "/refunds":
            return await self.inner.handle_async_request(request)

        self.attempts += 1
        fault = self.schedule.get(self.attempts)
        if fault == "timeout_before":
            raise httpx.ReadTimeout("Refund response timed out", request=request)

        response = await self.inner.handle_async_request(request)
        if fault == "timeout_after" and response.status_code in (200, 201):
            # The shop has committed. Hide the receipt, preserving the database.
            await response.aclose()
            raise httpx.ReadTimeout("Refund response timed out", request=request)
        return response

    async def aclose(self) -> None:
        await self.inner.aclose()
