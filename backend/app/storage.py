"""Private per-application storage; never exposes raw storage paths."""

from __future__ import annotations
import json, os, sqlite3, threading, time, uuid, shutil
from pathlib import Path
from contextlib import contextmanager

ROOT = Path(
    os.environ.get("BAPETEN_DATA_DIR", str(Path(__file__).resolve().parents[1] / "runtime_data"))
).resolve()
_LOCK = threading.RLock()


def init_db():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _LOCK:
        con = sqlite3.connect(ROOT / "metadata.sqlite3", timeout=30)
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                "CREATE TABLE IF NOT EXISTS applications(id TEXT PRIMARY KEY, created REAL, updated REAL)"
            )
            con.execute(
                "CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, app_id TEXT NOT NULL, category TEXT NOT NULL, subtype TEXT, filename TEXT NOT NULL, disk_filename TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, uploaded REAL NOT NULL, extra_categories TEXT NOT NULL DEFAULT '[]', FOREIGN KEY(app_id) REFERENCES applications(id))"
            )
            cols = {r[1] for r in con.execute("PRAGMA table_info(documents)").fetchall()}
            if "extra_categories" not in cols:
                con.execute(
                    "ALTER TABLE documents ADD COLUMN extra_categories TEXT NOT NULL DEFAULT '[]'"
                )
            con.execute("CREATE INDEX IF NOT EXISTS ix_docs_app ON documents(app_id)")
            con.execute(
                "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, app_id TEXT NOT NULL, status TEXT, progress INTEGER, message TEXT, error TEXT, created REAL, updated REAL, result TEXT)"
            )
            con.commit()
        finally:
            con.close()


@contextmanager
def db():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(ROOT / "metadata.sqlite3", timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def recover_stale_jobs():
    """Mark interrupted/orphaned jobs as failed after server restart."""
    now = time.time()
    with _LOCK, db() as con:
        con.execute(
            "UPDATE jobs SET status='failed', error='Server terhenti sebelum analisis selesai (server restart)', "
            "message='Analisis terputus', updated=? WHERE status IN ('queued', 'running')",
            (now,),
        )


def make_id():
    return uuid.uuid4().hex


def row(con, sql, args=()):
    x = con.execute(sql, args).fetchone()
    return dict(x) if x else None


def rows(con, sql, args=()):
    return [dict(x) for x in con.execute(sql, args).fetchall()]


def create_application():
    aid = make_id()
    now = time.time()
    with _LOCK, db() as con:
        con.execute("INSERT INTO applications VALUES(?,?,?)", (aid, now, now))
    (ROOT / "uploads" / aid).mkdir(parents=True, exist_ok=True, mode=0o700)
    return aid


def app_exists(aid):
    with db() as con:
        return bool(row(con, "SELECT id FROM applications WHERE id=?", (aid,)))


def _parse_extra_categories(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = []
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if isinstance(item, dict) and item.get("category"):
            out.append({"category": str(item["category"]), "subtype": item.get("subtype")})
    return out


def _hydrate_doc(doc):
    if doc is not None:
        doc["extra_categories"] = _parse_extra_categories(doc.get("extra_categories"))
    return doc


def documents(aid):
    with db() as con:
        items = rows(
            con,
            "SELECT id,category,subtype,filename,size,sha256,uploaded,extra_categories FROM documents WHERE app_id=? ORDER BY uploaded,id",
            (aid,),
        )
        return [_hydrate_doc(item) for item in items]


def document(did, aid):
    with db() as con:
        return _hydrate_doc(row(con, "SELECT * FROM documents WHERE id=? AND app_id=?", (did, aid)))


def add_document(aid, category, subtype, name, size, sha, disk_filename, extra_categories=None):
    did = make_id()
    now = time.time()
    extras_json = json.dumps(_parse_extra_categories(extra_categories), ensure_ascii=False)
    with _LOCK, db() as con:
        con.execute(
            "INSERT INTO documents(id,app_id,category,subtype,filename,disk_filename,size,sha256,uploaded,extra_categories) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (did, aid, category, subtype, name, disk_filename, size, sha, now, extras_json),
        )
        con.execute("UPDATE applications SET updated=? WHERE id=?", (now, aid))
        con.execute("UPDATE jobs SET result=NULL WHERE app_id=? AND status='completed'", (aid,))
    return did


def update_document_category(did, aid, category, subtype, extra_categories=None):
    extras = [] if category == "formulir" else _parse_extra_categories(extra_categories)
    extras_json = json.dumps(extras, ensure_ascii=False)
    with _LOCK, db() as con:
        con.execute(
            "UPDATE documents SET category=?,subtype=?,extra_categories=? WHERE id=? AND app_id=?",
            (category, subtype, extras_json, did, aid),
        )
        con.execute("UPDATE applications SET updated=? WHERE id=?", (time.time(), aid))
        # File hashes do not change when categories change: invalidate old results explicitly.
        con.execute("UPDATE jobs SET result=NULL WHERE app_id=? AND status='completed'", (aid,))


def delete_document(did, aid):
    d = document(did, aid)
    if not d:
        return False
    with _LOCK, db() as con:
        con.execute("DELETE FROM documents WHERE id=? AND app_id=?", (did, aid))
        con.execute("UPDATE applications SET updated=? WHERE id=?", (time.time(), aid))
        con.execute("UPDATE jobs SET result=NULL WHERE app_id=? AND status='completed'", (aid,))
    (ROOT / "uploads" / aid / d["disk_filename"]).unlink(missing_ok=True)
    # A deleted sensitive document must not remain in extraction cache.
    # A label cache can include evidence from several uploaded documents.
    # Evict the entire application's extraction cache on ANY deletion.
    shutil.rmtree(ROOT / "extraction_cache" / aid, ignore_errors=True)
    return True


def file_path(d):
    # Internal ephemeral conversion path; never accepted from user HTTP payload.
    if d.get("_analysis_path"):
        return Path(d["_analysis_path"])
    return ROOT / "uploads" / d["app_id"] / d["disk_filename"]


def create_job(aid):
    jid = make_id()
    now = time.time()
    with _LOCK, db() as con:
        con.execute(
            "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",
            (jid, aid, "queued", 0, "Menunggu proses", None, now, now, None),
        )
    return jid


def update_job(jid, **kwargs):
    allowed = {"status", "progress", "message", "error", "result"}
    values = {
        k: (json.dumps(v, ensure_ascii=False) if k == "result" else v)
        for k, v in kwargs.items()
        if k in allowed
    }
    values["updated"] = time.time()
    with _LOCK, db() as con:
        con.execute(
            "UPDATE jobs SET " + ", ".join(f"{k}=?" for k in values) + " WHERE id=?",
            (*values.values(), jid),
        )


def get_job(jid, aid=None):
    with db() as con:
        j = row(
            con,
            "SELECT * FROM jobs WHERE id=?" + (" AND app_id=?" if aid else ""),
            (jid, aid) if aid else (jid,),
        )
    return j


def document_snapshot(docs):
    return sorted(
        [
            d["id"],
            d["sha256"],
            d["category"],
            d.get("subtype"),
            sorted(
                [
                    [e["category"], e.get("subtype")]
                    for e in _parse_extra_categories(d.get("extra_categories"))
                ],
                key=lambda e: (e[0], e[1] or ""),
            ),
        ]
        for d in docs
    )


def current_result(aid, jid=None):
    with _LOCK, db() as con:
        con.execute("BEGIN")
        j = row(
            con,
            "SELECT * FROM jobs WHERE app_id=? AND status='completed'"
            + (" AND id=?" if jid else "")
            + " ORDER BY updated DESC, rowid DESC LIMIT 1",
            (aid, jid) if jid else (aid,),
        )
        if not j or not j.get("result"):
            return None
        try:
            result = json.loads(j["result"])
            docs = rows(con, "SELECT * FROM documents WHERE app_id=? ORDER BY id", (aid,))
            fingerprint = sorted([[d["id"], d["sha256"]] for d in docs])
            valid = (
                isinstance(result, dict)
                and sorted(result.get("document_fingerprint", [])) == fingerprint
                and "document_fingerprint" in result
                and (
                    "document_snapshot" not in result
                    or result["document_snapshot"] == document_snapshot(docs)
                )
            )
        except (ValueError, TypeError):
            valid = False
        if not valid:
            con.execute("UPDATE jobs SET result=NULL WHERE id=?", (j["id"],))
            return None
        return result


def latest_result(aid):
    return current_result(aid)


def get_job_latest_running(aid):
    with db() as con:
        return row(
            con,
            "SELECT id,status FROM jobs WHERE app_id=? AND status IN ('queued','running') ORDER BY created DESC LIMIT 1",
            (aid,),
        )


def get_latest_job(aid):
    with db() as con:
        return row(
            con,
            "SELECT * FROM jobs WHERE app_id=? ORDER BY created DESC, rowid DESC LIMIT 1",
            (aid,),
        )


init_db()
