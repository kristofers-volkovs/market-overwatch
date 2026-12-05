"""In-process stand-in for ss.lv: saved pages behind an httpx.MockTransport."""

import asyncio
import itertools
from urllib.parse import parse_qsl, urlsplit

import httpx

HTML_CONTENT_TYPE = "text/html; charset=utf-8"
NOT_FOUND_HTML = "<html><body>scenario fake: not served</body></html>"
# Real ss.lv sets a session cookie; the client must still never send one back.
SESSION_COOKIE = "PHPSESSID=scenario; Path=/"
SESSION_COOKIE_NAME = "PHPSESSID"
FILTER_SEGMENT = "filter/"
FILTER_SESSION_PREFIX = "scenario-filter-session-"
# ss.lv sets `sid` on the filter POST and again on the filtered GET.
FILTER_SID_COOKIE = "sid=scenario-filter; Path=/"


class FakeSslvSite:
    """In-process ss.lv behind httpx.MockTransport. Unserved URLs answer 404 and are recorded."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.filter_posts: list[dict[str, str]] = []
        self.transport = httpx.MockTransport(self.__handle)
        self.__pages: dict[str, str] = {}
        self.__prefixed_pages: dict[str, str] = {}
        self.__failures: dict[str, int] = {}
        self.__filtered_pages: dict[str, str] = {}
        self.__filter_session_numbers = itertools.count(1)
        self.__issued_sessions: set[str] = set()
        # Session id -> the list URL whose filter that session holds.
        self.__stored_filters: dict[str, str] = {}
        self.__open = asyncio.Event()
        self.__open.set()

    def serve(self, *, url: str, html: str) -> None:
        self.__pages[url] = html

    def serve_prefix(self, *, url_prefix: str, html: str) -> None:
        """Serve `html` for every URL starting with the prefix; exact URLs win."""
        self.__prefixed_pages[url_prefix] = html

    def serve_filter(self, *, list_url: str, html: str) -> None:
        """The `filter/` steps of sslv_site.md "Category Filters" for this list.

        A `filter/` GET without a session the fake issued gets a fresh `PHPSESSID` and
        a redirect to the list. Every POST is recorded in `filter_posts`; only one with
        such a session is stored. Once the session holds a form, `filter/` answers
        `html` and `filter/pageN.html` the page served for that URL; anything else
        redirects to the list.
        """
        self.__filtered_pages[list_url] = html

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
        for list_url in self.__filtered_pages:
            if url.startswith(list_url + FILTER_SEGMENT):
                return self.__filter_step(request=request, list_url=list_url)
        html = self.__served_html(url=url)
        if html is None:
            return html_response(status_code=404, html=NOT_FOUND_HTML)
        return html_response(status_code=200, html=html)

    def __served_html(self, *, url: str) -> str | None:
        html = self.__pages.get(url)
        if html is not None:
            return html
        return next(
            (
                prefixed_html
                for url_prefix, prefixed_html in self.__prefixed_pages.items()
                if url.startswith(url_prefix)
            ),
            None,
        )

    def __filter_step(self, *, request: httpx.Request, list_url: str) -> httpx.Response:
        list_path = urlsplit(list_url).path
        session_id = request_cookies(request=request).get(SESSION_COOKIE_NAME)
        if session_id not in self.__issued_sessions:
            session_id = None
        if request.method == "POST":
            form = dict(parse_qsl(request.content.decode(), keep_blank_values=True))
            self.filter_posts.append(form)
            if session_id is not None:
                self.__stored_filters[session_id] = list_url
            # A path, not a full URL, as ss.lv sends it.
            return redirect_response(
                location=list_path + FILTER_SEGMENT, set_cookie=FILTER_SID_COOKIE
            )
        if session_id is None:
            new_session_id = (
                f"{FILTER_SESSION_PREFIX}{next(self.__filter_session_numbers)}"
            )
            self.__issued_sessions.add(new_session_id)
            return redirect_response(
                location=list_path,
                set_cookie=f"{SESSION_COOKIE_NAME}={new_session_id}; Path=/; HttpOnly",
            )
        if self.__stored_filters.get(session_id) != list_url:
            return redirect_response(location=list_path, set_cookie=None)
        url = str(request.url)
        html = (
            self.__filtered_pages[list_url]
            if url == list_url + FILTER_SEGMENT
            else self.__served_html(url=url)
        )
        if html is None:
            # Past the last filtered page ss.lv redirects to the list.
            return redirect_response(location=list_path, set_cookie=None)
        return html_response(status_code=200, html=html, set_cookie=FILTER_SID_COOKIE)


def request_cookies(*, request: httpx.Request) -> dict[str, str]:
    """Name and value of each cookie in the request's Cookie header."""
    cookies: dict[str, str] = {}
    for pair in request.headers.get("cookie", "").split(";"):
        name, separator, value = pair.partition("=")
        if separator:
            cookies[name.strip()] = value.strip()
    return cookies


def html_response(
    *, status_code: int, html: str, set_cookie: str = SESSION_COOKIE
) -> httpx.Response:
    # The real SslvClient refuses any 200 that is not text/html.
    return httpx.Response(
        status_code,
        content=html.encode("utf-8"),
        headers={"content-type": HTML_CONTENT_TYPE, "set-cookie": set_cookie},
    )


def redirect_response(*, location: str, set_cookie: str | None) -> httpx.Response:
    headers = {"content-type": HTML_CONTENT_TYPE, "location": location}
    if set_cookie is not None:
        headers["set-cookie"] = set_cookie
    return httpx.Response(httpx.codes.FOUND, headers=headers)
