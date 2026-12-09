# Production Deployment Guide

This project is configured to run locally with SQLite and to support a production
deployment using PostgreSQL, Gunicorn, and WhiteNoise. The exact hosting-provider
steps (domain setup, managed database creation, and TLS certificates) depend on
the provider you choose.

## 1. Required production environment variables

Set these in the hosting provider's secret/environment-variable dashboard. Do not
commit production secrets or a production `.env` file.

```env
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=<a unique random secret>
DJANGO_ALLOWED_HOSTS=example.com,www.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com,https://www.example.com
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DBNAME
```

Generate a secret locally with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Use the actual hostname(s) assigned to the deployment. `ALLOWED_HOSTS` entries
are hostnames without a scheme; `CSRF_TRUSTED_ORIGINS` entries include `https://`.

## 2. Enable HTTPS security after TLS is configured

Once the application is reachable through HTTPS, set:

```env
DJANGO_SECURE_SSL_REDIRECT=True
DJANGO_SESSION_COOKIE_SECURE=True
DJANGO_CSRF_COOKIE_SECURE=True
DJANGO_SECURE_HSTS_SECONDS=31536000
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=False
DJANGO_SECURE_HSTS_PRELOAD=False
```

Only enable HSTS after confirming HTTPS works correctly for the domain. Do not
enable `include_subdomains` unless every relevant subdomain supports HTTPS.

If the application is behind a trusted reverse proxy that sets
`X-Forwarded-Proto: https`, set `DJANGO_SECURE_PROXY_SSL_HEADER=True`. Do not
enable this setting unless the proxy strips untrusted incoming forwarded headers
and sets the header itself.

## 3. Install and initialize

```bash
pip install -r requirements.txt
python manage.py check --deploy
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser
```

Review every warning from `check --deploy` against the hosting environment; some
warnings require provider-specific TLS or proxy configuration.

## 4. Start the application

The included `Procfile` uses Gunicorn:

```bash
gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
```

The hosting provider must supply `PORT` (or adapt the start command to its
documented port variable).

## 5. Operational checklist

- Use a managed PostgreSQL database for production; do not use the local SQLite file.
- Keep `DJANGO_DEBUG=False` and use a unique secret key.
- Restrict `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` to the real domains.
- Terminate TLS at the hosting provider and verify HTTPS before enabling HSTS.
- Run migrations and `collectstatic` as part of each deployment.
- Configure a real SMTP email backend if email delivery is introduced.
- Arrange automated database backups and test restoration.
- Keep dependencies updated and review deployment logs for errors.
