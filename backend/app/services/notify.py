"""Notifier dispatch + the one SSRF guard shared with the notifiers API.

The guard lives here (not in the API blueprint) because a notifier URL must be
validated at the point of USE, not only where it's saved: a URL can arrive via
add-on options / env and bypass the API's create/update check. Both the API and
the dispatcher import `url_is_safe` so there is a single definition.
"""
import ipaddress
import logging
import socket
import threading
from urllib.parse import parse_qsl, urlparse

_LOGGER = logging.getLogger("homehoard.notify")

# Hard deadline for ONE outbound send. Apprise's notify() does blocking network
# I/O with no per-call timeout parameter, so without this a black-holed endpoint
# (a phone asleep on a flaky network, a stalled webhook) pins the request
# thread — and its gunicorn worker — indefinitely.
SEND_TIMEOUT_SECONDS = 10

# Returned by _send_with_timeout when a send outlived its deadline. A distinct
# object, so it can never be confused with the sender's own True/False result.
_TIMEOUT = object()

# Fail-safe design: the authority of these Apprise schemes is an ID/TOKEN, not a
# network host, so their "hostname" must NOT be DNS-resolved (it isn't a host).
# EVERY OTHER scheme is treated as host-addressed and is resolved-and-checked —
# including self-hostable providers (gotify/mmost/rocket/nextcloud/ntfy/mqtt/
# matrix, the http family) and any scheme we don't recognise. An earlier
# allowlist of host-schemes was the wrong default: a host-addressed provider we
# forgot to list (e.g. gotify://internal-box/token) sailed straight through
# unresolved. A missing token scheme here only fails CLOSED (its token gets
# resolved, fails, and the notifier is refused) — never an SSRF.
_TOKEN_ONLY_SCHEMES = {
    "discord", "tgram", "telegram", "slack", "join", "pover", "pushover",
    "pbul", "pushbullet", "prowl", "gitter", "flock", "webexteams", "msteams",
    "techulus", "pushed", "spush", "twilio", "clicksend", "nexmo", "vonage",
    "sns", "mailgun", "sendgrid", "ses", "pushjet", "faast", "boxcar",
}


# Host-addressed schemes (resolved and checked below). Together with the token
# schemes above this is the whole allowlist: a scheme not named here is refused,
# so an Apprise plugin added later is not reachable until someone vets it.
_HOST_SCHEMES = {
    "http", "https", "json", "jsons", "xml", "xmls", "form", "forms",
    "gotify", "gotifys", "ntfy", "ntfys", "mmost", "mmosts", "rocket", "rockets",
    "matrix", "matrixs", "nctalk", "nctalks", "ncloud", "mqtt", "mqtts",
    "mailto", "mailtos", "bark", "barks", "signal", "signals", "zulip", "ifttt",
    "pagerduty", "opsgenie", "line",
}
_ALLOWED_SCHEMES = _TOKEN_ONLY_SCHEMES | _HOST_SCHEMES

# Query parameters that make a sender talk to a host other than the URL's own
# (mailto://u:p@8.8.8.8?smtp=127.0.0.1 passes a check of the authority alone).
_HOST_OVERRIDE_PARAMS = {"smtp", "server", "host", "hostname", "mx", "relay", "url", "endpoint"}


def _is_blocked_ip(ip) -> bool:
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def url_is_safe(url: str) -> bool:
    """Reject notifier URLs that would let the server reach internal hosts
    (SSRF: cloud metadata, RFC1918, loopback, link-local, …).

    Residuals (documented, not silently claimed solved): this validates the URL
    at save/dispatch time, but Apprise resolves + connects again at send time, so
    (a) a host that 302-redirects to an internal address and (b) DNS rebinding (a
    public A on our lookup, a private A on Apprise's) both slip past — closing
    either needs pinning the validated IP and forcing the send to it, or a
    no-redirect transport. Acceptable here: notifier URLs are operator-set on a
    trusted household add-on, not arbitrary attacker input."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if not parsed.scheme or parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return False
    # Apprise splits one string into several URLs on commas and whitespace, so a
    # second, unchecked target can ride along behind a harmless first one.
    if any(c.isspace() or c == "," or ord(c) < 32 for c in url):
        return False
    try:
        params = parse_qsl(parsed.query, keep_blank_values=True)
    except ValueError:
        return False
    if any(k.strip().lower() in _HOST_OVERRIDE_PARAMS for k, _ in params):
        return False
    host = parsed.hostname

    # A literal internal IP is never allowed, whatever the scheme.
    if host:
        try:
            return not _is_blocked_ip(ipaddress.ip_address(host))
        except ValueError:
            pass  # not an IP literal — fall through to hostname handling

    if parsed.scheme.lower() in _TOKEN_ONLY_SCHEMES:
        return True  # authority is an id/token, not a network host — don't resolve
    # Everything else is host-addressed: resolve and reject any internal target.
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False  # unresolvable host → refuse (fail closed)
    return all(not _is_blocked_ip(ipaddress.ip_address(i[4][0])) for i in infos)


def _apprise_send(url: str, title: str, body: str) -> bool:
    """Default sender: deliver one notification via Apprise. Returns False (never
    raises) when Apprise isn't installed or the send fails, so a dead notifier
    can't break the dispatch of the others."""
    try:
        import apprise
    except ImportError:
        return False
    try:
        ap = apprise.Apprise()
        return bool(ap.add(url) and ap.notify(body=body, title=title))
    except Exception as exc:
        # Type + scheme only: the URL itself carries the provider token /
        # password, and str(exc) from Apprise can echo it back.
        scheme = url.partition(":")[0] if ":" in url else ""
        _LOGGER.warning("notifier send failed (%s) for a %s:// notifier",
                        type(exc).__name__, scheme if scheme.isalnum() else "?")
        return False


def _send_with_timeout(send, url, title, body, timeout):
    """Run ``send(url, title, body)`` under a hard deadline; return its result,
    or the module-level ``_TIMEOUT`` sentinel if it is still running after
    ``timeout`` seconds.

    The send runs on a fresh daemon thread per call — deliberately NOT a pool:
    a hung send must be able to neither delay container shutdown/restart nor
    hold up the next send. If the sender raises, the exception is re-raised on
    the calling thread, so behavior matches a direct ``send(...)`` call (the
    default sender never raises; injected senders might).

    At-most-once semantics: a send that blew its deadline may still complete
    afterwards — if the endpoint answers late, a duplicate notification is
    possible. For alerts that is the safe direction (a late duplicate beats a
    lost alert), and there is deliberately no retry queue: the app has no
    scheduler or broker by design (docs/monitoring.md).
    """
    box = {}

    def _run():
        try:
            box["result"] = send(url, title, body)
        except Exception as exc:
            box["error"] = exc

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        return _TIMEOUT
    if "error" in box:
        raise box["error"]
    return box.get("result")


def send_to_notifiers(notifiers, *, title, body, sender=None):
    """Send `title`/`body` to each active notifier, re-validating every URL at
    the point of use (config can bypass the API's save-time check). One dead,
    blocked, or timed-out notifier is recorded and skipped, never fatal to the
    rest. Every send is bounded by SEND_TIMEOUT_SECONDS: an endpoint that
    stops answering yields a "timeout" result instead of pinning the caller.

    `sender(url, title, body) -> bool` is injectable so the loop is testable
    without Apprise or a live network."""
    send = sender or _apprise_send
    results = []
    for n in notifiers:
        url = getattr(n, "url", "") or ""
        if not url_is_safe(url):
            results.append({"id": getattr(n, "id", None), "ok": False,
                            "error": "blocked"})
            continue
        sent = _send_with_timeout(send, url, title, body, SEND_TIMEOUT_SECONDS)
        if sent is _TIMEOUT:
            results.append({"id": getattr(n, "id", None), "ok": False,
                            "error": "timeout"})
            continue
        ok = bool(sent)
        results.append({"id": getattr(n, "id", None), "ok": ok,
                        "error": None if ok else "send failed"})
    return results
