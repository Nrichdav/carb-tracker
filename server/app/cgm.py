"""Real-time glucose from his own sensor, paired like any other app login.

No API keys, no Nightscout, no docker-compose editing: pick the brand from a
menu and enter the same email/password already used to sign into that
brand's own phone app (Dexcom app, or LibreLinkUp -- the companion app a
caregiver uses to follow someone else's Libre). This module does the same
thing those "follower" apps do: it reads the account's latest reading over
the brand's existing share/follow service. It only ever reads -- it can't
change anything on the sensor or in his Dexcom/Libre account.

Eversense (the implanted sensor): Eversense doesn't offer a personal
read-only share API like Dexcom/Libre do, so it isn't in the menu yet. The
practical bridge today is through Nightscout (see README.md's "advanced"
section) -- that still needs someone to set up a Nightscout instance once,
which is the one case this module can't fully remove.
"""
import asyncio
import logging
import time

import httpx
from fastapi import HTTPException

from . import config, integrations, secrets_store
from .db import connect as db_connect

log = logging.getLogger("carbtracker")

# Public follower apps have used this fixed Dexcom Share "application ID" for
# years (it identifies the Share protocol itself, not any one person's
# account) -- the same one the official Dexcom Follow apps use.
_DEXCOM_APPLICATION_ID = "d8665ade-9673-4e27-9ff6-92db4ce13d13"


class PairingError(Exception):
    """Wrong login, or the brand's service didn't answer -- shown to whoever is pairing."""


class DexcomDriver:
    def __init__(self, region: str):
        self.base = "https://shareous1.dexcom.com" if region == "ous" else "https://share2.dexcom.com"

    async def login(self, username: str, password: str) -> str:
        async with httpx.AsyncClient(timeout=15) as client:
            try:
                r = await client.post(
                    f"{self.base}/ShareWebServices/Services/General/AuthenticatePublisherAccount",
                    json={"accountName": username, "password": password, "applicationId": _DEXCOM_APPLICATION_ID},
                )
            except httpx.HTTPError as exc:
                raise PairingError("Couldn't reach Dexcom. Try again in a moment.") from exc
            if r.status_code == 500 or (r.status_code == 200 and r.text.strip() == '""'):
                raise PairingError("That Dexcom email or password wasn't accepted.")
            r.raise_for_status()
            account_id = r.json()
            r2 = await client.post(
                f"{self.base}/ShareWebServices/Services/General/LoginPublisherAccountById",
                json={"accountId": account_id, "password": password, "applicationId": _DEXCOM_APPLICATION_ID},
            )
            if r2.status_code == 500:
                raise PairingError("That Dexcom email or password wasn't accepted.")
            r2.raise_for_status()
            return r2.json()

    async def latest(self, session_id: str) -> tuple[int, int] | None:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                f"{self.base}/ShareWebServices/Services/Publisher/ReadPublisherLatestGlucoseValues",
                json={"sessionId": session_id, "minutes": 60, "maxCount": 1},
            )
            r.raise_for_status()
            data = r.json()
        if not data:
            return None
        entry = data[0]
        ts_ms = int(entry["WT"].strip("/Date()"))
        return ts_ms // 1000, int(entry["Value"])

    async def fetch(self, username: str, password: str) -> tuple[int, int] | None:
        session_id = await self.login(username, password)
        return await self.latest(session_id)


class LibreLinkUpDriver:
    # LibreLinkUp (the Libre "follower" app) talks to one of several regional
    # hosts; this one redirects us to the right one on first login.
    _HEADERS = {
        "User-Agent": "carb-tracker/1.0 (+https://github.com)",
        "version": "4.12.0",
        "product": "llu.android",
        "content-type": "application/json",
    }

    async def fetch(self, username: str, password: str) -> tuple[int, int] | None:
        host = "api.libreview.io"
        async with httpx.AsyncClient(timeout=15, headers=self._HEADERS) as client:
            token = await self._login(client, host, username, password)
            if isinstance(token, tuple):  # redirected to a regional host
                host, token = token
            r = await client.get(f"https://{host}/llu/connections", headers={"Authorization": f"Bearer {token}"})
            if r.status_code in (401, 403):
                raise PairingError("That LibreLinkUp email or password wasn't accepted.")
            r.raise_for_status()
            conns = r.json().get("data") or []
            if not conns:
                raise PairingError(
                    "Signed in, but LibreLinkUp has no one to follow on this account. "
                    "In the LibreLinkUp app, make sure his Libre account has invited this account as a follower."
                )
            gm = conns[0].get("glucoseMeasurement")
            if not gm:
                return None
            ts = time.strptime(gm["Timestamp"], "%m/%d/%Y %I:%M:%S %p")
            return int(time.mktime(ts)), int(gm["Value"])

    async def _login(self, client: httpx.AsyncClient, host: str, username: str, password: str):
        r = await client.post(f"https://{host}/llu/auth/login", json={"email": username, "password": password})
        if r.status_code in (401, 403):
            raise PairingError("That LibreLinkUp email or password wasn't accepted.")
        r.raise_for_status()
        body = r.json()
        redirect = (body.get("data") or {}).get("redirect")
        region = (body.get("data") or {}).get("region")
        if redirect and region:
            new_host = f"api-{region}.libreview.io"
            return new_host, await self._login(client, new_host, username, password)
        token = (((body.get("data") or {}).get("authTicket") or {}).get("token"))
        if not token:
            raise PairingError("That LibreLinkUp email or password wasn't accepted.")
        return token


# Menu shown in the app/dashboard. Keys are what gets stored and polled with.
PROVIDERS = {
    "dexcom_us": {"label": "Dexcom G6 / G7 (United States)", "driver": lambda: DexcomDriver("us")},
    "dexcom_ous": {"label": "Dexcom G6 / G7 (outside the United States)", "driver": lambda: DexcomDriver("ous")},
    "libre": {"label": "Freestyle Libre 2 / 3 (via LibreLinkUp)", "driver": lambda: LibreLinkUpDriver()},
}


def provider_menu() -> list[dict]:
    return [{"id": k, "label": v["label"]} for k, v in PROVIDERS.items()]


async def pair(conn, provider: str, username: str, password: str, user_id: int) -> dict:
    info = PROVIDERS.get(provider)
    if not info:
        raise HTTPException(422, "Unknown glucose-monitor type.")
    driver = info["driver"]()
    try:
        reading = await driver.fetch(username, password)
    except PairingError as exc:
        raise HTTPException(422, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Couldn't reach that service right now. Try again in a moment.") from exc
    now = int(time.time())
    conn.execute(
        "INSERT INTO cgm_connection(id, provider, label, username, enc_password, status, error,"
        " last_reading_ts, last_reading_mgdl, connected_at, connected_by) VALUES"
        " (1,?,?,?,?,'connected',NULL,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET provider=excluded.provider, label=excluded.label,"
        " username=excluded.username, enc_password=excluded.enc_password, status='connected', error=NULL,"
        " last_reading_ts=excluded.last_reading_ts, last_reading_mgdl=excluded.last_reading_mgdl,"
        " connected_at=excluded.connected_at, connected_by=excluded.connected_by",
        (provider, info["label"], username, secrets_store.encrypt(password),
         reading[0] if reading else None, reading[1] if reading else None, now, user_id),
    )
    conn.commit()
    if reading:
        _store_reading(conn, *reading)
    return get_status(conn)


def unpair(conn) -> None:
    conn.execute("DELETE FROM cgm_connection WHERE id = 1")
    conn.commit()


def get_status(conn) -> dict:
    row = conn.execute("SELECT * FROM cgm_connection WHERE id = 1").fetchone()
    if not row:
        return {"connected": False}
    masked = row["username"]
    if "@" in masked:
        name, _, domain = masked.partition("@")
        masked = (name[:2] + "…") if len(name) > 2 else "…"
        masked += "@" + domain
    return {
        "connected": True,
        "provider": row["provider"],
        "label": row["label"],
        "username": masked,
        "status": row["status"],
        "error": row["error"],
        "last_reading_ts": row["last_reading_ts"],
        "last_reading_mgdl": row["last_reading_mgdl"],
    }


def _store_reading(conn, ts: int, mgdl: int) -> None:
    conn.execute("INSERT OR IGNORE INTO glucose(ts, mgdl, source) VALUES(?,?, 'cgm')", (ts, mgdl))
    conn.commit()


async def cgm_poll_loop() -> None:
    """Background task: re-reads the paired account every CGM_POLL_SECONDS."""
    while True:
        await asyncio.sleep(config.CGM_POLL_SECONDS)
        conn = db_connect()
        try:
            row = conn.execute("SELECT * FROM cgm_connection WHERE id = 1").fetchone()
            if not row:
                continue
            info = PROVIDERS.get(row["provider"])
            if not info:
                continue
            try:
                password = secrets_store.decrypt(row["enc_password"])
                reading = await info["driver"]().fetch(row["username"], password)
            except PairingError as exc:
                conn.execute("UPDATE cgm_connection SET status='error', error=? WHERE id=1", (str(exc),))
                conn.commit()
                continue
            except Exception as exc:  # keep the loop alive through transient failures
                log.warning("cgm poll failed: %s", exc)
                conn.execute(
                    "UPDATE cgm_connection SET status='error', error=? WHERE id=1",
                    ("Couldn't reach the service just now; will try again.",),
                )
                conn.commit()
                continue
            if reading:
                ts, mgdl = reading
                _store_reading(conn, ts, mgdl)
                conn.execute(
                    "UPDATE cgm_connection SET status='connected', error=NULL,"
                    " last_reading_ts=?, last_reading_mgdl=? WHERE id=1",
                    (ts, mgdl),
                )
                conn.commit()
                if time.time() - ts < 900:
                    await asyncio.to_thread(integrations.maybe_alert_urgent_glucose, mgdl)
            else:
                conn.execute("UPDATE cgm_connection SET status='connected', error=NULL WHERE id=1")
                conn.commit()
        finally:
            conn.close()
