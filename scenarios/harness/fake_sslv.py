"""In-process stand-in for ss.lv: saved pages behind an httpx.MockTransport."""

import asyncio

import httpx

HTML_CONTENT_TYPE = "text/html; charset=utf-8"
NOT_FOUND_HTML = "<html><body>scenario fake: not served</body></html>"
# Real ss.lv sets a session cookie; the client must still never send one back.
SESSION_COOKIE = "PHPSESSID=scenario; Path=/"


class FakeSslvSite:
    """In-process ss.lv behind httpx.MockTransport. Unserved URLs answer 404 and are recorded."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self.__handle)
        self.__pages: dict[str, str] = {}
        self.__prefixed_pages: dict[str, str] = {}
        self.__failures: dict[str, int] = {}
        self.__open = asyncio.Event()
        self.__open.set()

    def serve(self, *, url: str, html: str) -> None:
        self.__pages[url] = html

    def serve_prefix(self, *, url_prefix: str, html: str) -> None:
        """Serve `html` for every URL starting with the prefix; exact URLs win."""
        self.__prefixed_pages[url_prefix] = html

    def fail(self, *, url: str, status_code: int) -> None:
        """Answer `status_code` for this URL, even when it is also served."""
        self.__failures[url] = status_code

    def pause(self) -> None:
        """Hold every request from now on until resume()."""
        self.__open.clear()

    def resume(self) -> None:
        self.__open.set()

    async def __handle(self, request: httpx.Request) -> httpx.Response:
        # Recorded on arrival, so a held request already shows up.
        self.requests.append(request)
        await self.__open.wait()
        url = str(request.url)
        failure_status_code = self.__failures.get(url)
        if failure_status_code is not None:
            return html_response(status_code=failure_status_code, html=NOT_FOUND_HTML)
        html = self.__pages.get(url)
        if html is None:
            html = next(
                (
                    prefixed_html
                    for url_prefix, prefixed_html in self.__prefixed_pages.items()
                    if url.startswith(url_prefix)
                ),
                None,
            )
        if html is None:
            return html_response(status_code=404, html=NOT_FOUND_HTML)
        return html_response(status_code=200, html=html)


def html_response(*, status_code: int, html: str) -> httpx.Response:
    # The real SslvClient refuses any 200 that is not text/html.
    return httpx.Response(
        status_code,
        content=html.encode("utf-8"),
        headers={"content-type": HTML_CONTENT_TYPE, "set-cookie": SESSION_COOKIE},
    )
