"""Async client of Ork's HTTP API (the same API the web UI uses).

Authentication is the `ork_sess` cookie returned by /api/auth/login. Ork marks it `Secure`, so
it is kept and sent by hand: this works over plain http to 127.0.0.1 as well as over HTTPS.
"""

from __future__ import annotations

import json
import mimetypes
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

COOKIE = "ork_sess"


SUPPORTED_API = 1     # the Ork HTTP API version this client speaks (GET /api/info "api")

class ApiError(Exception):
    def __init__(self, status: int, message: str, data: Any = None):
        super().__init__(message)
        self.status, self.message, self.data = status, message, data

    def __str__(self) -> str:
        return self.message


class AuthRequired(ApiError):
    pass


class NeedCode(ApiError):
    """Login needs (or got a wrong) two-factor code."""


def q(path: str) -> str:
    """Quote a relative path for use inside a URL path, keeping the slashes."""
    return quote(path.strip("/"), safe="/")


def normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = ("http://" if url.startswith(("127.", "localhost")) else "https://") + url
    return url


class Client:
    def __init__(self, base_url: str, token: str = "", timeout: float = 30.0):
        self.base_url = normalize_url(base_url)
        self.token = token
        self.username = ""
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=timeout,
                                       follow_redirects=False,
                                       headers={"User-Agent": "ork-cli"})
        self._cache: dict[str, tuple[float, Any]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ plumbing
    def _headers(self, extra: dict | None = None) -> dict:
        h = {}
        if self.token:
            h["Cookie"] = f"{COOKIE}={self.token}"
        if extra:
            h.update(extra)
        return h

    @staticmethod
    def _cookie_from(resp: httpx.Response) -> str | None:
        for v in resp.headers.get_list("set-cookie"):
            first = v.split(";", 1)[0]
            if first.startswith(COOKIE + "="):
                return first.split("=", 1)[1]
        return None

    async def request(self, method: str, path: str, *, json_body: Any = None,
                      params: dict | None = None, headers: dict | None = None,
                      content: bytes | None = None, files=None, raw: bool = False) -> Any:
        if method != "GET":
            self._cache.clear()
        try:
            resp = await self._http.request(method, path, json=json_body, params=params,
                                            headers=self._headers(headers), content=content,
                                            files=files)
        except httpx.HTTPError as e:
            raise ApiError(0, f"cannot reach {self.base_url}: {e}") from e
        tok = self._cookie_from(resp)
        if tok:                     # login, 2FA changes: Ork issues a new session
            self.token = tok
        if raw and resp.status_code < 400:
            return resp
        data: Any
        try:
            data = resp.json()
        except ValueError:
            data = {"error": resp.text[:300] or resp.reason_phrase}
        if resp.status_code >= 400:
            msg = data.get("error") if isinstance(data, dict) else str(data)
            msg = msg or f"HTTP {resp.status_code}"
            if isinstance(data, dict) and data.get("need_code"):
                raise NeedCode(resp.status_code, msg, data)
            if resp.status_code == 401:
                raise AuthRequired(401, msg, data)
            raise ApiError(resp.status_code, msg, data)
        return data

    async def get(self, path: str, params: dict | None = None, ttl: float = 0, **kw) -> Any:
        key = path + "?" + json.dumps(params or {}, sort_keys=True)
        if ttl:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
        data = await self.request("GET", path, params=params, **kw)
        if ttl:
            self._cache[key] = (time.monotonic(), data)
        return data

    async def post(self, path: str, body: Any = None, **kw) -> Any:
        return await self.request("POST", path, json_body=body if body is not None else {}, **kw)

    async def put(self, path: str, body: Any = None, **kw) -> Any:
        return await self.request("PUT", path, json_body=body if body is not None else {}, **kw)

    async def delete(self, path: str, **kw) -> Any:
        return await self.request("DELETE", path, **kw)

    def invalidate(self) -> None:
        self._cache.clear()

    # ------------------------------------------------------------------ auth
    async def login(self, username: str, password: str, code: str = "") -> str:
        body = {"username": username, "password": password}
        if code:
            body["code"] = code
        self.token = ""
        await self.post("/api/auth/login", body)
        self.username = username
        return self.token

    async def me(self) -> dict:
        d = await self.get("/api/auth/me")
        self.username = d.get("username", "")
        return d

    async def logout(self) -> None:
        try:
            await self.post("/api/auth/logout")
        finally:
            self.token = ""

    async def change_password(self, old: str, new: str) -> dict:
        return await self.post("/api/auth/change_password", {"old": old, "new": new})

    async def twofa_setup(self, password: str) -> dict:
        return await self.post("/api/auth/2fa/setup", {"password": password})

    async def twofa_confirm(self, code: str) -> dict:
        return await self.post("/api/auth/2fa/confirm", {"code": code})

    async def twofa_disable(self, password: str, code: str) -> dict:
        return await self.post("/api/auth/2fa/disable", {"password": password, "code": code})

    # ------------------------------------------------------------------ projects
    async def projects(self, ttl: float = 2) -> list[dict]:
        return (await self.get("/api/projects", ttl=ttl))["projects"]

    async def project(self, slug: str) -> dict:
        return await self.get(f"/api/projects/{slug}")

    async def create_project(self, **fields) -> dict:
        return await self.post("/api/projects", fields)

    async def update_project(self, slug: str, **fields) -> dict:
        return await self.put(f"/api/projects/{slug}", fields)

    async def delete_project(self, slug: str) -> dict:
        return await self.delete(f"/api/projects/{slug}")

    async def set_project_group(self, slug: str, group_id: str | None) -> dict:
        return await self.put(f"/api/projects/{slug}/group", {"group_id": group_id})

    # ------------------------------------------------------------------ groups
    async def groups(self, ttl: float = 2) -> list[dict]:
        return (await self.get("/api/groups", ttl=ttl))["groups"]

    async def create_group(self, name: str, icon: str = "", color: str = "") -> dict:
        return await self.post("/api/groups", {"name": name, "icon": icon, "color": color})

    async def update_group(self, gid: str, **fields) -> dict:
        return await self.put(f"/api/groups/{gid}", fields)

    async def delete_group(self, gid: str) -> dict:
        return await self.delete(f"/api/groups/{gid}")

    async def group_context(self, gid: str) -> str:
        return (await self.get(f"/api/groups/{gid}/context")).get("text", "")

    async def set_group_context(self, gid: str, text: str) -> dict:
        return await self.put(f"/api/groups/{gid}/context", {"text": text})

    # ------------------------------------------------------------------ files
    async def files(self, slug: str, path: str = "", ttl: float = 2) -> list[dict]:
        return (await self.get(f"/api/projects/{slug}/files", {"path": path.strip("/")},
                               ttl=ttl))["files"]

    async def file_content(self, slug: str, path: str) -> dict:
        return await self.get(f"/api/projects/{slug}/files/{q(path)}/content")

    async def save_file(self, slug: str, path: str, content: str) -> dict:
        return await self.put(f"/api/projects/{slug}/files/{q(path)}/content",
                              {"content": content})

    async def new_file(self, slug: str, folder: str, name: str) -> dict:
        return await self.post(f"/api/projects/{slug}/files",
                               {"name": name, "path": folder.strip("/")})

    async def new_folder(self, slug: str, folder: str, name: str) -> dict:
        return await self.post(f"/api/projects/{slug}/folders",
                               {"name": name, "path": folder.strip("/")})

    async def copy_file(self, slug: str, path: str, target_slug: str, target_dir: str,
                        move: bool = False) -> dict:
        return await self.post(f"/api/projects/{slug}/files/{q(path)}/copy",
                               {"target_pid": target_slug, "target_path": target_dir.strip("/"),
                                "move": move})

    async def delete_file(self, slug: str, path: str) -> dict:
        return await self.delete(f"/uploads/{slug}/{q(path)}")

    async def download(self, slug: str, path: str, dest: Path) -> int:
        url = f"/uploads/{slug}/{q(path)}"
        n = 0
        async with self._http.stream("GET", url, headers=self._headers()) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                try:
                    msg = json.loads(body).get("error")
                except ValueError:
                    msg = body.decode(errors="replace")[:200]
                raise ApiError(resp.status_code, msg or f"HTTP {resp.status_code}")
            with open(dest, "wb") as f:
                async for chunk in resp.aiter_bytes():
                    f.write(chunk)
                    n += len(chunk)
        return n

    async def upload(self, slug: str, local: Path, folder: str = "", sub: str = "") -> list[str]:
        params = {"path": folder.strip("/")}
        if sub:
            params.update(folder="1", sub=sub.strip("/"))
        ctype = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
        with open(local, "rb") as f:
            d = await self.request("POST", f"/upload/{slug}", params=params,
                                   files={"file": (local.name, f, ctype)})
        return d.get("saved", [])

    async def ask(self, slug: str, path: str) -> dict:
        return await self.post(f"/api/projects/{slug}/ask", {"path": path.strip("/")})

    # ------------------------------------------------------------------ chat
    async def chats(self) -> dict:
        return (await self.get("/api/chats"))["chats"]

    async def chat_info(self, slug: str) -> dict:
        return await self.get(f"/api/projects/{slug}/chat")

    async def start_terminal(self, slug: str, new: bool = False) -> dict:
        return await self.post(f"/api/projects/{slug}/terminal", {"new": True} if new else {})

    async def close_chat(self, slug: str) -> dict:
        return await self.post(f"/api/chats/{slug}/close")

    async def transcripts(self, slug: str) -> list[dict]:
        return (await self.get(f"/api/projects/{slug}/transcripts"))["sessions"]

    async def transcript(self, slug: str, sid: str, limit: int = 300) -> dict:
        return await self.get(f"/api/projects/{slug}/transcripts/{sid}", {"limit": limit})

    async def remote(self, slug: str, log: bool = False) -> dict:
        return await self.get(f"/api/projects/{slug}/remote", {"log": 1} if log else None)

    async def remote_flush(self, slug: str) -> dict:
        return await self.post(f"/api/projects/{slug}/remote/flush")

    async def terminal_token(self, slug: str) -> str:
        """The token ttyd wants in the first WebSocket frame. Ork >= 0.1.0 starts each chat's
        ttyd with a random credential that only its proxy knows: ttyd hands it out at /token
        to a request the proxy authorised, and closes a WebSocket whose AuthToken differs.
        "" when the server has none (older Ork, ORK_TTYD_AUTH=none)."""
        try:
            data = await self.get(f"/terminal/{quote(slug)}/token")
        except ApiError:
            return ""
        return str(data.get("token") or "") if isinstance(data, dict) else ""

    def ws_url(self, slug: str) -> str:
        base = self.base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        return f"{base}/terminal/{slug}/ws"

    # ------------------------------------------------------------------ settings
    async def services(self) -> dict:
        return await self.get("/api/services")

    async def service_logs(self, unit: str) -> dict:
        return await self.get(f"/api/services/{quote(unit)}/logs")

    async def service_action(self, unit: str, action: str) -> dict:
        return await self.post(f"/api/services/{quote(unit)}/{action}")

    async def harnesses(self) -> dict:
        return await self.get("/api/harnesses", ttl=5)

    async def harness_action(self, hid: str, action: str) -> dict:
        return await self.post(f"/api/harnesses/{hid}/{action}")

    async def harness_log(self, hid: str) -> dict:
        return await self.get(f"/api/harnesses/{hid}/log")

    async def endpoint_models(self, url: str, vault: str = "") -> list[str]:
        return (await self.post("/api/endpoints/models", {"url": url, "vault": vault}))["models"]

    async def hosts(self) -> list[dict]:
        return (await self.get("/api/hosts", ttl=2))["hosts"]

    async def add_host(self, name: str, host: str, port: int | str, user: str,
                       password: str = "") -> dict:
        return await self.post("/api/hosts", {"name": name, "host": host, "port": port,
                                              "user": user, "password": password})

    async def delete_host(self, hid: str) -> dict:
        return await self.delete(f"/api/hosts/{hid}")

    async def host_info(self, hid: str) -> dict:
        return await self.get(f"/api/hosts/{hid}/info")

    async def host_dirs(self, hid: str, path: str = "") -> dict:
        return await self.get(f"/api/hosts/{hid}/dirs", {"path": path})

    async def host_size(self, hid: str, path: str) -> dict:
        return await self.get(f"/api/hosts/{hid}/size", {"path": path})

    async def host_mkdir(self, hid: str, path: str) -> dict:
        return await self.post(f"/api/hosts/{hid}/dirs", {"path": path})

    async def secrets(self) -> list[dict]:
        return (await self.get("/api/secrets", ttl=2))["secrets"]

    async def secret_value(self, sid: str) -> str:
        return (await self.get(f"/api/secrets/{sid}/value"))["value"]

    async def create_secret(self, **fields) -> dict:
        return await self.post("/api/secrets", fields)

    async def update_secret(self, sid: str, **fields) -> dict:
        return await self.put(f"/api/secrets/{sid}", fields)

    async def delete_secret(self, sid: str) -> dict:
        return await self.delete(f"/api/secrets/{sid}")

    async def secrets_log(self) -> list[dict]:
        """Uses of vault entries by projects (newest first); Ork 0.2+."""
        return (await self.get("/api/secrets/log"))["log"]

    async def backup(self) -> dict:
        return await self.get("/api/backup")

    async def backup_snapshots(self) -> list:
        return (await self.get("/api/backup/snapshots"))["snapshots"]

    async def backup_config(self, cfg: dict) -> dict:
        return await self.put("/api/backup/config", cfg)

    async def backup_test(self, cfg: dict | None = None) -> dict:
        return await self.post("/api/backup/test", cfg or {})

    async def backup_run(self) -> dict:
        return await self.post("/api/backup/run")

    async def backup_restore(self, snapshot: str, project: str, **extra) -> dict:
        return await self.post("/api/backup/restore",
                               {"snapshot": snapshot, "project": project, **extra})

    async def system(self) -> dict:
        return await self.get("/api/system", ttl=2)

    async def info(self) -> dict | None:
        """What the server is ({name, version, api, web_ui}); None for an Ork older than 0.1.0."""
        try:
            d = await self.get("/api/info", ttl=60)
        except ApiError as e:
            if e.status == 404:
                return None
            raise
        return d if isinstance(d, dict) else None

    async def compat_warning(self) -> str:
        """"" when this ork-cli speaks the server's API, else a one-line warning."""
        try:
            d = await self.info()
        except ApiError:
            return ""
        if d is None:
            return ("this Ork is older than 0.1.0 (no /api/info): some views may not work; "
                    "update the server (`upgrade`)")
        api = d.get("api")
        if isinstance(api, int) and api > SUPPORTED_API:
            return (f"Ork {d.get('version', '?')} speaks API {api}, this ork-cli knows API "
                    f"{SUPPORTED_API}: run `ork self-update`")
        return ""

    async def update_status(self, check: bool = False) -> dict:
        """Installed and newest Ork release, last update run (Ork with release updates)."""
        return await self.get("/api/system/update", {"check": "1"} if check else None)

    async def start_update(self, password: str) -> dict:
        return await self.post("/api/system/update", {"password": password})

    async def save_system(self, settings: dict) -> dict:
        return await self.put("/api/system", settings)

    async def set_variable(self, key: str, value: str, desc: str | None = None,
                           create: bool = False) -> dict:
        body: dict = {"value": value, "create": create}
        if desc is not None:
            body["desc"] = desc
        return await self.put(f"/api/variables/{key}", body)

    async def delete_variable(self, key: str) -> dict:
        return await self.delete(f"/api/variables/{key}")

    async def prompts(self) -> list[dict]:
        return (await self.get("/api/prompts", ttl=2))["prompts"]

    async def prompt(self, pid: str) -> dict:
        return await self.get(f"/api/prompts/{pid}")

    async def save_prompt(self, pid: str, text: str) -> dict:
        return await self.put(f"/api/prompts/{pid}", {"text": text})

    async def reset_prompt(self, pid: str) -> dict:
        return await self.post(f"/api/prompts/{pid}/reset")

    # ------------------------------------------------------------------ knowledgebase
    KB_HDR = {"X-KB-UI": "1", "Accept": "application/json"}

    async def kb(self, method: str, path: str, body: Any = None, params: dict | None = None,
                 headers: dict | None = None, ttl: float = 0) -> Any:
        h = {**self.KB_HDR, **(headers or {})}
        if method == "GET":
            return await self.get("/kb/api/" + path, params=params, headers=h, ttl=ttl)
        return await self.request(method, "/kb/api/" + path, params=params, headers=h,
                                  json_body=body)

    async def kb_tree(self, prefix: str = "", ttl: float = 2) -> dict:
        return await self.kb("GET", "tree", params={"prefix": prefix} if prefix else None,
                             ttl=ttl)

    async def kb_doc(self, path: str, rev: str = "") -> dict:
        params = {"meta": 1}
        if rev:
            params["rev"] = rev
        return await self.kb("GET", "doc/" + q(path), params=params)

    async def kb_write(self, path: str, content: str, base: str | None = None,
                       message: str | None = None) -> dict:
        body: dict = {"content": content}
        if base:
            body["base"] = base
        if message:
            body["message"] = message
        return await self.kb("PUT", "doc/" + q(path), body)

    async def kb_delete(self, path: str, base: str | None = None) -> dict:
        return await self.kb("DELETE", "doc/" + q(path),
                             headers={"If-Match": f'"{base}"'} if base else None)

    async def kb_move(self, src: str, dst: str) -> dict:
        return await self.kb("POST", "move", {"from": src, "to": dst})

    async def kb_search(self, words: str, prefix: str = "", limit: int = 20) -> list[dict]:
        params: dict = {"q": words, "limit": limit}
        if prefix:
            params["prefix"] = prefix
        return (await self.kb("GET", "search", params=params))["results"]

    async def kb_recent(self, limit: int = 30) -> list[dict]:
        return (await self.kb("GET", "recent", params={"limit": limit}))["changes"]

    async def kb_history(self, path: str) -> list[dict]:
        return (await self.kb("GET", "history/" + q(path)))["history"]

    async def kb_links(self, path: str) -> dict:
        return await self.kb("GET", "links/" + q(path))

    async def kb_access(self) -> list[dict]:
        return (await self.kb("GET", "access"))["projects"]

    async def kb_access_set(self, slug: str, rotate: bool = False,
                            can_write_shared: bool | None = None) -> dict:
        body: dict = {"slug": slug}
        if rotate:
            body["rotate"] = True
        if can_write_shared is not None:
            body["can_write_shared"] = can_write_shared
        return await self.kb("POST", "access", body)

    async def kb_whoami(self) -> dict:
        return await self.kb("GET", "whoami", ttl=60)
