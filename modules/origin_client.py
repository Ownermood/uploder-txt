import base64
import html as html_lib
import http.cookiejar
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Optional
from Crypto.Cipher import AES

try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:
    requests = None  # type: ignore
    HTTPAdapter = None  # type: ignore

ALLOWED_QUALITIES: tuple[str, ...] = ("360p", "480p", "720p", "1080p")
DEFAULT_QUALITY: str = os.getenv("DEFAULT_QUALITY", "480p").strip() or "480p"
DEFAULT_COURSE_ID: str = os.getenv("ORIGIN_COURSE_ID", "69479521f7af6805fa241228").strip()
DOWNLOAD_WORKERS: int = max(8, int(os.getenv("DOWNLOAD_WORKERS", "48") or "48"))
CATALOG_WORKERS: int = max(8, int(os.getenv("CATALOG_WORKERS", "24") or "24"))


def is_valid_image(path: Optional[str]) -> bool:
    if not path or not os.path.isfile(path):
        return False
    try:
        with open(path, "rb") as f:
            hdr = f.read(16)
        if len(hdr) < 12:
            return False
        if hdr.startswith(b"\xff\xd8\xff"):
            return True
        if hdr.startswith(b"\x89PNG\r\n\x1a\n"):
            return True
        if hdr[:4] == b"RIFF" and hdr[8:12] == b"WEBP":
            return True
    except OSError:
        return False
    return False


def download_valid_thumbnail(url: str, dest_path: str, opener: Any = None) -> Optional[str]:
    if not url or not isinstance(url, str) or not url.strip().startswith(("http://", "https://")):
        return None
    try:
        clean_url = url.strip()
        if opener is not None and hasattr(opener, "get"):
            resp = opener.get(clean_url, timeout=15)
            resp.raise_for_status()
            raw = resp.content
        elif opener is not None:
            raw = opener.open(clean_url, timeout=15).read()
        else:
            req = urllib.request.Request(clean_url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=15).read()
        if not raw or len(raw) < 100:
            return None
        with open(dest_path, "wb") as f:
            f.write(raw)
        if is_valid_image(dest_path):
            return dest_path
        try:
            os.remove(dest_path)
        except OSError:
            pass
    except Exception:
        pass
    return None

BASE = "https://www.origincoaching.co.in"


class UnsupportedStreamError(RuntimeError):
    """Stream uses a key format this bot does not handle; no point trying fallbacks."""


USER_AGENT = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"
AUDIO_VARIANT = "hls_audio_.m3u8"
HEX24_RE = re.compile(r"^[0-9a-fA-F]{24}$")

QUALITY_TO_PLAYLIST: dict[str, list[str]] = {
    "360p": ["hls_360k_.m3u8", "hls_400k_.m3u8", "hls_500k_.m3u8", "hls_1M_.m3u8"],
    "480p": ["hls_1M_.m3u8", "hls_800k_.m3u8", "hls_720p_.m3u8", "hls_500k_.m3u8"],
    "720p": ["hls_1500k_.m3u8", "hls_2M_.m3u8", "hls_1M_.m3u8"],
    "1080p": ["hls_2500k_.m3u8", "hls_3M_.m3u8", "hls_1M_.m3u8"],
}

_SECTION_CONTAINER_KEYS = (
    "sections",
    "topics",
    "chapters",
    "subjects",
    "modules",
    "units",
    "folders",
    "groups",
)
_ITEM_CONTAINER_KEYS = (
    "lectures",
    "lessons",
    "videos",
    "contents",
    "items",
    "data",
    "children",
    "list",
    "records",
    "curriculum",
    "outline",
)
_ALL_CONTAINER_KEYS = _SECTION_CONTAINER_KEYS + _ITEM_CONTAINER_KEYS
_NON_COURSE_TYPES = {"video", "lesson", "lecture", "pdf", "quiz", "test", "assignment", "note", "user", "comment"}
_GENERIC_TITLES = {"login", "sign in", "course", "courses", "home", "dashboard", "origin coaching", "my courses"}


class OriginClient:
    """Fast pooled Graphy/Spayee session client (Origin Coaching & any custom Graphy domain)."""

    def __init__(
        self,
        email: str,
        password: str,
        course_id: Optional[str] = None,
        base_url: str = BASE,
    ):
        self.email = email.strip()
        self.password = password
        self.course_id = (course_id or "").strip().lower()
        clean_base = (base_url or BASE).strip().rstrip("/")
        if not clean_base.startswith(("http://", "https://")):
            clean_base = f"https://{clean_base}"
        self.base_url = clean_base
        self._auth_lock = threading.RLock()
        self._apk_key_cache: dict[str, bytes] = {}
        self._last_auth = 0.0
        self._tl = threading.local()
        self.opener: Any = self._authenticate()
        self.auth_token = self._fetch_auth_token()
        if self.course_id:
            try:
                self._get_apk_key(self.course_id)
            except Exception:
                pass

    def _authenticate(self) -> Any:
        if not self.email or not self.password:
            raise ValueError("Email and password are required.")
        with self._auth_lock:
            referer_id = self.course_id or (DEFAULT_COURSE_ID if self.base_url == BASE else "")
            referer = f"{self.base_url}/s/courses/{referer_id}/take" if referer_id else f"{self.base_url}/t/u/myprofile"
            ua = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"

            if requests is not None:
                sess = requests.Session()
                adapter = HTTPAdapter(pool_connections=128, pool_maxsize=128, max_retries=0)
                sess.mount("https://", adapter)
                sess.mount("http://", adapter)
                sess.headers.update({"User-Agent": ua, "Referer": referer})
                first = sess.get(f"{self.base_url}/t/public/login?v3&type=phoneOtp&url=", timeout=20)
                self._adopt_site_host(getattr(first, "url", "") or "")
                resp = sess.post(
                    f"{self.base_url}/s/authenticate",
                    data={
                        "email": self.email,
                        "password": self.password,
                        "age": "",
                        "url": "/t/u/myprofile",
                    },
                    timeout=20,
                )
                final_url = (resp.url or "").lower()
                body_text = resp.text or ""
                has_cookies = bool(sess.cookies)
                client_obj: Any = sess
            else:
                cj = http.cookiejar.CookieJar()
                op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
                op.addheaders = [("User-Agent", ua), ("Referer", referer)]
                first_obj = op.open(f"{self.base_url}/t/public/login?v3&type=phoneOtp&url=", timeout=20)
                first_obj.read()
                self._adopt_site_host(getattr(first_obj, "geturl", lambda: "")() or "")
                resp_obj = op.open(
                    urllib.request.Request(
                        f"{self.base_url}/s/authenticate",
                        data=urllib.parse.urlencode(
                            {
                                "email": self.email,
                                "password": self.password,
                                "age": "",
                                "url": "/t/u/myprofile",
                            }
                        ).encode("utf-8"),
                        method="POST",
                    ),
                    timeout=20,
                )
                final_url = (getattr(resp_obj, "geturl", lambda: "")() or "").lower()
                body_text = resp_obj.read().decode("utf-8", "ignore")
                has_cookies = bool(cj)
                client_obj = op

            lower_body = body_text.lower()
            if not body_text and not has_cookies:
                raise RuntimeError("Authentication failed. Please check your email and password.")
            try:
                parsed = json.loads(body_text)
                if isinstance(parsed, dict):
                    err = parsed.get("error") or parsed.get("message")
                    if parsed.get("success") is False or (isinstance(err, str) and any(
                        w in err.lower() for w in ("invalid", "incorrect", "wrong", "failed", "unauthorized")
                    )):
                        raise RuntimeError(f"Authentication failed: {err}")
            except RuntimeError:
                raise
            except Exception:
                pass

            if "/public/login" in final_url and any(
                w in lower_body for w in ("invalid email", "invalid password", "incorrect password", "wrong credentials")
            ):
                raise RuntimeError("Invalid email or password.")

            # The site answers a wrong password with its login page, not an error,
            # so ask for the profile page: a signed-out session is sent back to login.
            if self._lands_on_login(client_obj, f"{self.base_url}/t/u/myprofile"):
                raise RuntimeError("Login rejected by the site: wrong email or password.")

            self._last_auth = time.time()
            return client_obj

    @staticmethod
    def _is_login_url(url: str) -> bool:
        return "/public/login" in (url or "").lower()

    def _adopt_site_host(self, final_url: str) -> None:
        """Use the host the site redirected to (example.com -> www.example.com).

        A POST sent to the old host is redirected as a GET and the login is lost."""
        parsed = urllib.parse.urlparse(final_url or "")
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return
        cur = urllib.parse.urlparse(self.base_url)
        bare = lambda host: (host or "").lower().removeprefix("www.")
        if bare(parsed.netloc) != bare(cur.netloc):
            return  # only follow www / https changes on the same site
        new_base = f"{parsed.scheme}://{parsed.netloc}"
        if new_base.lower() != self.base_url.lower():
            self.base_url = new_base

    def _lands_on_login(self, client_obj: Any, url: str) -> bool:
        try:
            if hasattr(client_obj, "get"):
                final_url = client_obj.get(url, timeout=20).url or ""
            else:
                r = client_obj.open(url, timeout=20)
                r.read()
                final_url = r.geturl() or ""
        except Exception:
            return False  # network trouble is not proof of a wrong password
        return self._is_login_url(final_url)

    def _http_get_once(self, url: str, headers: Optional[dict[str, str]], timeout: int) -> tuple[bytes, str]:
        op = self.opener
        if hasattr(op, "get"):
            resp = op.get(url, headers=headers or {}, timeout=timeout)
            resp.raise_for_status()
            return resp.content, (resp.url or "")
        req = urllib.request.Request(url, headers=headers or {})
        r = op.open(req, timeout=timeout)
        return r.read(), (r.geturl() or "")

    def _http_get_bytes(self, url: str, headers: Optional[dict[str, str]] = None, timeout: int = 20) -> bytes:
        body, final_url = self._http_get_once(url, headers, timeout)
        # Session expired: the site sends us to its login page. Sign in again once and retry.
        if self._is_login_url(final_url) and not self._is_login_url(url) and not getattr(self._tl, "busy", False):
            self._tl.busy = True
            try:
                with self._auth_lock:
                    if time.time() - self._last_auth > 30:  # other threads may have just done it
                        self._reauthenticate()
                body, final_url = self._http_get_once(url, headers, timeout)
            finally:
                self._tl.busy = False
            if self._is_login_url(final_url):
                raise RuntimeError("Origin session expired and login again failed. Please login again.")
        return body

    def _reauthenticate(self) -> None:
        with self._auth_lock:
            self.opener = self._authenticate()
            self.auth_token = self._fetch_auth_token()

    def fetch_bytes(
        self,
        url: str,
        headers: Optional[dict[str, str]] = None,
        retries: int = 4,
        timeout: int = 25,
    ) -> bytes:
        last_err: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            try:
                return self._http_get_bytes(url, headers=headers, timeout=timeout)
            except Exception as e:
                last_err = e
                if attempt < retries:
                    time.sleep(min(1.0 * attempt, 5.0))
                    if attempt == 2:
                        try:
                            self._reauthenticate()
                        except Exception:
                            pass
        assert last_err is not None
        raise last_err

    def _get_apk_key(self, target_course_id: str) -> bytes:
        cid = (target_course_id or self.course_id).strip().lower()
        if not cid:
            raise RuntimeError("No course selected.")
        with self._auth_lock:
            if cid in self._apk_key_cache:
                return self._apk_key_cache[cid]
        html_doc = self.fetch_bytes(f"{self.base_url}/s/courses/{cid}/take", retries=3, timeout=20).decode("utf-8", "ignore")
        m = re.search(r'apkId\s*=\s*["\']([0-9a-fA-F]+)["\']', html_doc)
        if not m:
            raise RuntimeError("Unable to verify course access (apkId not found).")
        key = bytes.fromhex(m.group(1)[32:])
        with self._auth_lock:
            self._apk_key_cache[cid] = key
        return key

    def _fetch_auth_token(self) -> str:
        try:
            data = json.loads(
                self._http_get_bytes(f"{self.base_url}/s/microservice/token", timeout=15).decode("utf-8", "ignore")
            )
            return str(data.get("token", "") or "")
        except Exception:
            return ""

    def select_batch(self, new_course_id: str, batch_title: str = "") -> "OriginClient":
        cid = new_course_id.strip().lower()
        self.course_id = cid
        self._get_apk_key(cid)
        return self

    @staticmethod
    def _clean_title(raw: str) -> str:
        cleaned = re.sub(r"\s+", " ", (raw or "")).strip()
        cleaned = re.sub(r"\s*[-|–]\s*Origin Coaching.*$", "", cleaned, flags=re.IGNORECASE).strip()
        return cleaned

    def _extract_title_from_html(self, html_doc: str) -> str:
        for pattern in (
            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
            r'<h1[^>]*>([^<]+)</h1>',
            r'<title[^>]*>([^<]+)</title>',
        ):
            m = re.search(pattern, html_doc, re.IGNORECASE)
            if m:
                cleaned = self._clean_title(m.group(1))
                if cleaned and cleaned.lower() not in _GENERIC_TITLES:
                    return cleaned
        return ""

    def _extract_thumb_from_html(self, html_doc: str) -> str:
        for pattern in (
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'(https?://[^"\'\s>]+\.(?:jpg|jpeg|png|webp))',
        ):
            m = re.search(pattern, html_doc, re.IGNORECASE)
            if m:
                url = m.group(1).strip()
                if url.startswith("http://") or url.startswith("https://"):
                    return url
        return ""

    @staticmethod
    def _extract_embedded_json_objects(html_doc: str) -> list[Any]:
        """Extract JSON payloads embedded in script tags (e.g. __NEXT_DATA__, inline JS state)."""
        found: list[Any] = []
        # 1. JSON script tags like <script id="__NEXT_DATA__" type="application/json">...</script>
        for m in re.finditer(
            r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>',
            html_doc,
            re.IGNORECASE | re.DOTALL,
        ):
            blob = m.group(1).strip()
            if blob:
                try:
                    found.append(json.loads(blob))
                except Exception:
                    pass
        # 2. JS assignments like window.__INITIAL_STATE__ = {...}; or courseData = {...};
        for m in re.finditer(
            r'(?:window\.__[A-Z0-9_]+__|(?:course|batch|outline|curriculum|sections|chapters)[A-Za-z0-9_]*)\s*=\s*(\{.*?\}|\[.*?\])\s*;',
            html_doc,
            re.DOTALL,
        ):
            blob = m.group(1).strip()
            if len(blob) >= 20:
                try:
                    found.append(json.loads(blob))
                except Exception:
                    pass
        return found

    def _merge_batch_entry(
        self,
        batch_map: dict[str, dict[str, Any]],
        order: list[str],
        cid: str,
        title: str = "",
        thumb: str = "",
    ) -> None:
        norm_id = (cid or "").strip().lower()
        if not HEX24_RE.fullmatch(norm_id):
            return
        clean_t = self._clean_title(title)
        if clean_t.lower() in _GENERIC_TITLES:
            clean_t = ""
        clean_thumb = thumb.strip() if isinstance(thumb, str) and thumb.strip().startswith(("http://", "https://")) else ""

        if norm_id not in batch_map:
            order.append(norm_id)
            batch_map[norm_id] = {"id": norm_id, "title": clean_t, "thumbnail": clean_thumb}
        else:
            existing = batch_map[norm_id]
            if clean_t and (not existing["title"] or len(clean_t) > len(existing["title"])):
                existing["title"] = clean_t
            if clean_thumb and not existing["thumbnail"]:
                existing["thumbnail"] = clean_thumb

    def _collect_batches_from_json(
        self,
        obj: Any,
        batch_map: dict[str, dict[str, Any]],
        order: list[str],
        in_course_list: bool = False,
    ) -> None:
        if isinstance(obj, dict):
            obj_type = str(obj.get("type") or obj.get("contentType") or obj.get("itemType") or "").strip().lower()
            is_non_course = obj_type in _NON_COURSE_TYPES or "spayee:streamUrl" in obj

            # Direct course/batch ID keys (including nested spayee:resource from /s/mycourses/get)
            sp_res = obj.get("spayee:resource") if isinstance(obj.get("spayee:resource"), dict) else {}
            explicit_cid = obj.get("courseId") or obj.get("batchId")
            generic_cid = obj.get("id") or obj.get("_id")
            title = (
                obj.get("courseTitle")
                or obj.get("batchName")
                or obj.get("courseName")
                or obj.get("title")
                or obj.get("name")
                or sp_res.get("spayee:title")
                or sp_res.get("title")
                or ""
            )
            thumb = (
                obj.get("thumbnail")
                or obj.get("image")
                or obj.get("coverImage")
                or obj.get("courseImage")
                or obj.get("poster")
                or ""
            )
            if isinstance(thumb, dict):
                thumb = thumb.get("url") or thumb.get("src") or ""
            if not thumb and isinstance(generic_cid, str) and HEX24_RE.fullmatch(generic_cid.strip()):
                cv = obj.get("coverVersion") or sp_res.get("spayee:coverVersion")
                if cv is not None:
                    cid_l = generic_cid.strip().lower()
                    thumb = f"https://d502jbuhuh9wk.cloudfront.net/courses/{cid_l}/{cid_l}_scaled_cover.jpg?v={cv}"

            if not is_non_course:
                if isinstance(explicit_cid, str) and HEX24_RE.fullmatch(explicit_cid.strip()):
                    self._merge_batch_entry(batch_map, order, explicit_cid, str(title or ""), str(thumb or ""))
                elif isinstance(generic_cid, str) and HEX24_RE.fullmatch(generic_cid.strip()):
                    has_course_hint = in_course_list or bool(sp_res) or any(
                        k in obj
                        for k in (
                            "courseTitle",
                            "batchName",
                            "courseName",
                            "enrolledAt",
                            "expiryDate",
                            "validity",
                            "price",
                            "spayee:course",
                            "spayee:resource",
                            "sections",
                            "chapters",
                            "subjects",
                            "modules",
                            "course",
                            "coverVersion",
                        )
                    )
                    if has_course_hint and isinstance(title, str) and title.strip():
                        self._merge_batch_entry(batch_map, order, generic_cid, title, str(thumb or ""))

            for k, v in obj.items():
                if isinstance(v, (dict, list)):
                    child_is_course_list = in_course_list or any(
                        tok in str(k).lower() for tok in ("course", "batch", "enrolled", "subscription", "purchase", "data", "items")
                    )
                    self._collect_batches_from_json(v, batch_map, order, in_course_list=child_is_course_list)
        elif isinstance(obj, list):
            for item in obj:
                self._collect_batches_from_json(item, batch_map, order, in_course_list=in_course_list)

    def _find_package_subcourses(self, cid: str) -> list[dict[str, str]]:
        """Discover bundled sub-courses if cid is a Spayee/Graphy combo package."""
        cid = (cid or "").strip().lower()
        if not HEX24_RE.fullmatch(cid):
            return []
        sub_list: list[dict[str, str]] = []
        seen: set[str] = {cid}
        try:
            landing_url = f"{self.base_url}/courses/course-{cid}"
            html_doc = self.fetch_bytes(landing_url, retries=2, timeout=10).decode("utf-8", "ignore")
        except Exception:
            return []

        # 1. Match showCourseDefaultCover(this, '<id>') and card title in package listing
        for m in re.finditer(r"""showCourseDefaultCover\(this,\s*['"]([0-9a-fA-F]{24})['"]\)""", html_doc):
            sub_id = m.group(1).lower()
            if sub_id not in seen:
                seen.add(sub_id)
                chunk = html_doc[m.start():m.start() + 700]
                tm = re.search(r"""<span class=['"]text-dark['"]>([^<]+)</span>""", chunk)
                title = self._clean_title(tm.group(1)) if tm else ""
                thumb_m = re.search(r"""(https?://[^"'\s>]+\.(?:jpg|jpeg|png|webp))""", chunk)
                thumb = thumb_m.group(1) if thumb_m else f"https://d502jbuhuh9wk.cloudfront.net/courses/{sub_id}/{sub_id}_scaled_cover.jpg"
                sub_list.append({"id": sub_id, "title": title, "thumbnail": thumb})

        # 2. Match courses/<id>/<id>_scaled_cover
        for m in re.finditer(r"""courses/([0-9a-fA-F]{24})/([0-9a-fA-F]{24})_scaled_cover""", html_doc):
            sub_id = m.group(1).lower()
            if sub_id not in seen:
                seen.add(sub_id)
                chunk = html_doc[max(0, m.start() - 300):m.start() + 700]
                tm = re.search(r"""<span class=['"]text-dark['"]>([^<]+)</span>""", chunk)
                title = self._clean_title(tm.group(1)) if tm else ""
                thumb = f"https://d502jbuhuh9wk.cloudfront.net/courses/{sub_id}/{sub_id}_scaled_cover.jpg"
                sub_list.append({"id": sub_id, "title": title, "thumbnail": thumb})

        return sub_list

    def discover_batches(self) -> list[dict[str, Any]]:
        batch_map: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        headers: dict[str, str] = {
            "Accept": "application/json, text/html, */*",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.auth_token:
            headers["Authorization"] = self.auth_token
            headers["x-app-auth-token"] = self.auth_token
            headers["auth-token"] = self.auth_token

        # Priority 1: Real Graphy Learner Library API (exact params from chunk 56411 getCoursesOfUser)
        enrolled_endpoints = [
            f"{self.base_url}/s/mycourses/get?skip=0&limit=50&queryData=%7B%7D&isVerticalFilters=false&categoryLevel=0&archived=false",
            f"{self.base_url}/s/mycourses/get?skip=0&limit=50&queryData=%7B%7D&isVerticalFilters=false&categoryLevel=0&archived=true",
            f"{self.base_url}/s/mycourses/get?skip=0&limit=50&queryData=%7B%7D&isVerticalFilters=false&categoryLevel=0",
            f"{self.base_url}/s/mycourses?type=active",
            f"{self.base_url}/s/mycourses",
            f"{self.base_url}/t/api/mycourses?type=active",
            f"{self.base_url}/t/api/mycourses?type=archived",
            f"{self.base_url}/s/myprofile",
            f"{self.base_url}/s/courses/enrolled",
        ]

        # Also keep active course_id and Origin DEFAULT_COURSE_ID as guaranteed fallbacks
        if self.course_id:
            self._merge_batch_entry(batch_map, order, self.course_id)
        if self.base_url == BASE and DEFAULT_COURSE_ID:
            self._merge_batch_entry(batch_map, order, DEFAULT_COURSE_ID)

        def _fetch_ep(ep: str) -> tuple[str, str]:
            try:
                raw = self._http_get_bytes(ep, headers=headers, timeout=10).decode("utf-8", "ignore")
                return ep, raw
            except Exception:
                return ep, ""

        with ThreadPoolExecutor(max_workers=min(10, len(enrolled_endpoints))) as pool:
            ep_results = list(pool.map(_fetch_ep, enrolled_endpoints))

        for ep, raw in ep_results:
            if not raw:
                continue
            is_course_ep = any(tok in ep.lower() for tok in ("course", "batch", "enrolled", "myprofile"))
            parsed_json = None
            try:
                parsed_json = json.loads(raw)
            except Exception:
                parsed_json = None

            if parsed_json is not None:
                self._collect_batches_from_json(parsed_json, batch_map, order, in_course_list=is_course_ep)
            else:
                for embedded in self._extract_embedded_json_objects(raw):
                    self._collect_batches_from_json(embedded, batch_map, order, in_course_list=is_course_ep)
                for pattern in (
                    r"/courses/([0-9a-fA-F]{24})",
                    r'data-course-?id=["\']([0-9a-fA-F]{24})["\']',
                    r'"(?:courseId|batchId)"\s*:\s*"([0-9a-fA-F]{24})"',
                ):
                    for cid in re.findall(pattern, raw, re.IGNORECASE):
                        self._merge_batch_entry(batch_map, order, cid)

        # Discover sub-courses for candidate packages (e.g. Conquerors + CIMP bundle)
        initial_check = list(order[:40])
        for cand_id in initial_check:
            for sub in self._find_package_subcourses(cand_id):
                self._merge_batch_entry(batch_map, order, sub["id"], sub["title"], sub["thumbnail"])

        candidates = [batch_map[cid] for cid in order[:100]]

        # Strictly verify each candidate via /s/courses/{cid}/take over pooled Keep-Alive HTTPS
        def _verify_and_enrich(item: dict[str, Any]) -> Optional[dict[str, Any]]:
            cid = item["id"]
            title = item.get("title") or ""
            thumb = item.get("thumbnail") or ""
            try:
                page = self._http_get_bytes(f"{self.base_url}/s/courses/{cid}/take", headers=headers, timeout=10).decode("utf-8", "ignore")
            except Exception:
                return None

            m = re.search(r'apkId\s*=\s*["\']([0-9a-fA-F]+)["\']', page)
            if not m:
                return None

            with self._auth_lock:
                self._apk_key_cache[cid] = bytes.fromhex(m.group(1)[32:])

            page_title = self._extract_title_from_html(page)
            if page_title and "access denied" in page_title.lower():
                return None
            if title and "access denied" in title.lower():
                title = ""

            final_title = title or page_title
            final_thumb = thumb or self._extract_thumb_from_html(page)
            return {"id": cid, "title": final_title, "thumbnail": final_thumb}

        enriched: list[dict[str, Any]] = []
        if candidates:
            with ThreadPoolExecutor(max_workers=min(16, len(candidates))) as pool:
                for idx, res in enumerate(pool.map(_verify_and_enrich, candidates), start=1):
                    if not res:
                        continue
                    if not res["title"]:
                        res["title"] = f"Enrolled Batch {idx}"
                    enriched.append(res)

        if enriched and (not self.course_id or all(b["id"] != self.course_id for b in enriched)):
            self.course_id = enriched[0]["id"]

        return enriched

    def _walk_structure(
        self,
        obj: Any,
        cur_subject: str,
        cur_section: str,
        meta_map: dict[str, dict[str, str]],
        ordered_ids: list[str],
        batch_holder: dict[str, str],
    ) -> None:
        if isinstance(obj, dict):
            if not batch_holder.get("name"):
                bname = obj.get("courseTitle") or obj.get("batchName") or obj.get("courseName")
                if isinstance(bname, str) and bname.strip():
                    batch_holder["name"] = self._clean_title(bname)

            subj = obj.get("subjectName") or obj.get("subject") or ""
            if isinstance(subj, dict):
                subj = subj.get("title") or subj.get("name") or ""
            next_subj = str(subj).strip() or cur_subject

            sec = (
                obj.get("sectionName")
                or obj.get("chapterName")
                or obj.get("moduleName")
                or obj.get("topicName")
                or obj.get("folderName")
                or obj.get("unitName")
                or obj.get("section")
                or obj.get("chapter")
                or obj.get("module")
                or ""
            )
            if isinstance(sec, dict):
                sec = sec.get("title") or sec.get("name") or ""
            next_sec = str(sec).strip() or cur_section

            # Detect container nodes like {"title": "Polity", "items": [...]} or {"name": "Unit 1", "lectures": [...]}
            has_child_container = any(
                isinstance(obj.get(k), list) and len(obj.get(k)) > 0
                for k in _ALL_CONTAINER_KEYS
            )
            own_title = obj.get("title") or obj.get("name") or obj.get("heading") or obj.get("label") or ""
            own_title_str = str(own_title).strip() if isinstance(own_title, str) else ""

            child_sec = next_sec
            if has_child_container and own_title_str and own_title_str.lower() not in _GENERIC_TITLES:
                # If this dict is a section/chapter/subject/topic container, propagate its name to children
                if not next_subj and any(k in obj for k in ("sections", "chapters", "modules", "topics")):
                    next_subj = own_title_str
                else:
                    child_sec = own_title_str

            # Register leaf/item metadata if this dict holds a 24-hex ID (and isn't purely a container)
            if not has_child_container or any(k in obj for k in ("videoId", "streamUrl", "spayee:streamUrl", "spayee:resource")):
                for key in ("videoId", "lectureId", "contentId", "itemId", "id", "_id"):
                    val = obj.get(key)
                    if isinstance(val, str) and HEX24_RE.fullmatch(val.strip()):
                        vid = val.strip().lower()
                        if vid == self.course_id:
                            continue
                        if vid not in ordered_ids:
                            ordered_ids.append(vid)
                        entry = meta_map.setdefault(vid, {})
                        if next_subj and not entry.get("subject"):
                            entry["subject"] = next_subj
                        effective_sec = next_sec or (
                            f"{next_subj} - {child_sec}" if (next_subj and child_sec and next_subj != child_sec) else child_sec
                        )
                        if effective_sec and not entry.get("section"):
                            entry["section"] = effective_sec
                        title = obj.get("lectureTitle") or obj.get("title") or obj.get("name")
                        if isinstance(title, str) and title.strip() and not entry.get("title"):
                            entry["title"] = title.strip()
                        topic = obj.get("topic") or obj.get("subTitle") or obj.get("description") or title
                        if isinstance(topic, str) and topic.strip() and not entry.get("topic"):
                            entry["topic"] = topic.strip()[:140]
                        dur = obj.get("durationFormatted") or obj.get("duration") or obj.get("length") or ""
                        if dur and not entry.get("duration"):
                            entry["duration"] = str(dur).strip()
                        thumb = obj.get("thumbnail") or obj.get("thumb") or obj.get("poster") or obj.get("image") or ""
                        if isinstance(thumb, dict):
                            thumb = thumb.get("url") or thumb.get("src") or ""
                        if isinstance(thumb, str) and thumb.strip() and not entry.get("thumbnail"):
                            entry["thumbnail"] = thumb.strip()
                        break

            # Traverse children in deterministic order (named container keys first, then remaining keys)
            visited_keys: set[str] = set()
            for ck in _ALL_CONTAINER_KEYS:
                if ck in obj and isinstance(obj[ck], (dict, list)):
                    visited_keys.add(ck)
                    self._walk_structure(obj[ck], next_subj, child_sec, meta_map, ordered_ids, batch_holder)
            for k, v in obj.items():
                if k not in visited_keys and isinstance(v, (dict, list)):
                    self._walk_structure(v, next_subj, child_sec, meta_map, ordered_ids, batch_holder)
        elif isinstance(obj, list):
            for item in obj:
                self._walk_structure(item, cur_subject, cur_section, meta_map, ordered_ids, batch_holder)

    @staticmethod
    def _parse_jdata(encoded: str) -> str:
        """Decrypt Graphy/Spayee parseJData(a, true) AES-128-CBC payload (iv=[:32], key=[-32:], b64=middle)."""
        s = (encoded or "").strip()
        if len(s) <= 64:
            return s
        iv = bytes.fromhex(s[:32])
        key = bytes.fromhex(s[-32:])
        ct = base64.b64decode(s[32:-32])
        raw = AES.new(key, AES.MODE_CBC, iv).decrypt(ct)
        return OriginClient._unpad_pkcs7(raw).decode("utf-8", "ignore")

    @staticmethod
    def _dom_item_title(tag: str, chunk: str) -> str:
        """Best-effort title for one Graphy/Spayee courseItem DOM node."""
        def _clean(raw: str) -> str:
            txt = re.sub(r"<[^>]+>", " ", raw or "")
            return html_lib.unescape(re.sub(r"\s+", " ", txt)).strip()

        junk = {"", "video", "pdf", "lecture", "untitled", "label", "liveclass", "play", "locked", "new"}
        dur_re = re.compile(r"^\(?\d{1,2}(:\d{2}){1,2}\)?$|^\d+\s*(min|mins|sec|hr|hrs)$", re.I)

        def _ok(t: str) -> bool:
            return bool(t) and t.lower() not in junk and not dur_re.match(t) and len(t) <= 300

        # 1. attributes on the item tag itself
        for attr in ("data-title", "data-name", "title", "aria-label", "data-label"):
            m = re.search(attr + r"""\s*=\s*(["'])(.*?)\1""", tag, re.I | re.S)
            if m and _ok(_clean(m.group(2))):
                return _clean(m.group(2))
        # 2. any element whose class mentions title / name / heading
        for m in re.finditer(
            r"""<(\w+)[^>]*class=["'][^"']*(?:title|name|heading|label)[^"']*["'][^>]*>(.*?)</\1>""",
            chunk, re.I | re.S,
        ):
            t = _clean(m.group(2))
            if _ok(t):
                return t
        # 3. same attributes on inner elements (links / spans)
        for attr in ("data-title", "title", "aria-label"):
            m = re.search(attr + r"""\s*=\s*(["'])(.*?)\1""", chunk, re.I | re.S)
            if m and _ok(_clean(m.group(2))):
                return _clean(m.group(2))
        # 4. first meaningful visible text in the node
        body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", chunk, flags=re.I | re.S)
        for piece in re.split(r"<[^>]+>", body):
            t = html_lib.unescape(re.sub(r"\s+", " ", piece)).strip()
            if _ok(t) and len(t) >= 2:
                return t
        return ""

    @staticmethod
    def _parse_take_html_outline(
        html_doc: str,
        target_cid: str,
        batch_thumb: str = "",
    ) -> dict[str, list[dict[str, Any]]]:
        """Parse Graphy/Spayee /take HTML DOM for exact portal sections (label) & items (video/liveclass)."""
        token_re = re.compile(
            r"""<div\s+[^>]*class=["'][^"']*\b(courseItem|courseSubItem)\b[^"']*["'][^>]*>""",
            re.IGNORECASE | re.DOTALL,
        )
        matches = list(token_re.finditer(html_doc))
        if not matches:
            return {}

        sections: dict[str, list[dict[str, Any]]] = {}
        cur_section = "General Lectures"
        seen_ids: set[str] = set()
        sec_counts: dict[str, int] = {}

        for idx, m in enumerate(matches):
            tag = m.group(0)
            kind = m.group(1)
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(html_doc)
            chunk = html_doc[start : min(end, start + 2500)]

            id_m = re.search(r"""data-id=["']([^"']+)["']""", tag)
            type_m = re.search(r"""data-type=["']([^"']+)["']""", tag)
            if not id_m or not type_m:
                continue
            item_id = id_m.group(1).strip()
            item_type = type_m.group(1).strip().lower()

            title = OriginClient._dom_item_title(tag, chunk)

            if item_type == "label":
                if title:
                    cur_section = title
                continue

            if item_type not in ("video", "liveclass", "liveclassrecording", "pdf"):
                continue

            norm_id = item_id.lower()
            if not HEX24_RE.fullmatch(norm_id) or norm_id in seen_ids:
                continue
            seen_ids.add(norm_id)

            # top-level items (not inside a label/accordion) belong to "General Lectures"
            sec_name = cur_section if kind == "courseSubItem" else "General Lectures"
            sec_counts[sec_name] = sec_counts.get(sec_name, 0) + 1
            kind_word = "PDF" if item_type == "pdf" else "Lecture"
            final_title = title or f"{kind_word} {sec_counts[sec_name]}"
            sections.setdefault(sec_name, []).append(
                {
                    "id": norm_id,
                    "course_id": target_cid,
                    "item_type": item_type,
                    "title": final_title,
                    "topic": final_title,
                    "section": sec_name,
                    "duration": "",
                    "thumbnail": batch_thumb,
                    "stream_url": "",
                }
            )

        return sections

    def _fetch_item_stream_info(
        self,
        vid: str,
        target_cid: str,
        item_type: str = "video",
    ) -> tuple[dict[str, Any], str]:
        """Resolve Graphy/Spayee video, liveclass, or liveclassrecording to (info_dict, stream_url)."""
        req_headers: dict[str, str] = {
            "Accept": "application/json, */*",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.auth_token:
            req_headers["Authorization"] = self.auth_token
            req_headers["x-app-auth-token"] = self.auth_token
            req_headers["auth-token"] = self.auth_token

        def _extract_stream_from_info(info_dict: dict[str, Any]) -> str:
            res = info_dict.get("spayee:resource") if isinstance(info_dict.get("spayee:resource"), dict) else {}
            rtype = str(res.get("spayee:type") or "").strip().lower()
            harvest = str(res.get("spayee:harvestPath") or "").strip()
            surl = str(res.get("spayee:streamUrl") or "").strip()
            if rtype == "graphylivestream" and harvest:
                return harvest
            return surl or harvest

        itype = (item_type or "video").strip().lower()
        endpoints: list[str] = []

        if itype == "liveclass":
            try:
                raw_lc = self.fetch_bytes(
                    f"{self.base_url}/s/courses/{target_cid}/liveclasses/{vid}/get?chatToken=true",
                    headers=req_headers,
                    retries=2,
                    timeout=15,
                ).decode("utf-8", "ignore")
                lc_wrap = json.loads(raw_lc)
                lc_data = lc_wrap.get("data")
                if isinstance(lc_data, str) and len(lc_data) > 64:
                    lc_obj = json.loads(self._parse_jdata(lc_data))
                elif isinstance(lc_data, dict):
                    lc_obj = lc_data
                else:
                    lc_obj = lc_wrap
                lc_res = lc_obj.get("spayee:resource") if isinstance(lc_obj.get("spayee:resource"), dict) else {}
                rec_id = str(lc_res.get("spayee:recordingId") or "").strip()
                if rec_id:
                    endpoints.append(f"{self.base_url}/s/courses/{target_cid}/liveclasses/{vid}/videos/{rec_id}/get")
            except Exception:
                pass
            endpoints.append(f"{self.base_url}/s/courses/{target_cid}/liveclasses/{vid}/videos/{vid}/get")
            endpoints.append(f"{self.base_url}/s/courses/{target_cid}/videos/{vid}/get")
        elif itype == "liveclassrecording":
            try:
                raw_rec = self.fetch_bytes(
                    f"{self.base_url}/s/courses/{target_cid}/liveclassrecordings/{vid}/get",
                    headers=req_headers,
                    retries=2,
                    timeout=15,
                ).decode("utf-8", "ignore")
                rec_wrap = json.loads(raw_rec)
                rec_data = rec_wrap.get("data")
                rec_obj = json.loads(self._parse_jdata(rec_data)) if isinstance(rec_data, str) and len(rec_data) > 64 else rec_wrap
                lc_id = str((rec_obj.get("spayee:resource") or {}).get("spayee:liveclassId") or "").strip()
                if lc_id:
                    endpoints.append(f"{self.base_url}/s/courses/{target_cid}/liveclasses/{lc_id}/videos/{vid}/get")
            except Exception:
                pass
            endpoints.append(f"{self.base_url}/s/courses/{target_cid}/videos/{vid}/get")
        else:
            endpoints.append(f"{self.base_url}/s/courses/{target_cid}/videos/{vid}/get")
            endpoints.append(f"{self.base_url}/s/courses/{target_cid}/liveclasses/{vid}/videos/{vid}/get")

        last_info: dict[str, Any] = {}
        for ep in endpoints:
            try:
                raw = self.fetch_bytes(ep, headers=req_headers, retries=2, timeout=15).decode("utf-8", "ignore")
                info = json.loads(raw)
                if isinstance(info, dict):
                    last_info = info
                    surl = _extract_stream_from_info(info)
                    if surl:
                        return info, surl
            except Exception:
                continue

        return last_info, ""

    def _fetch_pdf_info(self, pdf_id: str, target_cid: str) -> tuple[str, str]:
        """Resolve Graphy/Spayee PDF item to (signed_pdf_url, optional_password)."""
        req_headers: dict[str, str] = {
            "Accept": "application/json, text/html, */*",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.auth_token:
            req_headers["Authorization"] = self.auth_token
            req_headers["x-app-auth-token"] = self.auth_token
            req_headers["auth-token"] = self.auth_token

        def _try_pdf_ep(ep: str) -> tuple[str, str]:
            try:
                raw = self.fetch_bytes(ep, headers=req_headers, retries=3, timeout=15)
                if raw.startswith(b"%PDF"):
                    return ep, ""
                data = json.loads(raw.decode("utf-8", "ignore"))
                if isinstance(data, dict):
                    res = data.get("spayee:resource") if isinstance(data.get("spayee:resource"), dict) else {}
                    pdf_url = str(
                        data.get("url")
                        or data.get("pdfUrl")
                        or data.get("fileUrl")
                        or res.get("url")
                        or res.get("spayee:url")
                        or ""
                    ).strip()
                    pdf_pass = ""
                    if isinstance(data.get("p"), str) and len(data["p"]) > 64:
                        try:
                            pdf_pass = self._parse_jdata(data["p"])
                        except Exception:
                            pdf_pass = ""
                    if pdf_url:
                        return pdf_url, pdf_pass
            except Exception:
                pass
            return "", ""

        # Fast path: single tiny JSON call (avoids downloading 30 KB viewer HTML for every PDF)
        direct_ep = f"{self.base_url}/s/courses/{target_cid}/pdfs/{pdf_id}/url"
        purl, ppass = _try_pdf_ep(direct_ep)
        if purl:
            return purl, ppass

        # Fallback: inspect /pdfs/{id}/get HTML for custom pdfUrl, then /download
        fallback_eps: list[str] = []
        try:
            viewer_html = self.fetch_bytes(
                f"{self.base_url}/s/courses/{target_cid}/pdfs/{pdf_id}/get",
                headers=req_headers,
                retries=2,
                timeout=12,
            ).decode("utf-8", "ignore")
            m = re.search(r"""pdfUrl\s*=\s*ctx\s*\+\s*["']([^"']+)["']""", viewer_html)
            if m:
                rel = m.group(1)
                full_ep = f"{self.base_url}/s{rel}" if not rel.startswith("/s/") else f"{self.base_url}{rel}"
                if full_ep != direct_ep:
                    fallback_eps.append(full_ep)
        except Exception:
            pass
        fallback_eps.append(f"{self.base_url}/s/courses/{target_cid}/pdfs/{pdf_id}/download")

        for ep in fallback_eps:
            purl, ppass = _try_pdf_ep(ep)
            if purl:
                return purl, ppass

        return "", ""

    def prepare_pdf_media(
        self,
        pdf_id: str,
        work_dir: str,
        title_hint: Optional[str] = None,
        course_id: Optional[str] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict[str, Any]:
        """Download a Graphy/Spayee PDF item cleanly into work_dir."""
        pdf_id = (pdf_id or "").strip().lower()
        target_cid = (course_id or self.course_id or "").strip().lower()
        if not target_cid:
            raise RuntimeError("Please select a batch first.")
        if cancel_check and cancel_check():
            raise RuntimeError("Cancelled by user.")

        os.makedirs(work_dir, exist_ok=True)
        title = (title_hint or "Notes").strip()
        if progress_cb:
            progress_cb(f"📄 Downloading PDF:\n{title}")

        pdf_url, pdf_pass = self._fetch_pdf_info(pdf_id, target_cid)
        if not pdf_url:
            raise RuntimeError("PDF download URL unavailable for this item.")

        raw_pdf = self.fetch_bytes(pdf_url, retries=3, timeout=30)
        if not raw_pdf:
            raise RuntimeError("Downloaded PDF file is empty.")

        safe_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", title).strip(" ._")[:80] or f"notes_{pdf_id[:8]}"
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"
        out_path = os.path.join(work_dir, safe_name)
        with open(out_path, "wb") as f:
            f.write(raw_pdf)

        # If PDF is password-protected, strip password automatically via qpdf or pure-Python pypdf!
        if pdf_pass:
            unlocked_path = os.path.join(work_dir, f"unlocked_{safe_name}")
            unlocked = False
            try:
                res = subprocess.run(
                    ["qpdf", f"--password={pdf_pass}", "--decrypt", out_path, unlocked_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=30,
                )
                if res.returncode == 0 and os.path.exists(unlocked_path) and os.path.getsize(unlocked_path) > 0:
                    os.replace(unlocked_path, out_path)
                    pdf_pass = ""
                    unlocked = True
            except Exception:
                pass
            if not unlocked:
                try:
                    from pypdf import PdfReader, PdfWriter  # type: ignore

                    reader = PdfReader(out_path)
                    if reader.is_encrypted:
                        reader.decrypt(pdf_pass)
                    writer = PdfWriter()
                    for pg in reader.pages:
                        writer.add_page(pg)
                    with open(unlocked_path, "wb") as uf:
                        writer.write(uf)
                    if os.path.exists(unlocked_path) and os.path.getsize(unlocked_path) > 0:
                        os.replace(unlocked_path, out_path)
                        pdf_pass = ""
                except Exception:
                    pass

        return {
            "file_path": out_path,
            "is_pdf": True,
            "title": title,
            "topic": title,
            "pdf_password": pdf_pass,
            "quality": "PDF",
        }

    def resolve_stream_urls_batch(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Populate stream_url concurrently with 2nd retry pass so rate-limited PDFs/lectures recover."""
        to_resolve = [it for it in items if not (it.get("stream_url") or "").strip()]
        if not to_resolve:
            return items

        def _resolve_one(it: dict[str, Any]) -> None:
            cid = it.get("course_id") or self.course_id
            vid = it.get("id") or ""
            itype = (it.get("item_type") or "video").strip().lower()
            if not cid or not vid:
                return
            try:
                if itype == "pdf":
                    purl, ppass = self._fetch_pdf_info(vid, cid)
                    if purl:
                        it["stream_url"] = purl
                    if ppass:
                        it["pdf_password"] = ppass
                else:
                    _, surl = self._fetch_item_stream_info(vid, cid, item_type=itype)
                    if surl:
                        it["stream_url"] = surl
            except Exception:
                pass

        # Pass 1: Moderate concurrency (10 workers) to avoid OpenResty 429 rate-limits
        with ThreadPoolExecutor(max_workers=min(10, len(to_resolve))) as pool:
            list(pool.map(_resolve_one, to_resolve))

        # Pass 2: Gentle retry (4 workers) for any items that failed due to transient rate-limit/timeout
        still_missing = [it for it in to_resolve if not (it.get("stream_url") or "").strip()]
        if still_missing:
            time.sleep(1.5)
            with ThreadPoolExecutor(max_workers=min(4, len(still_missing))) as pool:
                list(pool.map(_resolve_one, still_missing))

        return items

    def scan_catalog(self) -> dict[str, Any]:
        if not self.course_id:
            batches = self.discover_batches()
            if batches:
                self.course_id = batches[0]["id"]
            elif DEFAULT_COURSE_ID:
                self.course_id = DEFAULT_COURSE_ID.lower()
            else:
                raise RuntimeError("No course available for this account.")

        headers: dict[str, str] = {
            "Accept": "application/json, text/html, */*",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.auth_token:
            headers["Authorization"] = self.auth_token
            headers["x-app-auth-token"] = self.auth_token
            headers["auth-token"] = self.auth_token

        # Check if active course is a package combo containing sub-courses
        sub_courses = self._find_package_subcourses(self.course_id)
        target_courses: list[tuple[str, str]] = []
        if sub_courses:
            for s in sub_courses:
                target_courses.append((s["id"], s.get("title") or ""))
            target_courses.append((self.course_id, "Main Bundle"))
        else:
            target_courses.append((self.course_id, ""))

        sections: dict[str, list[dict[str, Any]]] = {}
        seen_vids: set[str] = set()
        overall_batch_title = ""
        overall_thumb = ""

        for target_cid, target_label in target_courses:
            meta_map: dict[str, dict[str, str]] = {}
            ordered_ids: list[str] = []
            fallback_ids: list[str] = []
            batch_holder: dict[str, str] = {"name": target_label}
            batch_thumb = ""

            # Fast Path: Fetch /s/courses/{target_cid}/take once and parse exact Graphy HTML DOM outline!
            take_url = f"{self.base_url}/s/courses/{target_cid}/take"
            take_html = ""
            try:
                take_html = self._http_get_bytes(take_url, headers=headers, timeout=15).decode("utf-8", "ignore")
            except Exception:
                take_html = ""

            if take_html:
                m_apk = re.search(r'apkId\s*=\s*["\']([0-9a-fA-F]+)["\']', take_html)
                if m_apk:
                    with self._auth_lock:
                        self._apk_key_cache[target_cid] = bytes.fromhex(m_apk.group(1)[32:])
                if not batch_holder.get("name"):
                    t_guess = self._extract_title_from_html(take_html)
                    if t_guess:
                        batch_holder["name"] = t_guess
                if not batch_thumb:
                    batch_thumb = self._extract_thumb_from_html(take_html)
                if not overall_batch_title and batch_holder.get("name"):
                    overall_batch_title = batch_holder["name"]
                if not overall_thumb and batch_thumb:
                    overall_thumb = batch_thumb

                dom_sections = self._parse_take_html_outline(take_html, target_cid, batch_thumb=batch_thumb)
                if dom_sections:
                    cur_course_name = batch_holder.get("name") or target_label or ""
                    for raw_sec_name, lec_list in dom_sections.items():
                        if len(sub_courses) > 0 and cur_course_name and cur_course_name.lower() not in raw_sec_name.lower():
                            clean_tag = cur_course_name.split(":")[0].strip()[:24] if ":" in cur_course_name else cur_course_name[:24]
                            sec_name = f"[{clean_tag}] {raw_sec_name}"
                        else:
                            sec_name = raw_sec_name
                        for lec in lec_list:
                            if lec["id"] in seen_vids:
                                continue
                            seen_vids.add(lec["id"])
                            lec["section"] = sec_name
                            sections.setdefault(sec_name, []).append(lec)
                    continue  # Exact portal DOM parsed in <1s — no brute-force probing needed!

            try:
                self._get_apk_key(target_cid)
            except Exception:
                pass

            routes = [
                f"{self.base_url}/s/courses/{target_cid}/get",
                f"{self.base_url}/s/courses/{target_cid}/courseitems",
                f"{self.base_url}/s/courses/{target_cid}/items",
                f"{self.base_url}/s/courses/{target_cid}/items?start=0&limit=1000",
                f"{self.base_url}/t/api/courses/{target_cid}/items",
                f"{self.base_url}/t/api/courses/{target_cid}/outline",
                f"{self.base_url}/s/courses/{target_cid}/outline",
                f"{self.base_url}/s/courses/{target_cid}/toc",
                f"{self.base_url}/s/courses/{target_cid}/chapters",
                f"{self.base_url}/s/courses/{target_cid}/sections",
                f"{self.base_url}/s/courses/{target_cid}/contents",
            ]

            def _fetch_route(route: str) -> tuple[str, str]:
                try:
                    body = self._http_get_bytes(route, headers=headers, timeout=12).decode("utf-8", "ignore")
                    return route, body
                except Exception:
                    return route, ""

            with ThreadPoolExecutor(max_workers=min(12, len(routes))) as pool:
                route_results = list(pool.map(_fetch_route, routes))
            if take_html:
                route_results.insert(0, (take_url, take_html))

            extra_routes: list[str] = []
            seen_routes = set(routes)
            for _, body in route_results:
                if not body:
                    continue
                for rel in re.findall(rf"(/(?:s|t/api|readerapi)/courses/{target_cid}/[A-Za-z0-9_/?=&%-]+)", body):
                    full_u = f"{self.base_url}{rel}"
                    if full_u not in seen_routes and "/videos/" not in rel:
                        seen_routes.add(full_u)
                        extra_routes.append(full_u)

            if extra_routes:
                with ThreadPoolExecutor(max_workers=min(8, len(extra_routes[:20]))) as pool:
                    route_results.extend(list(pool.map(_fetch_route, extra_routes[:20])))

            for _, body in route_results:
                if not body:
                    continue
                if not batch_holder.get("name"):
                    title_guess = self._extract_title_from_html(body)
                    if title_guess:
                        batch_holder["name"] = title_guess
                if not batch_thumb:
                    batch_thumb = self._extract_thumb_from_html(body)

                parsed = None
                try:
                    parsed = json.loads(body)
                except Exception:
                    parsed = None

                if parsed is not None:
                    self._walk_structure(parsed, "", "", meta_map, ordered_ids, batch_holder)
                else:
                    for embedded in self._extract_embedded_json_objects(body):
                        self._walk_structure(embedded, "", "", meta_map, ordered_ids, batch_holder)
                    for jm in re.finditer(r'JSON\.parse\(\s*(["\'])(.*?)\1\s*\)', body, re.DOTALL):
                        raw_esc = jm.group(2)
                        if len(raw_esc) >= 20:
                            try:
                                unesc = bytes(raw_esc, "utf-8").decode("unicode_escape")
                                self._walk_structure(json.loads(unesc), "", "", meta_map, ordered_ids, batch_holder)
                            except Exception:
                                pass

                for hex_id in re.findall(r"\b([0-9a-fA-F]{24})\b", body):
                    norm = hex_id.lower()
                    if norm != target_cid and norm not in fallback_ids:
                        fallback_ids.append(norm)

            if not overall_batch_title and batch_holder.get("name"):
                overall_batch_title = batch_holder["name"]
            if not overall_thumb and batch_thumb:
                overall_thumb = batch_thumb

            seen_cand: set[str] = set()
            candidate_ids: list[str] = []
            for cid in ordered_ids + fallback_ids:
                if cid not in seen_cand:
                    seen_cand.add(cid)
                    candidate_ids.append(cid)

            def _probe_video(vid: str) -> Optional[dict[str, Any]]:
                try:
                    raw = self._http_get_bytes(
                        f"{self.base_url}/s/courses/{target_cid}/videos/{vid}/get",
                        headers=headers,
                        timeout=8,
                    ).decode("utf-8", "ignore")
                    data = json.loads(raw)
                    surl = ((data.get("spayee:resource") or {}).get("spayee:streamUrl") or "").strip()
                    if not surl:
                        return None
                    return {"vid": vid, "data": data, "surl": surl}
                except Exception:
                    return None

            probe_list = candidate_ids[:1200]
            probed: list[Optional[dict[str, Any]]] = []
            if probe_list:
                with ThreadPoolExecutor(max_workers=min(max(CATALOG_WORKERS, 16), len(probe_list))) as pool:
                    probed = list(pool.map(_probe_video, probe_list))

            cur_course_name = batch_holder.get("name") or target_label or ""
            for item in probed:
                if not item:
                    continue
                vid = item["vid"]
                if vid in seen_vids:
                    continue
                seen_vids.add(vid)
                data = item["data"]
                surl = item["surl"]
                hint = meta_map.get(vid, {})

                title = self._extract_video_title(data, hint=hint, fallback=hint.get("title") or f"Lecture {len(seen_vids)}")
                topic = (data.get("topic") or data.get("subTitle") or hint.get("topic") or title).strip()
                raw_sec_name = (
                    data.get("sectionName")
                    or data.get("chapterName")
                    or data.get("moduleName")
                    or data.get("topicName")
                    or data.get("subjectName")
                    or data.get("folderName")
                    or hint.get("section")
                    or hint.get("subject")
                    or "General Lectures"
                )
                raw_sec_name = str(raw_sec_name).strip() or "General Lectures"

                if len(sub_courses) > 0 and cur_course_name and cur_course_name.lower() not in raw_sec_name.lower():
                    clean_tag = cur_course_name.split(":")[0].strip()[:24] if ":" in cur_course_name else cur_course_name[:24]
                    sec_name = f"[{clean_tag}] {raw_sec_name}"
                else:
                    sec_name = raw_sec_name

                duration = str(data.get("durationFormatted") or data.get("duration") or hint.get("duration") or "").strip()
                thumb = (
                    data.get("thumbnail")
                    or data.get("poster")
                    or data.get("image")
                    or hint.get("thumbnail")
                    or batch_thumb
                    or ""
                )
                if isinstance(thumb, dict):
                    thumb = thumb.get("url") or thumb.get("src") or ""

                lecture_obj = {
                    "id": vid,
                    "course_id": target_cid,
                    "title": title,
                    "topic": topic,
                    "section": sec_name,
                    "duration": duration,
                    "thumbnail": thumb.strip() if isinstance(thumb, str) else "",
                    "stream_url": surl,
                }
                sections.setdefault(sec_name, []).append(lecture_obj)

        final_batch_title = overall_batch_title or (sub_courses[0]["title"] if sub_courses else "Selected Batch")
        return {
            "course_id": self.course_id,
            "batch_name": final_batch_title,
            "thumbnail": overall_thumb,
            "sections": sections,
        }

    @staticmethod
    def _unpad_pkcs7(data: bytes) -> bytes:
        if not data:
            return data
        pad = data[-1]
        if 1 <= pad <= 16 and len(data) >= pad and all(b == pad for b in data[-pad:]):
            return data[:-pad]
        return data

    def _resolve_video_variant(
        self,
        base_dir: str,
        preferred_quality: str,
        stream_url: str = "",
    ) -> tuple[str, str]:
        q = preferred_quality if preferred_quality in ALLOWED_QUALITIES else DEFAULT_QUALITY
        candidates = QUALITY_TO_PLAYLIST.get(q, QUALITY_TO_PLAYLIST[DEFAULT_QUALITY])
        for cand in candidates:
            url = urllib.parse.urljoin(base_dir, cand)
            try:
                self.fetch_bytes(url, retries=2, timeout=12)
                resolved_q = (
                    "360p" if ("360" in cand or "400" in cand)
                    else "720p" if ("1500" in cand or "720" in cand or "2M" in cand)
                    else "1080p" if ("2500" in cand or "3M" in cand)
                    else DEFAULT_QUALITY
                )
                return url, resolved_q
            except Exception:
                continue
        if stream_url:
            return stream_url, q
        return urllib.parse.urljoin(base_dir, "hls_1M_.m3u8"), DEFAULT_QUALITY

    @staticmethod
    def _extract_video_title(data: dict[str, Any], hint: Optional[dict[str, str]] = None, fallback: str = "Lecture") -> str:
        res = data.get("spayee:resource") if isinstance(data.get("spayee:resource"), dict) else {}
        for src in (data, res, hint or {}):
            if not isinstance(src, dict):
                continue
            for k in (
                "title",
                "spayee:title",
                "name",
                "videoTitle",
                "lectureTitle",
                "itemTitle",
                "displayName",
                "heading",
                "fileName",
            ):
                val = src.get(k)
                if isinstance(val, str) and val.strip() and val.strip().lower() not in {"lecture", "video", "untitled"}:
                    return val.strip()
        hint_t = (hint or {}).get("title") if isinstance(hint, dict) else None
        if hint_t and str(hint_t).strip().lower() not in {"lecture", "video", "untitled"}:
            return str(hint_t).strip()
        if fallback and fallback.strip().lower() not in {"lecture", "video", "untitled"}:
            return fallback.strip()
        return fallback

    @staticmethod
    def _is_valid_media_segment(data: bytes) -> bool:
        if not data or len(data) < 16:
            return False
        # MPEG-TS sync byte 0x47 every 188 bytes
        if len(data) >= 377 and data[0] == 0x47 and data[188] == 0x47 and data[376] == 0x47:
            return True
        if len(data) >= 189 and data[0] == 0x47 and data[188] == 0x47:
            return True
        # fMP4 / MP4 boxes
        head = data[:32]
        if any(tag in head for tag in (b"ftyp", b"moof", b"styp", b"sidx", b"mdat", b"moov")):
            return True
        # ID3 / AAC ADTS audio / Matroska
        if data[:3] == b"ID3":
            return True
        if data[0] == 0xFF and (data[1] & 0xF0) == 0xF0:
            return True
        if data[:4] == b"\x1a\x45\xdf\xa3":
            return True
        return False

    @staticmethod
    def _candidate_keys_from_bytes(apk_key: bytes, f: bytes) -> list[bytes]:
        cands: list[bytes] = []
        if not f:
            return cands
        if len(f) == 16:
            cands.append(f)
            return cands
        # Newer Graphy servers return the wrapped key as text: base64 (48 bytes -> 64 chars)
        # or hex. Decode it first and run the normal unwrap on the raw bytes.
        txt = f.strip()
        decoded: list[bytes] = []
        if len(txt) in (64, 96, 128) and re.fullmatch(rb"[0-9a-fA-F]+", txt):
            try:
                decoded.append(bytes.fromhex(txt.decode("ascii")))
            except ValueError:
                pass
        if len(txt) >= 22 and re.fullmatch(rb"[A-Za-z0-9+/=_-]+", txt):
            try:
                b = base64.b64decode(txt.replace(b"-", b"+").replace(b"_", b"/") + b"=" * (-len(txt) % 4))
                if len(b) in (16, 32, 48, 64):
                    decoded.append(b)
            except Exception:
                pass
        for d in decoded:
            if d != f:
                cands.extend(OriginClient._candidate_keys_from_bytes(apk_key, d))
        # 32-char ASCII hex key
        stripped = f.strip()
        if len(stripped) == 32 and re.fullmatch(rb"[0-9a-fA-F]{32}", stripped):
            cands.append(bytes.fromhex(stripped.decode("ascii")))
        # Standard Spayee 48-byte wrapped key
        if len(f) >= 48 and apk_key and len(apk_key) in (16, 24, 32):
            try:
                s1 = AES.new(apk_key, AES.MODE_ECB).decrypt(f[0:16])
                cands.append(AES.new(s1, AES.MODE_ECB).decrypt(f[32:48]))
                cands.append(AES.new(s1, AES.MODE_ECB).decrypt(f[16:32]))
                cands.append(s1)
            except Exception:
                pass
            try:
                cands.append(AES.new(apk_key, AES.MODE_CBC, f[16:32]).decrypt(f[32:48]))
            except Exception:
                pass
            try:
                cands.append(AES.new(apk_key, AES.MODE_ECB).decrypt(f[32:48]))
            except Exception:
                pass
        elif len(f) >= 32 and apk_key and len(apk_key) in (16, 24, 32):
            try:
                s1 = AES.new(apk_key, AES.MODE_ECB).decrypt(f[0:16])
                cands.append(AES.new(s1, AES.MODE_ECB).decrypt(f[16:32]))
                cands.append(s1)
            except Exception:
                pass
        # Generic sweep for longer/unknown wrappings (e.g. raw 64-byte keys): try every block
        if len(f) > 16 and len(f) % 16 == 0 and apk_key and len(apk_key) in (16, 24, 32):
            try:
                blocks = [f[i:i + 16] for i in range(0, len(f), 16)]
                s1 = AES.new(apk_key, AES.MODE_ECB).decrypt(blocks[0])
                for i, blk in enumerate(blocks[1:], start=1):
                    cands.append(AES.new(s1, AES.MODE_ECB).decrypt(blk))
                    cands.append(AES.new(apk_key, AES.MODE_ECB).decrypt(blk))
                    cands.append(AES.new(apk_key, AES.MODE_CBC, blocks[i - 1]).decrypt(blk))
                    cands.append(blk)
            except Exception:
                pass
        if len(f) >= 16:
            cands.append(f[0:16])
        # Deduplicate while preserving order
        seen: set[bytes] = set()
        out: list[bytes] = []
        for k in cands:
            if len(k) == 16 and k not in seen:
                seen.add(k)
                out.append(k)
        return out

    def _decrypt_m3u8(
        self,
        apk_key: bytes,
        m3u8_url: str,
        out_ts: str,
        on_segment_progress: Optional[Callable[[int, int], None]] = None,
        max_workers: int = 8,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> bool:
        if cancel_check and cancel_check():
            raise RuntimeError("Cancelled by user.")
        if not isinstance(getattr(self, "_dl_diag", None), dict):
            self._dl_diag = {}
        diag = self._dl_diag.setdefault(out_ts, [])
        try:
            txt = self.fetch_bytes(m3u8_url, retries=4, timeout=25).decode("utf-8", "ignore")
        except Exception as e:
            diag.append(f"m3u8 fetch: {str(e)[:60]}")
            return False

        # If this is a master HLS playlist (#EXT-X-STREAM-INF), pick a variant playlist and re-fetch
        if "#EXT-X-STREAM-INF" in txt:
            variants: list[tuple[int, str]] = []
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            for idx, ln in enumerate(lines):
                if ln.startswith("#EXT-X-STREAM-INF") and idx + 1 < len(lines) and not lines[idx + 1].startswith("#"):
                    bw_m = re.search(r"BANDWIDTH=(\d+)", ln)
                    bw = int(bw_m.group(1)) if bw_m else 0
                    variants.append((bw, urllib.parse.urljoin(m3u8_url, lines[idx + 1])))
            if variants:
                variants.sort(key=lambda x: x[0])
                chosen_url = variants[len(variants) // 2][1]
                m3u8_url = chosen_url
                try:
                    txt = self.fetch_bytes(m3u8_url, retries=4, timeout=25).decode("utf-8", "ignore")
                except Exception as e:
                    diag.append(f"variant fetch: {str(e)[:60]}")
                    return False

        raw_key_cache: dict[str, bytes] = {}
        key_cache: dict[str, list[bytes]] = {}

        def fetch_key_candidates(key_uri: str) -> list[bytes]:
            full_uri = urllib.parse.urljoin(m3u8_url, key_uri)
            if full_uri in key_cache:
                return key_cache[full_uri]
            f = self.fetch_bytes(full_uri, retries=4, timeout=25)
            raw_key_cache[full_uri] = f
            cands = self._candidate_keys_from_bytes(apk_key, f)
            key_cache[full_uri] = cands
            return cands

        cur_key_uri: Optional[str] = None
        cur_cands: Optional[list[bytes]] = None
        cur_iv: Optional[bytes] = None
        media_seq = 0
        init_map_uri: Optional[str] = None
        init_map_cands: Optional[list[bytes]] = None
        init_map_iv: Optional[bytes] = None
        segs: list[tuple[str, Optional[str], Optional[list[bytes]], Optional[bytes]]] = []

        for line in txt.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                try:
                    media_seq = int(line.split(":", 1)[1].strip())
                except ValueError:
                    media_seq = 0
            elif line.startswith("#EXT-X-MAP"):
                mm = re.search(r'URI="([^"]+)"', line)
                if mm and not init_map_uri:
                    init_map_uri = mm.group(1)
                    init_map_cands = cur_cands
                    init_map_iv = cur_iv
            elif line.startswith("#EXT-X-KEY"):
                if "METHOD=NONE" in line.upper():
                    cur_key_uri = None
                    cur_cands = None
                    cur_iv = None
                    continue
                if "SAMPLE-AES" in line.upper() or "WIDEVINE" in line.upper() or "EDEF8BA9" in line.upper():
                    raise RuntimeError("This lecture uses DRM protection and cannot be downloaded.")
                km = re.search(r'URI="([^"]+)"', line)
                im = re.search(r'IV=0x([0-9a-fA-F]+)', line)
                if km:
                    cur_key_uri = urllib.parse.urljoin(m3u8_url, km.group(1))
                    cur_cands = fetch_key_candidates(km.group(1))
                if im:
                    cur_iv = bytes.fromhex(im.group(1).zfill(32))
            elif not line.startswith("#"):
                segs.append((line, cur_key_uri, cur_cands, cur_iv))

        if not segs:
            diag.append("no segments")
            return False

        # Auto-validate decryption on segment 0 (and pick winning key candidate if multiple exist)
        verified_key: dict[str, Optional[bytes]] = {}
        first_seg_bytes: Optional[bytes] = None
        seg0_name, seg0_kuri, seg0_cands, seg0_iv = segs[0]
        seg0_raw = self.fetch_bytes(urllib.parse.urljoin(m3u8_url, seg0_name), retries=4, timeout=30)

        if seg0_cands:
            iv0 = seg0_iv if seg0_iv else media_seq.to_bytes(16, "big")
            # 1. Check if segment is already plaintext media
            if self._is_valid_media_segment(seg0_raw):
                verified_key[seg0_kuri or ""] = None
                first_seg_bytes = seg0_raw
            else:
                # 2. Try every candidate key (and also IV=0 fallback)
                matched = False
                for cand_k in seg0_cands:
                    if len(seg0_raw) % 16 == 0:
                        for test_iv in (iv0, b"\x00" * 16):
                            dec = self._unpad_pkcs7(AES.new(cand_k, AES.MODE_CBC, test_iv).decrypt(seg0_raw))
                            if self._is_valid_media_segment(dec):
                                verified_key[seg0_kuri or ""] = cand_k
                                first_seg_bytes = dec
                                matched = True
                                break
                    if matched:
                        break
                if not matched:
                    _rk = raw_key_cache.get(seg0_kuri or "", b"")
                    diag.append(f"key_len={len(_rk)} head={_rk[:10]!r} apk={len(apk_key or b'')} seg={len(seg0_raw)}")
                    print(f"[ORIGIN-KEY] unsupported key format, skipping: key_len={len(_rk)} head={_rk[:12]!r} "
                          f"apk_len={len(apk_key or b'')} seg_len={len(seg0_raw)} cands={len(seg0_cands)}", flush=True)
                    raise UnsupportedStreamError(
                        f"Unsupported key format (portal key {len(_rk)} bytes, bot ko 16 bytes chahiye)"
                    )
                    # Keep primary candidate as best-effort (will trigger direct FFmpeg/yt-dlp fallback if invalid)
                    verified_key[seg0_kuri or ""] = seg0_cands[0]
                    if len(seg0_raw) % 16 == 0:
                        first_seg_bytes = self._unpad_pkcs7(AES.new(seg0_cands[0], AES.MODE_CBC, iv0).decrypt(seg0_raw))
                    else:
                        first_seg_bytes = seg0_raw
        else:
            first_seg_bytes = seg0_raw

        # If neither init_map nor segment 0 looks like valid media, return False so prepare_lecture_media tries fallback!
        if not init_map_uri and not self._is_valid_media_segment(first_seg_bytes or b""):
            diag.append("seg0 not media")
            return False

        total_segs = len(segs)
        if on_segment_progress:
            on_segment_progress(1, total_segs)

        def _dl_one(item: tuple[int, tuple[str, Optional[str], Optional[list[bytes]], Optional[bytes]]]) -> tuple[int, bytes]:
            if cancel_check and cancel_check():
                raise RuntimeError("Cancelled by user.")
            i, (seg_name, kuri, cands, iv) = item
            raw = self.fetch_bytes(urllib.parse.urljoin(m3u8_url, seg_name), retries=4, timeout=30)
            k: Optional[bytes] = None
            if kuri and kuri in verified_key:
                k = verified_key[kuri]
            elif cands:
                k = cands[0]
            if k and len(raw) % 16 == 0:
                seg_iv = iv if iv else (media_seq + i).to_bytes(16, "big")
                clean = self._unpad_pkcs7(AES.new(k, AES.MODE_CBC, seg_iv).decrypt(raw))
            else:
                clean = raw
            return i, clean

        pending: dict[int, bytes] = {}
        next_to_write = 1
        done_count = 1

        with open(out_ts, "wb") as out:
            # Write fMP4 init segment (#EXT-X-MAP) first so FFmpeg can parse .m4s streams!
            if init_map_uri:
                init_raw = self.fetch_bytes(urllib.parse.urljoin(m3u8_url, init_map_uri), retries=4, timeout=25)
                if init_map_cands and not self._is_valid_media_segment(init_raw) and len(init_raw) % 16 == 0:
                    m_iv = init_map_iv if init_map_iv else media_seq.to_bytes(16, "big")
                    for cand_k in init_map_cands:
                        dec_init = self._unpad_pkcs7(AES.new(cand_k, AES.MODE_CBC, m_iv).decrypt(init_raw))
                        if self._is_valid_media_segment(dec_init):
                            init_raw = dec_init
                            break
                out.write(init_raw)

            if first_seg_bytes:
                out.write(first_seg_bytes)

            if len(segs) > 1:
                with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
                    futs = [pool.submit(_dl_one, (idx, segs[idx])) for idx in range(1, len(segs))]
                    try:
                        for fut in as_completed(futs):
                            if cancel_check and cancel_check():
                                for pending_f in futs:
                                    pending_f.cancel()
                                raise RuntimeError("Cancelled by user.")
                            i, clean_bytes = fut.result()
                            pending[i] = clean_bytes
                            while next_to_write in pending:
                                out.write(pending.pop(next_to_write))
                                next_to_write += 1
                            done_count += 1
                            if on_segment_progress:
                                on_segment_progress(done_count, total_segs)
                    except Exception:
                        for pending_f in futs:
                            pending_f.cancel()
                        raise
            while next_to_write in pending:
                out.write(pending.pop(next_to_write))
                next_to_write += 1

        return True

    def prepare_lecture_media(
        self,
        vid: str,
        work_dir: str,
        quality: str = DEFAULT_QUALITY,
        progress_cb: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        title_hint: Optional[str] = None,
        course_id: Optional[str] = None,
        item_type: str = "video",
    ) -> dict[str, Any]:
        vid = (vid or "").strip().lower()
        if not HEX24_RE.fullmatch(vid):
            raise ValueError("Invalid lecture reference.")

        target_cid = (course_id or self.course_id or "").strip().lower()
        if not target_cid:
            raise RuntimeError("Please select a batch first.")
        if cancel_check and cancel_check():
            raise RuntimeError("Cancelled by user.")

        apk_key = self._get_apk_key(target_cid)
        os.makedirs(work_dir, exist_ok=True)
        if not isinstance(getattr(self, "_dl_diag", None), dict):
            self._dl_diag = {}

        info, stream_url = self._fetch_item_stream_info(vid, target_cid, item_type=item_type)
        if not stream_url:
            raise RuntimeError("Stream source unavailable for this lecture (maybe upcoming live class or processing).")

        title = self._extract_video_title(
            info,
            hint={"title": title_hint} if title_hint else None,
            fallback=title_hint or "Lecture",
        )
        topic = (info.get("topic") or info.get("subTitle") or title).strip()
        thumb_url = info.get("thumbnail") or info.get("poster") or info.get("image") or ""
        if isinstance(thumb_url, dict):
            thumb_url = thumb_url.get("url") or thumb_url.get("src") or ""
        thumb_path = download_valid_thumbnail(
            thumb_url,
            os.path.join(work_dir, f"{vid}_thumb.jpg"),
            opener=self.opener,
        )

        base_dir = stream_url.rsplit("/", 1)[0] + "/"
        video_url, actual_quality = self._resolve_video_variant(base_dir, quality, stream_url=stream_url)
        audio_url = urllib.parse.urljoin(base_dir, AUDIO_VARIANT)

        v_ts = os.path.join(work_dir, f"{vid}_v.ts")
        a_ts = os.path.join(work_dir, f"{vid}_a.ts")
        final_mp4 = os.path.join(work_dir, f"{vid}_final.mp4")

        if progress_cb:
            progress_cb(f"⏳ Downloading:\n{title}")

        video_workers = max(8, int(DOWNLOAD_WORKERS * 0.75))
        audio_workers = max(4, DOWNLOAD_WORKERS - video_workers)

        try:
            with ThreadPoolExecutor(max_workers=2) as stream_pool:
                v_fut = stream_pool.submit(
                    self._decrypt_m3u8, apk_key, video_url, v_ts, None, video_workers, cancel_check
                )
                a_fut = stream_pool.submit(
                    self._decrypt_m3u8, apk_key, audio_url, a_ts, None, audio_workers, cancel_check
                )
                has_video = v_fut.result()
                has_audio = a_fut.result()

            def _run_ffmpeg(cmd: list[str]) -> tuple[bool, str]:
                res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                ok = res.returncode == 0 and os.path.exists(final_mp4) and os.path.getsize(final_mp4) > 0
                err_tail = (res.stderr or b"").decode("utf-8", "ignore").strip()[-240:]
                return ok, err_tail

            merged_ok = False
            last_ff_err = ""
            if has_video and os.path.exists(v_ts) and os.path.getsize(v_ts) > 0:
                if has_audio and os.path.exists(a_ts) and os.path.getsize(a_ts) > 0:
                    # 1. Instant stream copy (video + separate audio)
                    merged_ok, last_ff_err = _run_ffmpeg([
                        "ffmpeg", "-y", "-fflags", "+genpts+discardcorrupt",
                        "-i", v_ts, "-i", a_ts,
                        "-c:v", "copy", "-c:a", "copy", "-bsf:a", "aac_adtstoasc",
                        "-map", "0:v:0", "-map", "1:a:0",
                        "-movflags", "+faststart", "-shortest", final_mp4,
                    ])
                    # 2. Video copy + AAC audio re-encode
                    if not merged_ok:
                        merged_ok, last_ff_err = _run_ffmpeg([
                            "ffmpeg", "-y", "-fflags", "+genpts+discardcorrupt",
                            "-i", v_ts, "-i", a_ts,
                            "-c:v", "copy", "-c:a", "aac",
                            "-map", "0:v:0", "-map", "1:a:0",
                            "-movflags", "+faststart", "-shortest", final_mp4,
                        ])

                # 3. Single-stream fast copy (handles muxed liveclass/harvestPath where audio is already in v_ts)
                if not merged_ok:
                    merged_ok, last_ff_err = _run_ffmpeg([
                        "ffmpeg", "-y", "-fflags", "+genpts+discardcorrupt",
                        "-i", v_ts, "-c", "copy", "-movflags", "+faststart", final_mp4,
                    ])

                # 4. Copy video + re-encode audio from v_ts
                if not merged_ok:
                    merged_ok, last_ff_err = _run_ffmpeg([
                        "ffmpeg", "-y", "-fflags", "+genpts+discardcorrupt",
                        "-i", v_ts, "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", final_mp4,
                    ])

            # 5. Direct FFmpeg HLS fallback (for standard / non-Spayee / Vimeo / Zoom / CloudFront streams)
            if not merged_ok:
                hdr_str = f"Referer: {self.base_url}/\r\nUser-Agent: {USER_AGENT}\r\n"
                for direct_u in (video_url, stream_url):
                    if not direct_u:
                        continue
                    merged_ok, last_ff_err = _run_ffmpeg([
                        "ffmpeg", "-y", "-headers", hdr_str,
                        "-i", direct_u, "-c", "copy", "-movflags", "+faststart", final_mp4,
                    ])
                    if merged_ok:
                        break

            # 6. Ultimate yt-dlp fallback (handles master playlists, redirects, custom HLS variants)
            if not merged_ok:
                for direct_u in (stream_url, video_url):
                    if not direct_u:
                        continue
                    res = subprocess.run(
                        [
                            "yt-dlp", "--concurrent-fragments", "16", "--no-check-certificate",
                            "--add-header", f"Referer:{self.base_url}/",
                            "--add-header", f"User-Agent:{USER_AGENT}",
                            "-o", final_mp4, direct_u,
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                    )
                    if res.returncode == 0 and os.path.exists(final_mp4) and os.path.getsize(final_mp4) > 0:
                        merged_ok = True
                        break
                    last_ff_err = (res.stderr or b"").decode("utf-8", "ignore").strip()[-240:] or last_ff_err

            if not merged_ok:
                why = "; ".join(self._dl_diag.pop(v_ts, []) + ["audio: " + x for x in self._dl_diag.pop(a_ts, [])])
                if not why and has_video:
                    why = "decrypted ok, ffmpeg merge failed"
                raise RuntimeError(
                    f"Stream download/merge failed.\nReason: {why or 'unknown'}\nLast: {last_ff_err[-120:] or 'invalid stream data'}"
                )
        finally:
            for tmp in (v_ts, a_ts):
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

        return {
            "mp4_path": final_mp4,
            "thumb_path": thumb_path,
            "title": title,
            "topic": topic,
            "quality": actual_quality,
            "requested_quality": quality,
        }
