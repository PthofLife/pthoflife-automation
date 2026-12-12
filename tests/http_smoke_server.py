"""Start the application for the HTTP smoke test against a scratch directory.

Usage: python tests/http_smoke_server.py <scratch-dir> <port>

This is the README startup command (uvicorn serving app.main:app on loopback)
with every storage location redirected to <scratch-dir>, a database that still
has the deployed documentary schema, and one existing video job. The
application migrates that schema in its own startup event.
"""
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent))
sys.path.insert(0, str(TESTS_DIR))


def main() -> None:
    root, port = Path(sys.argv[1]), int(sys.argv[2])
    data_dir, upload_dir, export_dir, temp_dir = (root / name for name in ("data", "uploads", "exports", "tmp"))
    for directory in (data_dir, upload_dir, export_dir, temp_dir):
        directory.mkdir(parents=True, exist_ok=True)

    import uvicorn
    from app import database, jobs as jobs_module, main, worker
    from conftest import DOCUMENTARY_TABLES, _install_legacy_documentary_schema

    database.DATA_DIR, database.DATABASE_PATH = data_dir, data_dir / "studio.sqlite3"
    main.UPLOAD_DIR, main.EXPORT_DIR = upload_dir, export_dir
    worker.UPLOAD_DIR, worker.EXPORT_DIR, worker.TEMP_DIR = upload_dir, export_dir, temp_dir

    database.initialize_database()
    _install_legacy_documentary_schema(database.DATABASE_PATH, DOCUMENTARY_TABLES)
    job_id = "11111111-1111-4111-8111-111111111111"
    jobs_module.create_job({
        "id": job_id, "original_filename": "smoke interview.mp4", "stored_filename": f"{job_id}.mp4",
        "file_size": 2048, "status": "completed", "progress": 100, "message": "Done",
        "start_seconds": 0, "end_seconds": 10, "subtitle_text": "", "subtitle_font_size": 48,
        "subtitle_font_color": "#FFFFFF", "subtitle_outline_color": "#000000", "output_format": "vertical",
        "speaker_tracking": 1, "export_filename": None, "source_url": None, "source_key": None,
        "created_at": "2026-11-01T00:00:00+00:00", "updated_at": "2026-11-01T00:00:00+00:00",
    })
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
