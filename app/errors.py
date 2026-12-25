import traceback

import httpx

import briefs
import fsguard
import gcal
import gmail
import when

GENERIC = "Something went wrong in Rosie. The details are in the log."
UNREACHABLE = "Couldn't reach a service Rosie needs. Check your connection and try again."


def report(where, e):
    if isinstance(e, when.DateError):
        return str(e), 400
    text = "".join(traceback.format_exception(type(e), e, e.__traceback__))[-1500:]
    briefs.log(f"error in {where}: {fsguard.redact(text)[0]}")
    if isinstance(e, (gcal.LoginExpired, gmail.MailLoginExpired)):
        return str(e) or "Google login expired. Log in again.", 503
    if isinstance(e, (httpx.HTTPError, ConnectionError, TimeoutError)):
        return UNREACHABLE, 503
    return GENERIC, 500
