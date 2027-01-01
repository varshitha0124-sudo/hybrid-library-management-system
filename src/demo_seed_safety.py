"""Guard demo seeding from any configured production database URL."""


def configure_demo_seed_environment(environ, data_dir, upload_dir):
    """Permit only the explicitly isolated local SQLite demo data directory.

    Remote provisioning is intentionally refused here. It needs a separate
    reviewed demo deployment and storage bucket, never the production URL.
    """
    if (environ.get("DATABASE_URL") or "").strip():
        raise RuntimeError(
            "Demo seeding refused because DATABASE_URL is configured. "
            "Use the isolated local demo database; production and remote databases are not supported by this seeder."
        )
    environ["DATABASE_URL"] = ""
    environ["LIBRARY_DATA_DIR"] = str(data_dir)
    environ["LIBRARY_UPLOAD_DIR"] = str(upload_dir)
    environ["LIBRARY_DEMO_MODE"] = "1"
