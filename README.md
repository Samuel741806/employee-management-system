# PeopleDesk

PeopleDesk is a demo employee management system built with Flask and SQLite. It includes employee and department management, attendance, leave requests, payroll, reports, and role-based access for HR administrators and employees.

## Live demo

- Application: <https://employee-management-system-mauve-kappa.vercel.app/>
- GitHub Pages link: <https://samuel741806.github.io/employee-management-system/> (redirects to the application)

### Demo accounts

| Role | Email | Password |
| --- | --- | --- |
| HR administrator | `admin@peopledesk.test` | `Admin@123` |
| Employee | `employee@peopledesk.test` | `Employee@123` |

These are public demo credentials. Do not use them or the demo deployment for real employee data.

## Run locally

Requirements: Python 3.10 or later.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

Open <http://127.0.0.1:5050/>. On first startup, PeopleDesk creates and seeds a local SQLite database under `instance/`.

To rebuild the local demo database and restart the app:

```powershell
python run.py --reset
```

This deletes and recreates the configured local database.

## Run tests

From the project root:

```powershell
python -m tests.run
```

## Configuration

The app supports these optional environment variables:

| Variable | Purpose | Default |
| --- | --- | --- |
| `PEOPLEDESK_HOST` | Development server bind address | `127.0.0.1` |
| `PEOPLEDESK_PORT` | Development server port | `5050` |
| `PEOPLEDESK_DEBUG` | Enable Flask debug mode when set to `1` | Disabled |
| `PEOPLEDESK_SECRET_KEY` | Flask session signing key | Generated locally |
| `PEOPLEDESK_DATABASE` | SQLite database file path | `instance/peopledesk.sqlite` |
| `PEOPLEDESK_DEMO` | Seed demo data unless set to `0` | Enabled |

## Deployment

The repository includes Vercel configuration in `vercel.json` and a Python entry point at `api/index.py`. The production demo is hosted on Vercel; pushing to the connected GitHub repository triggers deployments.

The current Vercel setup uses SQLite in `/tmp`, which is temporary serverless storage. Data may not persist between function instances or deployments. Use a persistent database and production-grade secrets before deploying for real business use.
