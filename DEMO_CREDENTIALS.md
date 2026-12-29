# Demo credentials

These accounts are fictional and are intended only for the isolated demo environment created by `scripts/seed_demo.py`.

| Role | Email | Password |
|---|---|---|
| Super Admin | `demo-admin@example.com` | `DemoAdmin!2026` |
| Librarian | `demo-librarian@example.com` | `DemoLibrarian!2026` |
| Student | `demo.student@example.com` | `DemoStudent!2026` |

## Safety

- Demo data is stored in `demo_data/`, not `data/library.db`.
- Demo uploads are stored in `demo_uploads/`, not `uploads/`.
- Demo mode disables Super Admin bootstrap, book deletion and backup restore.
- Do not reuse these passwords, the local demo secret or demo accounts in production.
