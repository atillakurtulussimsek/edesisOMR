"""FastAPI uygulaması: PDF yükle -> iş kuyruğu -> mevcut pipeline -> TXT/CSV/XLSX indir.

Okuma mantığı burada yoktur; `edesisomr.pipeline.process_pages` çağrılır.
Yükleme gövdesi ham PDF baytlarıdır (POST /api/jobs?ad=dosya.pdf&sablon=...).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
import warnings as pywarnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles

from ..template import DEFAULT_TEMPLATES_DIR

log = logging.getLogger("edesisomr.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"
FORMATS = {
    "txt": "text/plain; charset=us-ascii",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
MAX_TABLE_ROWS = 500
MAX_WARN_PAGES = 1000
JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


@dataclass
class Settings:
    max_upload_mb: int = field(default_factory=lambda: _env_int("EDESISOMR_WEB_MAX_MB", 200))
    ttl_minutes: int = field(default_factory=lambda: _env_int("EDESISOMR_WEB_TTL_MIN", 60))
    max_jobs: int = field(default_factory=lambda: _env_int("EDESISOMR_WEB_MAX_JOBS", 2))
    max_pending: int = field(default_factory=lambda: _env_int("EDESISOMR_WEB_MAX_PENDING", 20))
    workers: int = field(default_factory=lambda: _env_int("EDESISOMR_WEB_WORKERS", max(1, (os.cpu_count() or 2) // 2)))
    password: str | None = field(default_factory=lambda: os.environ.get("EDESISOMR_WEB_PASSWORD") or None)
    templates_dir: Path = DEFAULT_TEMPLATES_DIR
    tmp_root: Path | None = None
    dpi: int = 150
    # Şablonu olmayan form için otomatik tespit (EDESISOMR_WEB_AUTO=0 ile kapatılır)
    auto: bool = field(default_factory=lambda: os.environ.get("EDESISOMR_WEB_AUTO", "1") != "0")


@dataclass
class Job:
    id: str
    name: str  # temizlenmiş PDF adı (uzantısız)
    dir: Path
    state: str = "queued"  # queued | running | done | error
    page: int = 0
    total: int = 0
    error: str = ""
    summary: dict | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    txt_files: list[dict] = field(default_factory=list)  # [{"sablon", "ad"}]; karışık PDF'te >1
    auto: list[dict] = field(default_factory=list)  # bu işte üretilen otomatik şablonlar

    def public(self) -> dict:
        d = {"id": self.id, "ad": self.name, "durum": self.state, "sayfa": self.page,
             "toplam": self.total}
        if self.state == "error":
            d["hata"] = self.error
        if self.state == "done":
            d["ozet"] = self.summary
            d["dosyalar"] = {f: f"{self.name}.{f}" for f in FORMATS}
            if len(self.txt_files) > 1:
                d["dosyalar"]["txt"] = None  # tek TXT yok; şablon başına ayrı dosya
            d["dosyalar"]["txt_listesi"] = [
                {"sablon": t["sablon"], "ad": t["ad"],
                 "yol": f"/api/jobs/{self.id}/indir/txt" + (f"/{t['sablon']}" if len(self.txt_files) > 1 else "")}
                for t in self.txt_files]
            d["otomatik"] = [
                {k: a[k] for k in ("id", "blok", "soru", "dersler", "guven", "uyarilar")}
                | {"onizleme": f"/api/jobs/{self.id}/onizleme/{i}" if a.get("png") else None}
                for i, a in enumerate(self.auto)]
        return d


def safe_stem(filename: str | None) -> str:
    """Yüklenen dosya adından güvenli, uzantısız ad üretir."""
    base = os.path.basename((filename or "").replace("\\", "/"))
    stem = base[:-4] if base.lower().endswith(".pdf") else base
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")[:80]
    return stem or "sonuc"


def list_templates(templates_dir: Path) -> list[dict]:
    import json

    out = []
    for p in sorted(Path(templates_dir).glob("*.json")):
        try:
            name = json.loads(p.read_text(encoding="utf-8")).get("name", p.stem)
        except (OSError, ValueError):
            continue
        out.append({"id": p.stem, "ad": name})
    return out


def _page_ranges(pages: list[int], limit: int = 30) -> str:
    """[1,2,3,5] -> '1–3, 5' (çok uzunsa kısaltılır)."""
    parts: list[str] = []
    for p in sorted(pages):
        if parts and isinstance(parts[-1], list) and parts[-1][1] == p - 1:
            parts[-1][1] = p
        else:
            parts.append([p, p])
    text = [f"{a}" if a == b else f"{a}–{b}" for a, b in parts]
    return ", ".join(text[:limit]) + (", …" if len(text) > limit else "")


def _messages(records: list[dict], n_txt: int, auto: list[dict] | None = None) -> list[str]:
    """Kullanıcıya gösterilecek Türkçe uyarı mesajları (okunmayan sayfalar, karışık şablon,
    otomatik tespit)."""
    out = []
    unread: dict[str, list[int]] = {}
    failed = {a["qr"]: a for a in (auto or []) if not a["ok"]}
    for r in records:
        if not r.get("okundu", True):
            unread.setdefault(r["qr"], []).append(r["sayfa"])
    for qr, pages in sorted(unread.items(), key=lambda kv: kv[1][0]):
        where = f"{len(pages)} sayfa okunmadı (sayfa {_page_ranges(pages)})."
        why = (failed[qr]["neden"] or "bilinmeyen neden") if qr in failed else ""
        if qr in failed and qr:
            out.append(f"Bu formun şablonu tanımlı değil (QR: {qr}) ve otomatik tanınamadı ({why}). {where}")
        elif qr in failed:
            out.append(f"QR okunamadı ve form tanımlı hiçbir şablona uymadı; otomatik tanıma da "
                       f"başarısız ({why}). {where}")
        elif qr:
            out.append(f"Bu formun şablonu tanımlı değil (QR: {qr}). {where}")
        else:
            out.append(f"QR okunamadı ve form tanımlı hiçbir şablona uymadı. {where}")
    new = {a["id"] for a in (auto or []) if a["ok"]}
    old_auto = sorted({r["sablon"] for r in records if r.get("sablon_durumu") == "auto"} - new)
    for sid in old_auto:
        out.append(f"Otomatik tanınmış, henüz onaylanmamış şablon kullanıldı ({sid}). "
                   "Izgarayı kontrol edip onaylayın.")
    if n_txt > 1:
        out.append(f"Bu PDF'te {n_txt} farklı form şablonu var. TXT her şablon için ayrı dosyadır.")
    return out


def _summarize(records: list[dict], n_txt: int = 1, auto: list[dict] | None = None) -> dict:
    warned = [r for r in records if r["uyarilar"]]
    table = []
    for r in records[:MAX_TABLE_ROWS]:
        table.append({
            "sayfa": r["sayfa"],
            "ogrenci_no": r["ogrenci_no"],
            "tc": r["tc"],
            "tc_gecerli": r["tc_gecerli"],
            "okundu": r.get("okundu", True),
            "cevap": sum(1 for v in r["cevaplar"].values() if v and v not in "*?"),
            "uyari": len(r["uyarilar"]),
        })
    return {
        "sayfa_sayisi": len(records),
        "uyarili_sayfa": len(warned),
        "okunmayan_sayfa": sum(1 for r in records if not r.get("okundu", True)),
        "mesajlar": _messages(records, n_txt, auto),
        "uyarilar": [{"sayfa": r["sayfa"], "uyarilar": r["uyarilar"]} for r in warned[:MAX_WARN_PAGES]],
        "tablo": table,
        "tablo_kesildi": len(records) > MAX_TABLE_ROWS,
    }


class JobManager:
    def __init__(self, settings: Settings, root: Path):
        self.s = settings
        self.root = root
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=settings.max_jobs, thread_name_prefix="omr")

    def pending(self) -> int:
        with self.lock:
            return sum(1 for j in self.jobs.values() if j.state in ("queued", "running"))

    def create(self, name: str) -> Job:
        jid = uuid.uuid4().hex + secrets.token_hex(4)
        d = self.root / jid
        d.mkdir(mode=0o700)
        job = Job(id=jid, name=name, dir=d)
        with self.lock:
            self.jobs[jid] = job
        return job

    def submit(self, job: Job) -> None:
        self.pool.submit(self._run, job)

    def get(self, jid: str) -> Job | None:
        if not JOB_ID_RE.fullmatch(jid):
            return None
        with self.lock:
            return self.jobs.get(jid)

    def remove(self, jid: str) -> None:
        with self.lock:
            job = self.jobs.pop(jid, None)
        if job:
            shutil.rmtree(job.dir, ignore_errors=True)

    def cleanup(self) -> None:
        ttl = self.s.ttl_minutes * 60
        now = time.time()
        with self.lock:
            old = [j.id for j in self.jobs.values() if j.finished is not None and now - j.finished > ttl]
        for jid in old:  # yalnızca biten işler silinir; çalışan işe dokunulmaz
            self.remove(jid)

    def _run(self, job: Job) -> None:
        from ..export import txt_file_name, write_outputs
        from ..pipeline import process_pages, txt_groups
        from ..render import page_count

        job.state = "running"
        pdf = job.dir / f"{job.name}.pdf"
        try:
            n = page_count(str(pdf))
            if n < 1:
                raise ValueError("PDF boş")
            job.total = n
            tdir = str(self.s.templates_dir)

            def progress(done: int, total: int) -> None:
                job.page = done

            infos: list[dict] = []
            records = process_pages(str(pdf), list(range(n)), self.s.dpi, None,
                                    self.s.workers, progress=progress, templates_dir=tdir,
                                    auto=self.s.auto, auto_info=infos)
            for i, info in enumerate(infos):
                if info["ok"]:
                    try:  # önizleme: tespit edilen ızgara ilk incelenen sayfa üstünde
                        import cv2

                        from ..pipeline import draw_auto_preview

                        img = draw_auto_preview(str(pdf), info, self.s.dpi, width=1000)
                        if img is not None:
                            info["png"] = f"onizleme_{i}.png"
                            cv2.imwrite(str(job.dir / info["png"]), img)
                    except Exception:  # noqa: BLE001 - önizleme opsiyonel
                        log.exception("onizleme cizilemedi")
                    job.auto.append(info)
            groups = txt_groups(records, None, tdir)
            with pywarnings.catch_warnings():
                pywarnings.simplefilter("ignore")
                write_outputs(records, job.dir, list(FORMATS), stem=job.name, txt_groups=groups)
            job.txt_files = [{"sablon": g["sablon"], "ad": txt_file_name(job.name, g["sablon"], len(groups))}
                             for g in groups]
            job.summary = _summarize(records, len(groups), infos)
            job.page = n
            job.state = "done"
        except Exception as e:  # noqa: BLE001 - kullanıcıya kısa mesaj, ayrıntı log'a
            log.exception("is %s basarisiz", job.id)
            job.error = "PDF okunamadı. Dosyanın geçerli bir PDF olduğundan emin olun." \
                if isinstance(e, (ValueError, RuntimeError)) else "Okuma sırasında hata oluştu."
            job.state = "error"
        finally:
            job.finished = time.time()
            try:
                pdf.unlink()  # kaynak PDF'e gerek kalmadı
            except OSError:
                pass


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings()
    security = HTTPBasic(auto_error=False)

    def auth(cred: HTTPBasicCredentials | None = Depends(security)) -> None:
        if not s.password:
            return
        ok = cred is not None and secrets.compare_digest(cred.password.encode(), s.password.encode())
        if not ok:
            raise HTTPException(401, "Parola gerekli", headers={"WWW-Authenticate": 'Basic realm="edesisOMR"'})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if s.tmp_root:
            Path(s.tmp_root).mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="edesisomr-web-", dir=s.tmp_root))
        root.chmod(0o700)
        app.state.mgr = JobManager(s, root)
        if not s.password:
            log.warning("EDESISOMR_WEB_PASSWORD tanimli degil: arayuz parolasiz acik. "
                        "Genel IP'de kullanmayin veya parola tanimlayin.")

        async def sweeper():
            while True:
                await asyncio.sleep(30)
                await asyncio.to_thread(app.state.mgr.cleanup)

        task = asyncio.create_task(sweeper())
        try:
            yield
        finally:
            task.cancel()
            app.state.mgr.pool.shutdown(wait=False, cancel_futures=True)
            shutil.rmtree(root, ignore_errors=True)

    app = FastAPI(title="edesisOMR", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan, dependencies=[Depends(auth)])
    app.state.settings = s

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/api/config")
    def config():
        return {"azami_mb": s.max_upload_mb,
                "saklama_dk": s.ttl_minutes}

    @app.post("/api/jobs")
    async def create_job(request: Request, ad: str = ""):
        mgr: JobManager = request.app.state.mgr
        if not ad.lower().endswith(".pdf"):
            raise HTTPException(400, "Yalnızca .pdf uzantılı dosyalar kabul edilir.")
        limit = s.max_upload_mb * 1024 * 1024
        try:
            declared = int(request.headers.get("content-length", "0"))
        except ValueError:
            declared = 0
        if declared > limit:
            raise HTTPException(413, f"Dosya çok büyük (azami {s.max_upload_mb} MB).")
        if mgr.pending() >= s.max_pending:
            raise HTTPException(503, "Sunucu meşgul, biraz sonra tekrar deneyin.")
        job = mgr.create(safe_stem(ad))
        path = job.dir / f"{job.name}.pdf"
        size = 0
        head = b""
        try:
            with open(path, "wb") as f:
                async for chunk in request.stream():
                    if len(head) < 5:
                        head = (head + chunk)[:5]
                        if len(head) >= 4 and head[:4] != b"%PDF":
                            raise HTTPException(400, "Dosya geçerli bir PDF değil.")
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"Dosya çok büyük (azami {s.max_upload_mb} MB).")
                    f.write(chunk)
            if size < 5 or head[:4] != b"%PDF":
                raise HTTPException(400, "Dosya geçerli bir PDF değil.")
        except BaseException:
            mgr.remove(job.id)
            raise
        mgr.submit(job)
        return JSONResponse(job.public(), status_code=202)

    def _job(request: Request, jid: str) -> Job:
        job = request.app.state.mgr.get(jid)
        if job is None:
            raise HTTPException(404, "İş bulunamadı veya süresi doldu.")
        return job

    @app.get("/api/jobs/{jid}")
    def status(request: Request, jid: str):
        return _job(request, jid).public()

    @app.get("/api/jobs/{jid}/indir/{fmt}")
    def download(request: Request, jid: str, fmt: str):
        job = _job(request, jid)
        if fmt not in FORMATS:
            raise HTTPException(404, "Bilinmeyen biçim.")
        if job.state != "done":
            raise HTTPException(409, "Okuma henüz bitmedi.")
        if fmt == "txt" and len(job.txt_files) > 1:
            raise HTTPException(404, "Bu PDF'te birden fazla şablon var; TXT'yi şablon başına indirin.")
        path = job.dir / f"{job.name}.{fmt}"
        if not path.is_file():
            raise HTTPException(404, "Dosya bulunamadı.")
        return FileResponse(path, media_type=FORMATS[fmt], filename=f"{job.name}.{fmt}")

    @app.get("/api/jobs/{jid}/indir/txt/{sablon}")
    def download_txt(request: Request, jid: str, sablon: str):
        """Karışık şablonlu PDF: şablon başına TXT. Ad yalnızca işin kendi listesinden seçilir."""
        job = _job(request, jid)
        if job.state != "done":
            raise HTTPException(409, "Okuma henüz bitmedi.")
        match = [t for t in job.txt_files if t["sablon"] == sablon]
        path = job.dir / match[0]["ad"] if match else None
        if path is None or not path.is_file():
            raise HTTPException(404, "Dosya bulunamadı.")
        return FileResponse(path, media_type=FORMATS["txt"], filename=match[0]["ad"])

    @app.get("/api/jobs/{jid}/onizleme/{n}")
    def preview(request: Request, jid: str, n: int):
        """Otomatik tanınan formun ızgara önizlemesi (PNG, iş klasöründen)."""
        job = _job(request, jid)
        if job.state != "done" or not (0 <= n < len(job.auto)) or not job.auto[n].get("png"):
            raise HTTPException(404, "Önizleme yok.")
        path = job.dir / job.auto[n]["png"]
        if not path.is_file():
            raise HTTPException(404, "Önizleme yok.")
        return FileResponse(path, media_type="image/png")

    @app.delete("/api/jobs/{jid}")
    def delete(request: Request, jid: str):
        job = _job(request, jid)
        if job.state in ("queued", "running"):
            raise HTTPException(409, "İş sürüyor.")
        request.app.state.mgr.remove(jid)
        return {"silindi": True}

    return app
