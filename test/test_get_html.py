"""``get_html``: a time limit, and no certificate check only after a certificate error."""
import importlib
import logging
import socket
import threading

import pytest
import requests
from bs4 import BeautifulSoup
from urllib3.exceptions import ReadTimeoutError

from audiobooker import utils
from audiobooker.exceptions import ScrappingError
from audiobooker.scrappers import AudioBookSource

URL = "https://books.example/a?q=1"


class Reply:
    status_code = 200
    text = "<html>"
    content = (b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               b"<url><loc>http://x/a</loc></url></urlset>")

    def __init__(self):
        self.raw = type("Raw", (), {})()

    def raise_for_status(self):
        pass


class Session:
    """Each ``get`` takes the next answer; the last one stays."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


def use(monkeypatch, *answers):
    session = Session(*answers)
    monkeypatch.setattr(AudioBookSource, "session", session)
    return session


# the classes of curl_cffi, which does not have to be installed
class SSLError(OSError):
    pass


class CertificateVerifyError(SSLError):
    pass


class Timeout(OSError):
    pass


class RequestsError(OSError):
    """curl_cffi before 0.10: one class, and the code of libcurl."""

    def __init__(self, code):
        super().__init__(f"curl: ({code})")
        self.code = code


@pytest.mark.parametrize("given, sent", [({}, 30), ({"timeout": 5}, 5), ({"timeout": None}, None)])
def test_the_time_limit(monkeypatch, given, sent):
    session = use(monkeypatch, Reply())
    assert utils.get_html(URL, **given) == "<html>"
    assert session.calls == [{"timeout": sent}]


@pytest.mark.parametrize("error", [
    requests.exceptions.SSLError("expired"), SSLError("x"), CertificateVerifyError("x"),
    RequestsError(60),
], ids=["requests", "curl", "curl-verify", "old-curl"])
def test_a_certificate_error_is_asked_again_without_the_check(monkeypatch, caplog, error):
    session = use(monkeypatch, error, Reply())
    with caplog.at_level(logging.WARNING, logger="audiobooker"):
        assert utils.get_html(URL) == "<html>"
    assert session.calls == [{"timeout": 30}, {"timeout": 30, "verify": False}]
    line, = [r.getMessage() for r in caplog.records]
    assert "books.example" in line and "q=1" not in line
    assert type(error).__name__ in line and str(error).split("?")[0] in line


@pytest.mark.parametrize("error", [
    requests.ConnectionError("reset"), RequestsError(56), Exception("other"),
])
def test_another_failure_is_asked_again_with_the_check(monkeypatch, caplog, error):
    session = use(monkeypatch, error, Reply())
    assert utils.get_html(URL) == "<html>"
    assert session.calls == [{"timeout": 30}, {"timeout": 30}]
    session = use(monkeypatch, error)
    with pytest.raises(ScrappingError):
        utils.get_html(URL)
    assert session.calls == [{"timeout": 30}, {"timeout": 30}]


def test_a_certificate_error_at_the_second_try(monkeypatch):
    session = use(monkeypatch, requests.ConnectionError("reset"),
                  requests.exceptions.SSLError("expired"), Reply())
    assert utils.get_html(URL) == "<html>"
    assert [call.get("verify") for call in session.calls] == [None, None, False]


def test_no_third_try_without_the_check(monkeypatch):
    session = use(monkeypatch, requests.exceptions.SSLError("x"))
    with pytest.raises(ScrappingError):
        utils.get_html(URL)
    assert [call.get("verify") for call in session.calls] == [None, False]


@pytest.mark.parametrize("verify", [True, False, "/a/ca.pem"])
def test_a_caller_with_its_own_verify(monkeypatch, verify):
    session = use(monkeypatch, requests.exceptions.SSLError("x"))
    with pytest.raises(ScrappingError):
        utils.get_html(URL, verify=verify)
    assert session.calls == [{"timeout": 30, "verify": verify}]
    session = use(monkeypatch, requests.ConnectionError("reset"), Reply())
    assert utils.get_html(URL, verify=verify) == "<html>"
    assert session.calls == [{"timeout": 30, "verify": verify}] * 2


@pytest.mark.parametrize("error", [
    requests.ReadTimeout("x"), requests.ConnectTimeout("x"), Timeout("x"), RequestsError(28),
    requests.ConnectionError(ReadTimeoutError(None, URL, "stalled")),
], ids=["read", "connect", "curl", "old-curl", "body"])
def test_a_time_limit_gets_no_second_try(monkeypatch, error):
    session = use(monkeypatch, error)
    with pytest.raises(ScrappingError):
        utils.get_html(URL)
    assert len(session.calls) == 1


@pytest.mark.parametrize("start", [b"", b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nab"],
                         ids=["no-answer", "half-a-body"])
def test_a_silent_server_is_asked_once(monkeypatch, start):
    monkeypatch.setattr(AudioBookSource, "session", requests.Session())
    server = socket.create_server(("127.0.0.1", 0))
    kept = []

    def serve():
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            kept.append(connection)
            connection.recv(1000)
            connection.sendall(start)

    threading.Thread(target=serve, daemon=True).start()
    try:
        url = "http://127.0.0.1:%d/" % server.getsockname()[1]
        with pytest.raises(ScrappingError):
            utils.get_html(url, timeout=1)
        assert len(kept) == 1
    finally:
        server.close()
        for connection in kept:
            connection.close()


def test_a_sitemap_is_read_with_a_time_limit(monkeypatch):
    sent = []

    def get(url, **kwargs):
        sent.append(kwargs.get("timeout"))
        return Reply()

    monkeypatch.setattr(requests, "get", get)
    assert list(utils.iter_sitemap_urls("http://x/sitemap.xml")) == ["http://x/a"]
    assert sent == [30]


def test_the_warning_keeps_the_cause_and_not_the_query(monkeypatch, caplog):
    error = requests.exceptions.SSLError(
        "Max retries exceeded with url: /a?q=1 (Caused by SSLError('handshake cut'))")
    use(monkeypatch, error, Reply())
    with caplog.at_level(logging.WARNING, logger="audiobooker"):
        utils.get_html(URL)
    assert "handshake cut" in caplog.text and "q=1" not in caplog.text


def test_a_sitemap_takes_a_time_limit_and_passes_it_on(monkeypatch):
    index = Reply()
    index.content = (b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                     b"<sitemap><loc>http://x/child.xml</loc></sitemap></sitemapindex>")
    replies, sent = [index, Reply()], []

    def get(url, **kwargs):
        sent.append(kwargs.get("timeout"))
        return replies.pop(0)

    monkeypatch.setattr(requests, "get", get)
    assert list(utils.iter_sitemap_urls("http://x/index.xml", timeout=5)) == ["http://x/a"]
    assert sent == [5, 5]


def test_another_downloader_of_the_sitemap_library_stays(monkeypatch):
    from sitemapparser import site_map_parser

    def own(url):
        raise AssertionError("the library downloader of another caller")

    monkeypatch.setattr(site_map_parser, "download_uri_data", own)
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Reply())
    assert list(utils.iter_sitemap_urls("http://x/sitemap.xml")) == ["http://x/a"]
    assert site_map_parser.download_uri_data is own


class Limited(Session):
    """A session with a time limit of its own, as curl_cffi and unblock_requests have."""

    def __init__(self, timeout, *answers):
        super().__init__(*answers)
        self.timeout = timeout


@pytest.mark.parametrize("own, sent", [(120, [{"timeout": 120}]), (None, [{"timeout": 30}])])
def test_the_time_limit_of_the_session_stays(monkeypatch, own, sent):
    session = Limited(own, Reply())
    monkeypatch.setattr(AudioBookSource, "session", session)
    assert utils.get_html(URL) == "<html>"
    assert session.calls == sent
    session.calls.clear()
    assert utils.get_html(URL, timeout=5) == "<html>"
    assert session.calls == [{"timeout": 5}]


def test_a_session_whose_get_takes_no_time_limit(monkeypatch):
    class Plain:
        def get(self, url):
            return Reply()

    monkeypatch.setattr(AudioBookSource, "session", Plain())
    assert utils.get_html(URL) == "<html>"


@pytest.mark.parametrize("module, name", [
    ("audioanarchy", "AudioAnarchyAudioBook"),
    ("darkerprojects", "DarkerProjectsAudioBook"),
    ("goldenaudiobooks", "GoldenAudioBooksAudioBook"),
    ("hpaudiotales", "HPTalesAudioBook"),
    ("stephenkingaudiobooks", "StephenKingAudioBook"),
])
def test_parse_page_without_a_page_takes_a_time_limit(monkeypatch, module, name):
    reply = Reply()
    reply.text = "<html></html>"
    session = use(monkeypatch, reply)
    scrapper = importlib.import_module(f"audiobooker.scrappers.{module}")
    getattr(scrapper, name)(url=URL).parse_page(timeout=5)
    assert session.calls == [{"timeout": 5}]


def test_a_proxy_whose_certificate_fails_is_asked_again_without_the_check(monkeypatch, caplog):
    class Recorded(requests.Session):
        calls = []

        def get(self, url, **kwargs):
            self.calls.append(kwargs.get("verify"))
            return super().get(url, **kwargs)

    monkeypatch.setattr(AudioBookSource, "session", Recorded())
    server = socket.create_server(("127.0.0.1", 0))
    kept = []

    def serve():  # no TLS at all: the handshake with the https proxy fails
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            kept.append(connection)
            connection.sendall(b"no TLS here\r\n")
            connection.close()

    threading.Thread(target=serve, daemon=True).start()
    try:
        proxy = "https://127.0.0.1:%d" % server.getsockname()[1]
        with caplog.at_level(logging.WARNING, logger="audiobooker"):
            with pytest.raises(ScrappingError):
                utils.get_html("https://books.invalid/", proxies={"https": proxy}, timeout=5)
        assert Recorded.calls == [None, False]
        assert "books.invalid" in caplog.text
    finally:
        server.close()


def test_a_requests_session_with_a_timeout_passes_it_on(monkeypatch):
    class Recorded(requests.Session):
        sent = []

        def get(self, url, **kwargs):
            self.sent.append(kwargs)
            return Reply()

    session = Recorded()
    session.timeout = 60  # requests itself never reads it
    monkeypatch.setattr(AudioBookSource, "session", session)
    assert utils.get_html(URL) == "<html>"
    assert session.sent == [{"timeout": 60}]


@pytest.mark.parametrize("module, name", [
    ("audioanarchy", "AudioAnarchyAudioBook"),
    ("darkerprojects", "DarkerProjectsAudioBook"),
    ("goldenaudiobooks", "GoldenAudioBooksAudioBook"),
    ("hpaudiotales", "HPTalesAudioBook"),
    ("stephenkingaudiobooks", "StephenKingAudioBook"),
])
def test_parse_page_with_a_page_takes_no_request_arguments(module, name):
    scrapper = importlib.import_module(f"audiobooker.scrappers.{module}")
    page = BeautifulSoup("<html></html>", "html.parser")
    with pytest.raises(TypeError, match="page"):
        getattr(scrapper, name)(url=URL).parse_page(page, timout=5)
